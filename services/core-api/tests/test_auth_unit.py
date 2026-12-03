"""Authentication at the application boundary.

Each test builds its own application with create_app(), bound to the
disposable database and a small protected route. Nothing inside auth.py is
mocked: tokens are signed here and the principal is loaded from the users row.
The sign-in and refresh routes are exercised through the same application.
"""

from __future__ import annotations

import uuid
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone

import jwt
import pytest
from fastapi import Depends
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.orm import sessionmaker

from app.auth import CurrentUser, get_current_user
from app.config import Settings
from app.main import create_app
from app.passwords import hash_password, verify_password

SECRET = "test-jwt-secret-not-for-production"
ALGORITHM = "HS256"
PASSWORD = "correct horse battery staple"
SEED_MARKER = "!locked:studygraph-dev-seed"


def token(
    subject: uuid.UUID | str | None = None,
    *,
    secret: str = SECRET,
    expires_in: timedelta = timedelta(hours=1),
    token_type: str | None = "access",
    **claims,
) -> str:
    """Sign a token; `subject=None` omits `sub`, `token_type=None` omits the type."""
    payload = {"exp": datetime.now(timezone.utc) + expires_in, **claims}
    if token_type is not None:
        payload["token_type"] = token_type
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


def login_user(
    world, *, role: str = "student", status: str = "active", password: str = PASSWORD, stored: str | None = None
):
    """A user with a real password hash (the World helper stores a marker)."""
    user = world.user(role=role, status=status)
    email = world.scalar("SELECT email FROM users WHERE id = :id", id=user.id)
    world.execute(
        "UPDATE users SET hashed_password = :stored WHERE id = :id",
        stored=stored if stored is not None else hash_password(password),
        id=user.id,
    )
    return user, email


def sign_in(client: TestClient, email: str, password: str = PASSWORD):
    return client.post("/api/v1/auth/login", json={"email": email, "password": password})


# --- Bearer-token authentication ------------------------------------------------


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
    signed_elsewhere = token(uuid.uuid4(), secret="another-secret-that-is-long-enough-1234")

    response = auth_app().get("/whoami", headers=bearer(signed_elsewhere))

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


def test_token_without_a_type_is_rejected(auth_app, world):
    user = world.user("student")

    response = auth_app().get("/whoami", headers=bearer(token(user.id, token_type=None)))

    assert response.status_code == 401
    assert response.json()["code"] == "not_authenticated"


def test_unconfigured_secret_fails_closed(auth_app):
    response = auth_app(secret=None).get("/whoami", headers=bearer(token(uuid.uuid4())))

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert response.json()["code"] == "not_authenticated"


# --- Sign-in ---------------------------------------------------------------------


def test_login_returns_a_working_access_token_and_the_profile(auth_app, world):
    user, email = login_user(world)
    client = auth_app()

    response = sign_in(client, email)

    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"access_token", "refresh_token", "token_type", "expires_in", "user"}
    assert body["token_type"] == "bearer"
    assert body["expires_in"] > 0
    assert body["refresh_token"] and body["refresh_token"] != body["access_token"]
    assert response.headers["cache-control"] == "no-store"
    profile = {key: value for key, value in body["user"].items() if key != "created_at"}
    assert profile == {
        "id": str(user.id),
        "email": email,
        "display_name": "Test student",
        "role": "student",
        "status": "active",
        "last_active_at": None,
    }
    assert body["user"]["created_at"]

    whoami = client.get("/whoami", headers=bearer(body["access_token"]))
    assert whoami.status_code == 200, whoami.text
    assert whoami.json() == {"id": str(user.id), "role": "student", "status": "active"}


def test_login_normalizes_the_email(auth_app, world):
    _, email = login_user(world)

    response = sign_in(auth_app(), f"  {email.upper()}  ")

    assert response.status_code == 200, response.text


def test_login_rejects_a_wrong_password(auth_app, world):
    _, email = login_user(world)

    response = sign_in(auth_app(), email, "wrong password")

    assert response.status_code == 401
    assert response.json() == {
        "detail": "The e-mail or password is incorrect.",
        "code": "invalid_credentials",
    }


def test_login_rejects_an_unknown_email(auth_app):
    response = sign_in(auth_app(), "nobody@example.test")

    assert response.status_code == 401
    assert response.json()["code"] == "invalid_credentials"


def test_login_rejects_a_disabled_account_only_after_the_password_matches(auth_app, world):
    _, email = login_user(world, status="disabled")
    client = auth_app()

    wrong = sign_in(client, email, "wrong password")
    assert wrong.status_code == 401
    assert wrong.json()["code"] == "invalid_credentials"

    right = sign_in(client, email)
    assert right.status_code == 403
    assert right.json() == {"detail": "This account is disabled.", "code": "account_disabled"}


