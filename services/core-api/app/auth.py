"""The authentication interface every protected endpoint depends on.

- `CurrentUser` is the principal an endpoint receives.
- `get_current_user` is the single FastAPI dependency that produces it.
- `issue_token_pair` and `decode_token` are the sign-in/refresh primitives the
  auth router uses.

Contract (CE-3):
1. Verify the bearer token (signature, expiry, token type); never trust its
   claims for role or status.
2. Load the `users` row named by the token on every request, so a role change
   or a disabled account takes effect immediately.
3. Raise 401 (with `WWW-Authenticate: Bearer`) for a missing, invalid or
   expired token or an unknown user; reject a disabled account (403).
4. Return `CurrentUser` built from that row.

Tokens are HS256 JWTs signed with `JWT_SECRET`. The access token names the user
in `sub` and carries `token_type: access`; a refresh token carries
`token_type: refresh` and is only accepted by POST /auth/refresh, so the two
cannot be swapped. Refresh tokens are stateless: there is no revocation store
yet, so an old refresh token stays valid until it expires.

Settings and the session factory come from the application instance that
received the request (`request.app.state`), so an application built by
`create_app()` for a test never falls back to the process-wide app. Without a
configured JWT secret protected routes fail closed (401) and sign-in answers
503 `auth_unavailable`.

Tests inject principals with `app.dependency_overrides` on their own
application instance (see tests/api_support.py), never on `app.main.app`.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .config import Settings
from .errors import ApiError
from .models import User

_bearer = HTTPBearer(
    auto_error=False,
    description="Access token issued by POST /api/v1/auth/login or /api/v1/auth/register.",
)

JWT_ALGORITHM = "HS256"
ACCESS_TOKEN_TYPE = "access"
REFRESH_TOKEN_TYPE = "refresh"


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


def auth_unavailable() -> ApiError:
    return ApiError(503, "auth_unavailable", "Sign-in is not configured on this server.")


def signing_secret(settings: Settings) -> str | None:
    """The configured JWT secret, or None when signing is not configured (fail closed)."""
    secret = settings.jwt_secret
    if secret is None:
        return None
    value = secret.get_secret_value()
    return value or None


def issue_token(
    user_id: uuid.UUID,
    settings: Settings,
    *,
    token_type: str,
    lifetime_seconds: int,
    now: datetime | None = None,
) -> str:
    """Sign one token. Raises auth_unavailable() when no secret is configured."""
    secret = signing_secret(settings)
    if secret is None:
        raise auth_unavailable()
    issued = now or datetime.now(timezone.utc)
    payload = {
        "sub": str(user_id),
        "token_type": token_type,
        "iat": issued,
        "exp": issued + timedelta(seconds=lifetime_seconds),
    }
    return jwt.encode(payload, secret, algorithm=JWT_ALGORITHM)


def issue_token_pair(user_id: uuid.UUID, settings: Settings) -> tuple[str, str, int]:
    """A fresh access token, refresh token and the access token's lifetime in seconds."""
    access = issue_token(
        user_id,
        settings,
        token_type=ACCESS_TOKEN_TYPE,
        lifetime_seconds=settings.jwt_access_ttl_seconds,
    )
    refresh = issue_token(
        user_id,
        settings,
        token_type=REFRESH_TOKEN_TYPE,
        lifetime_seconds=settings.jwt_refresh_ttl_seconds,
    )
    return access, refresh, settings.jwt_access_ttl_seconds


def decode_token(token: str, settings: Settings, *, expected_type: str) -> uuid.UUID:
    """Verify a signed token of the expected type and return its subject.

    Raises not_authenticated() for a missing secret, a bad signature, an
    expired token, the wrong token type, or a subject that is not a UUID.
    """
    secret = signing_secret(settings)
    if secret is None:
        raise not_authenticated()
    try:
        payload = jwt.decode(
            token,
            secret,
            algorithms=[JWT_ALGORITHM],
            options={"require": ["exp", "sub"]},
        )
    except jwt.PyJWTError:
        raise not_authenticated() from None

    if payload.get("token_type") != expected_type:
        raise not_authenticated()
    subject = payload.get("sub")
    if not isinstance(subject, str):
        raise not_authenticated()
    try:
        return uuid.UUID(subject)
    except ValueError:
        raise not_authenticated() from None


def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> CurrentUser:
    """Validate the access token and load the current user.

    The users row, not the token, is the source of truth for role and status.
    """
    if credentials is None:
        raise not_authenticated()

    user_id = decode_token(
        credentials.credentials, request.app.state.settings, expected_type=ACCESS_TOKEN_TYPE
    )

    db = request.app.state.session_factory()
    try:
        user_record = db.get(User, user_id)
        if user_record is None:
            raise not_authenticated()
        if user_record.status != "active":
            raise account_disabled()

        return CurrentUser(id=user_record.id, role=user_record.role, status=user_record.status)
    finally:
        db.close()
