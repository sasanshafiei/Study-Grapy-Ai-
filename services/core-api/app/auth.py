"""The authentication interface every protected endpoint depends on.

- `CurrentUser` is the principal an endpoint receives.
- `get_current_user` is the single FastAPI dependency that produces it.

Contract (CE-3):
1. Verify the bearer token (signature, expiry); never trust its claims for
   role or status.
2. Load the `users` row named by the token on every request, so a role change
   or a disabled account takes effect immediately.
3. Raise 401 (with `WWW-Authenticate: Bearer`) for a missing, invalid or
   expired token or an unknown user; reject a disabled account (403).
4. Return `CurrentUser` built from that row.

Settings and the session factory come from the application instance that
received the request (`request.app.state`), so an application built by
`create_app()` for a test never falls back to the process-wide app. Without a
configured JWT secret the dependency fails closed: every request gets 401.

Tests inject principals with `app.dependency_overrides` on their own
application instance (see tests/api_support.py), never on `app.main.app`.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

import jwt
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .errors import ApiError
from .models import User

_bearer = HTTPBearer(auto_error=False, description="Access token issued by the auth module (CE-3).")

JWT_ALGORITHM = "HS256"


@dataclass(frozen=True, slots=True)
class CurrentUser:
    """The authenticated caller, as stored in `users` when the request started.

    role is one of student | professor | admin and status one of active |
    disabled; they stay plain strings so an unexpected value is simply denied
    by the authorization rules instead of failing to parse.
    """

    id: uuid.UUID
    role: str
    status: str


def not_authenticated() -> ApiError:
    return ApiError(
        401,
        "not_authenticated",
        "Sign in to continue.",
        headers={"WWW-Authenticate": "Bearer"},
    )


def account_disabled() -> ApiError:
    return ApiError(403, "account_disabled", "This account is disabled.")


def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> CurrentUser:
    """Validate the access token and load the current user.

    The users row, not the token, is the source of truth for role and status.
    """
    if credentials is None:
        raise not_authenticated()

    secret = request.app.state.settings.jwt_secret
    if secret is None or not secret.get_secret_value():
        raise not_authenticated()

    db = request.app.state.session_factory()
    try:
        try:
            payload = jwt.decode(
                credentials.credentials,
                secret.get_secret_value(),
                algorithms=[JWT_ALGORITHM],
                options={"require": ["exp", "sub"]},
            )
        except jwt.PyJWTError:
            raise not_authenticated() from None

        subject = payload.get("sub")
        if not isinstance(subject, str):
            raise not_authenticated()
        try:
            user_id = uuid.UUID(subject)
        except ValueError:
            raise not_authenticated() from None

        user_record = db.get(User, user_id)
        if user_record is None:
            raise not_authenticated()
        if user_record.status != "active":
            raise account_disabled()

        return CurrentUser(id=user_record.id, role=user_record.role, status=user_record.status)
    finally:
        db.close()