def test_login_refuses_the_seed_marker_as_a_password(auth_app, world):
    """The demo seed's '!...' value means "no password", never a literal one."""
    _, email = login_user(world, stored=SEED_MARKER)

    response = sign_in(auth_app(), email, SEED_MARKER)

    assert response.status_code == 401
    assert response.json()["code"] == "invalid_credentials"


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"email": "a@b.test"},
        {"password": "x"},
        {"email": "a@b.test", "password": "x", "extra": 1},
        {"email": 1, "password": "x"},
        {"email": "a@b.test", "password": 1},
        {"email": "   ", "password": "x"},
        {"email": "a@b.test", "password": ""},
    ],
)
def test_login_rejects_a_malformed_body(auth_app, body):
    response = auth_app().post("/api/v1/auth/login", json=body)

    assert response.status_code == 422
    assert response.json()["code"] == "invalid_fields"


def test_login_is_unavailable_without_a_configured_secret(auth_app, world):
    _, email = login_user(world)

    response = sign_in(auth_app(secret=None), email)

    assert response.status_code == 503
    assert response.json() == {
        "detail": "Sign-in is not configured on this server.",
        "code": "auth_unavailable",
    }


# --- Refresh ---------------------------------------------------------------------


def test_refresh_issues_a_new_working_access_token(auth_app, world):
    user, email = login_user(world)
    client = auth_app()
    pair = sign_in(client, email).json()

    response = client.post("/api/v1/auth/refresh", json={"refresh_token": pair["refresh_token"]})

    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"access_token", "refresh_token", "token_type", "expires_in"}
    assert body["token_type"] == "bearer"
    assert response.headers["cache-control"] == "no-store"
    whoami = client.get("/whoami", headers=bearer(body["access_token"]))
    assert whoami.status_code == 200, whoami.text
    assert whoami.json()["id"] == str(user.id)


def test_an_access_token_cannot_be_used_to_refresh(auth_app, world):
    _, email = login_user(world)
    pair = sign_in(auth_app(), email).json()

    response = auth_app().post(
        "/api/v1/auth/refresh", json={"refresh_token": pair["access_token"]}
    )

    assert response.status_code == 401
    assert response.json()["code"] == "not_authenticated"


def test_a_refresh_token_cannot_be_used_as_an_access_token(auth_app, world):
    _, email = login_user(world)
    client = auth_app()
    pair = sign_in(client, email).json()

    response = client.get("/whoami", headers=bearer(pair["refresh_token"]))

    assert response.status_code == 401
    assert response.json()["code"] == "not_authenticated"


def test_an_expired_refresh_token_is_rejected(auth_app, world):
    user = world.user("student")
    expired = token(user.id, token_type="refresh", expires_in=timedelta(minutes=-5))

    response = auth_app().post("/api/v1/auth/refresh", json={"refresh_token": expired})

    assert response.status_code == 401
    assert response.json()["code"] == "not_authenticated"


def test_refresh_rejects_a_token_for_an_unknown_user(auth_app):
    response = auth_app().post(
        "/api/v1/auth/refresh",
        json={"refresh_token": token(uuid.uuid4(), token_type="refresh")},
    )

    assert response.status_code == 401
    assert response.json()["code"] == "not_authenticated"


def test_refresh_rejects_a_disabled_account(auth_app, world):
    user, email = login_user(world)
    client = auth_app()
    pair = sign_in(client, email).json()
    world.execute("UPDATE users SET status = 'disabled' WHERE id = :id", id=user.id)

    response = client.post("/api/v1/auth/refresh", json={"refresh_token": pair["refresh_token"]})

    assert response.status_code == 403
    assert response.json()["code"] == "account_disabled"


@pytest.mark.parametrize(
    "body", [{}, {"token": "x"}, {"refresh_token": ""}, {"refresh_token": 1}, {"refresh_token": "x", "extra": 1}]
)
def test_refresh_rejects_a_malformed_body(auth_app, body):
    response = auth_app().post("/api/v1/auth/refresh", json=body)

    assert response.status_code == 422
    assert response.json()["code"] == "invalid_fields"


# --- Registration -----------------------------------------------------------------


def register(client: TestClient, email: str, password: str = PASSWORD, display_name: str = "New Student"):
    return client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": password, "display_name": display_name},
    )


