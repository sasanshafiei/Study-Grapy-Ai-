"""Bearer-token authentication at the application boundary.

Each test builds its own application with create_app(), bound to the
disposable database and a small protected route. Nothing inside auth.py is
mocked: tokens are signed here and the principal is loaded from the users row.
"""

from __future__ import annotations

import uuid
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone

import jwt
import pytest
from fastapi import Depends
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app.auth import CurrentUser, get_current_user
from app.config import Settings
from app.main import create_app

SECRET = "test-jwt-secret-not-for-production"
ALGORITHM = "HS256"


def token(
    subject: uuid.UUID | str | None = None,
    *,
    secret: str = SECRET,
    expires_in: timedelta = timedelta(hours=1),
    **claims,
) -> str:
    """Sign an access token; `subject=None` omits the `sub` claim."""
    payload = {"exp": datetime.now(timezone.utc) + expires_in, **claims}
    if subject is not None:
        payload["sub"] = str(subject)
    return jwt.encode(payload, secret, algorithm=ALGORITHM)


def bearer(value: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {value}"}


@pytest.fixture
def auth_app(world, tmp_path):
    """Build an application per call; its clients are closed with the test."""
    with ExitStack() as stack:

        def build(*, secret: str | None = SECRET) -> TestClient:
            settings = Settings(
                database_url="unused",  # the injected factory below is the only binding
                jwt_secret=secret,
                upload_dir=tmp_path / "uploads",
            )
            factory = sessionmaker(bind=world.engine, autoflush=False)
            app = create_app(settings=settings, session_factory=factory, publisher=None)

            @app.get("/whoami")
            def whoami(user: CurrentUser = Depends(get_current_user)) -> dict[str, str]:
                return {"id": str(user.id), "role": user.role, "status": user.status}

            return stack.enter_context(TestClient(app))

        yield build


def test_missing_token_is_rejected_with_a_bearer_challenge(auth_app):
    response = auth_app().get("/whoami")

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert response.json() == {"detail": "Sign in to continue.", "code": "not_authenticated"}


def test_valid_token_resolves_the_user_from_the_database(auth_app, world):
    user = world.user("professor", name="Ada")

    response = auth_app().get("/whoami", headers=bearer(token(user.id)))

    assert response.status_code == 200, response.text
    assert response.json() == {"id": str(user.id), "role": "professor", "status": "active"}


def test_role_and_status_claims_are_not_trusted(auth_app, world):
    """A token can claim anything; the users row is the source of truth."""
    user = world.user("student")

    response = auth_app().get(
        "/whoami", headers=bearer(token(user.id, role="admin", status="disabled"))
    )

    assert response.status_code == 200, response.text
    assert response.json() == {"id": str(user.id), "role": "student", "status": "active"}


def test_role_change_in_the_database_takes_effect_immediately(auth_app, world):
    user = world.user("student")
    headers = bearer(token(user.id))
    client = auth_app()

    assert client.get("/whoami", headers=headers).json()["role"] == "student"
    world.execute("UPDATE users SET role = 'professor' WHERE id = :id", id=user.id)
    assert client.get("/whoami", headers=headers).json()["role"] == "professor"


def test_disabled_account_is_rejected_even_with_an_active_token(auth_app, world):
    user = world.user("student", status="disabled")

    response = auth_app().get(
        "/whoami", headers=bearer(token(user.id, status="active"))
    )

    assert response.status_code == 403
    assert response.json() == {"detail": "This account is disabled.", "code": "account_disabled"}


def test_unknown_user_is_rejected(auth_app):
    response = auth_app().get("/whoami", headers=bearer(token(uuid.uuid4())))

    assert response.status_code == 401
    assert response.json()["code"] == "not_authenticated"


def test_expired_token_is_rejected(auth_app):
    response = auth_app().get(
        "/whoami", headers=bearer(token(uuid.uuid4(), expires_in=timedelta(minutes=-5)))
    )

    assert response.status_code == 401
    assert response.json()["code"] == "not_authenticated"


def test_token_signed_with_another_secret_is_rejected(auth_app):
    response = auth_app().get(
        "/whoami", headers=bearer(token(uuid.uuid4(), secret="not-the-app-secret"))
    )

    assert response.status_code == 401
    assert response.json()["code"] == "not_authenticated"


def test_token_without_a_subject_is_rejected(auth_app):
    response = auth_app().get("/whoami", headers=bearer(token()))

    assert response.status_code == 401
    assert response.json()["code"] == "not_authenticated"


def test_token_with_a_malformed_subject_is_rejected(auth_app):
    response = auth_app().get("/whoami", headers=bearer(token("not-a-uuid")))

    assert response.status_code == 401
    assert response.json()["code"] == "not_authenticated"


def test_unconfigured_secret_fails_closed(auth_app):
    response = auth_app(secret=None).get("/whoami", headers=bearer(token(uuid.uuid4())))

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert response.json()["code"] == "not_authenticated"