def test_register_creates_an_active_student_and_returns_a_working_session(auth_app, world):
    client = auth_app()

    response = register(client, "New.Student@Example.Test", display_name="  New Student  ")

    assert response.status_code == 201, response.text
    body = response.json()
    assert set(body) == {"access_token", "refresh_token", "token_type", "expires_in", "user"}
    assert body["token_type"] == "bearer"
    assert body["user"]["email"] == "new.student@example.test"
    assert body["user"]["display_name"] == "New Student"
    assert body["user"]["role"] == "student"
    assert body["user"]["status"] == "active"
    assert response.headers["cache-control"] == "no-store"
    stored = world.scalar(
        "SELECT hashed_password FROM users WHERE email = :e", e="new.student@example.test"
    )
    assert stored.startswith("scrypt$") and PASSWORD not in stored

    whoami = client.get("/whoami", headers=bearer(body["access_token"]))
    assert whoami.status_code == 200, whoami.text
    assert whoami.json()["id"] == body["user"]["id"]
    assert sign_in(client, "NEW.STUDENT@example.test").status_code == 200


def test_register_rejects_an_existing_email_case_insensitively(auth_app):
    client = auth_app()

    assert register(client, "student@example.test").status_code == 201
    duplicate = register(client, "STUDENT@example.test")

    assert duplicate.status_code == 409
    assert duplicate.json() == {
        "detail": "An account with this e-mail already exists.",
        "code": "email_taken",
    }


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"email": "a@b.test", "password": PASSWORD},
        {"email": "a@b.test", "password": PASSWORD, "display_name": "A", "role": "admin"},
        {"email": 1, "password": PASSWORD, "display_name": "A"},
        {"email": "not-an-email", "password": PASSWORD, "display_name": "A"},
        {"email": "a@b.test", "password": "short", "display_name": "A"},
        {"email": "a@b.test", "password": 1, "display_name": "A"},
        {"email": "a@b.test", "password": PASSWORD, "display_name": ""},
        {"email": "a@b.test", "password": PASSWORD, "display_name": "x" * 101},
    ],
)
def test_register_rejects_a_malformed_body(auth_app, body):
    response = auth_app().post("/api/v1/auth/register", json=body)

    assert response.status_code == 422
    assert response.json()["code"] == "invalid_fields"


def test_register_is_unavailable_without_a_configured_secret(auth_app, world):
    email = "unconfigured@example.test"

    response = register(auth_app(secret=None), email)

    assert response.status_code == 503
    assert response.json() == {
        "detail": "Sign-in is not configured on this server.",
        "code": "auth_unavailable",
    }
    assert world.scalar("SELECT count(*) FROM users WHERE email = :e", e=email) == 0


# --- Changing your own password ---------------------------------------------------


def change_password(client: TestClient, access_token: str, current: str, new: str):
    return client.post(
        "/api/v1/auth/password",
        headers=bearer(access_token),
        json={"current_password": current, "new_password": new},
    )


def test_password_change_replaces_the_password(auth_app, world):
    _, email = login_user(world)
    client = auth_app()
    pair = sign_in(client, email).json()

    response = change_password(client, pair["access_token"], PASSWORD, "a new password")

    assert response.status_code == 204, response.text
    assert response.headers["cache-control"] == "no-store"
    assert sign_in(client, email, PASSWORD).status_code == 401
    assert sign_in(client, email, "a new password").status_code == 200
    # Changing a password does not end sessions that were already issued.
    assert client.get("/whoami", headers=bearer(pair["access_token"])).status_code == 200


def test_password_change_rejects_a_wrong_current_password(auth_app, world):
    _, email = login_user(world)
    client = auth_app()
    pair = sign_in(client, email).json()

    response = change_password(client, pair["access_token"], "wrong password", "a new password")

    assert response.status_code == 403
    assert response.json() == {
        "detail": "The current password is incorrect.",
        "code": "invalid_password",
    }
    assert sign_in(client, email).status_code == 200


def test_password_change_requires_authentication(auth_app):
    response = auth_app().post(
        "/api/v1/auth/password",
        json={"current_password": PASSWORD, "new_password": "a new password"},
    )

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert response.json()["code"] == "not_authenticated"


def test_password_change_refuses_the_seed_marker(auth_app, world):
    user = world.user("student")
    world.execute(
        "UPDATE users SET hashed_password = :stored WHERE id = :id", stored=SEED_MARKER, id=user.id
    )

    response = change_password(auth_app(), token(user.id), SEED_MARKER, "a new password")

    assert response.status_code == 403
    assert response.json()["code"] == "invalid_password"


def test_password_change_rejects_a_disabled_account(auth_app, world):
    user = world.user("student", status="disabled")

    response = change_password(auth_app(), token(user.id), PASSWORD, "a new password")

    assert response.status_code == 403
    assert response.json()["code"] == "account_disabled"


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"current_password": PASSWORD},
        {"new_password": "a new password"},
        {"current_password": PASSWORD, "new_password": "short"},
        {"current_password": PASSWORD, "new_password": "a new password", "extra": 1},
        {"current_password": 1, "new_password": "a new password"},
        {"current_password": PASSWORD, "new_password": 1},
    ],
)
def test_password_change_rejects_a_malformed_body(auth_app, world, body):
    _, email = login_user(world)
    client = auth_app()
    pair = sign_in(client, email).json()

    response = client.post(
        "/api/v1/auth/password", headers=bearer(pair["access_token"]), json=body
    )

    assert response.status_code == 422
    assert response.json()["code"] == "invalid_fields"


# --- Admin-set password -----------------------------------------------------------


def set_password(client: TestClient, access_token: str, user_id, password: str):
    return client.put(
        f"/api/v1/admin/users/{user_id}/password",
        headers=bearer(access_token),
        json={"password": password},
    )


def test_admin_can_set_another_users_password(auth_app, world):
    admin = world.user("admin")
    target = world.user("student")
    email = world.scalar("SELECT email FROM users WHERE id = :id", id=target.id)
    # The demo seed leaves this marker; the admin flow is what makes the account usable.
    world.execute(
        "UPDATE users SET hashed_password = :stored WHERE id = :id", stored=SEED_MARKER, id=target.id
    )
    client = auth_app()

    response = set_password(client, token(admin.id), target.id, "a new password")

    assert response.status_code == 204, response.text
    assert response.headers["cache-control"] == "no-store"
    assert sign_in(client, email, "a new password").status_code == 200
    assert world.scalar("SELECT role FROM users WHERE id = :id", id=target.id) == "student"
    assert world.scalar("SELECT status FROM users WHERE id = :id", id=target.id) == "active"


def test_non_admin_cannot_set_a_password(auth_app, world):
    student = world.user("student")
    target = world.user("student")

    response = set_password(auth_app(), token(student.id), target.id, "a new password")

    assert response.status_code == 403
    assert response.json()["code"] == "admin_required"


def test_admin_set_password_rejects_an_unknown_user(auth_app, world):
    admin = world.user("admin")

    response = set_password(auth_app(), token(admin.id), uuid.uuid4(), "a new password")

    assert response.status_code == 404
    assert response.json()["code"] == "user_not_found"


def test_admin_set_password_requires_authentication(auth_app, world):
    target = world.user("student")

    response = auth_app().put(
        f"/api/v1/admin/users/{target.id}/password", json={"password": "a new password"}
    )

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


@pytest.mark.parametrize(
    "body",
    [{}, {"password": "short"}, {"password": 1}, {"password": "a new password", "extra": 1}],
)
def test_admin_set_password_rejects_a_malformed_body(auth_app, world, body):
    admin = world.user("admin")
    target = world.user("student")

    response = auth_app().put(
        f"/api/v1/admin/users/{target.id}/password",
        headers=bearer(token(admin.id)),
        json=body,
    )

    assert response.status_code == 422
    assert response.json()["code"] == "invalid_fields"


# --- Password hashing and configuration ------------------------------------------


def test_password_hashes_are_salted_and_verify():
    first = hash_password(PASSWORD)
    second = hash_password(PASSWORD)

    assert first != second
    assert first.startswith("scrypt$")
    assert verify_password(PASSWORD, first)
    assert verify_password(PASSWORD, second)
    assert not verify_password("wrong password", first)


@pytest.mark.parametrize(
    "stored",
    [
        "",
        "!",
        SEED_MARKER,
        "plaintext",
        "scrypt$1$2$3",
        "scrypt$x$8$1$00$00",
        "bcrypt$1$2$3$00$00",
        "scrypt$16384$8$1$00$00",
    ],
)
def test_unusable_or_malformed_stored_hashes_are_rejected(stored):
    assert not verify_password(PASSWORD, stored)


def test_a_short_jwt_secret_is_refused():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, jwt_secret="too-short")


def test_an_absent_jwt_secret_is_allowed_and_fails_closed():
    settings = Settings(_env_file=None, jwt_secret=None)

    assert settings.jwt_secret is None


def test_refresh_must_outlive_the_access_token():
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            jwt_access_ttl_seconds=3600,
            jwt_refresh_ttl_seconds=3600,
        )
