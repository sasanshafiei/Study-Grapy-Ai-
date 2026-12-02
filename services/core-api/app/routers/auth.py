"""Sign-in and token refresh (CE-3).

POST /api/v1/auth/login checks an e-mail and password against the users row and
returns a signed access token, a refresh token and the user's public profile.
POST /api/v1/auth/refresh exchanges a valid refresh token for a new pair.

The access token only names the user (`sub`) and its type; role and status are
read from the database on every request (app/auth.py), so a role change or a
disabled account takes effect immediately. Refresh tokens are stateless: the
old one stays valid until it expires, because no revocation store exists yet.
Rotating JWT_SECRET invalidates every token at once.

Neither route requires a bearer token, and neither is rate-limited here. Add a
per-account/per-address limiter before exposing sign-in beyond a trusted
network (the in-process RateLimiter in app/limits.py is the existing pattern).
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request, Response
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import func, select

from ..auth import (
    REFRESH_TOKEN_TYPE,
    account_disabled,
    auth_unavailable,
    decode_token,
    issue_token_pair,
    not_authenticated,
    signing_secret,
)
from ..errors import ApiError
from ..json_body import read_json_object, require_keys
from ..models import User
from ..passwords import dummy_hash, verify_password
from ..schemas.auth import LoginBody, LoginResponse, RefreshBody, TokenPair, UserItem
from ..schemas.documents import ErrorBody
from ..schemas.openapi import json_body

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

LOGIN_KEYS = frozenset({"email", "password"})
REFRESH_KEYS = frozenset({"refresh_token"})
MAX_BODY_BYTES = 4096
BODY_TIMEOUT_SECONDS = 10.0
EMAIL_MAX_CHARS = 255
PASSWORD_MAX_CHARS = 1024
TOKEN_MAX_CHARS = 4096

_ERRORS: dict[int | str, dict[str, Any]] = {
    500: {"model": ErrorBody},
    401: {"model": ErrorBody, "description": "Invalid e-mail/password or token"},
    403: {"model": ErrorBody, "description": "Account disabled"},
    503: {"model": ErrorBody, "description": "Sign-in is not configured (JWT_SECRET is unset)"},
}
_BODY_ERRORS = {status: {"model": ErrorBody} for status in (400, 408, 413, 415, 422)}


def _json_body(model) -> dict[str, Any]:
    return json_body({**model.model_json_schema(), "additionalProperties": False})


def invalid_credentials() -> ApiError:
    return ApiError(401, "invalid_credentials", "The e-mail or password is incorrect.")


def _email(body: dict) -> str:
    value = body["email"]
    if not isinstance(value, str):
        raise ApiError(422, "invalid_fields", "email must be a string.")
    email = value.strip()
    if not email or len(email) > EMAIL_MAX_CHARS:
        raise ApiError(422, "invalid_fields", "Enter a valid e-mail address.")
    return email


def _password(body: dict) -> str:
    value = body["password"]
    if not isinstance(value, str):
        raise ApiError(422, "invalid_fields", "password must be a string.")
    # Do not strip: spaces are part of a password.
    if not value or len(value) > PASSWORD_MAX_CHARS:
        raise ApiError(422, "invalid_fields", "Enter a valid password.")
    return value


def _refresh_token(body: dict) -> str:
    value = body["refresh_token"]
    if not isinstance(value, str) or not value or len(value) > TOKEN_MAX_CHARS:
        raise ApiError(422, "invalid_fields", "refresh_token must be a string.")
    return value


def _authenticate(factory, email: str, password: str) -> UserItem:
    """Look the user up and verify the password. Runs in a worker thread."""
    with factory() as db:
        matches = (
            db.execute(select(User).where(func.lower(User.email) == email.lower()).limit(2))
            .scalars()
            .all()
        )
        if len(matches) != 1:
            # Spend the same scrypt work as a real check, so an unknown e-mail
            # is not distinguishable from a wrong password by timing.
            verify_password(password, dummy_hash())
            raise invalid_credentials()
        user = matches[0]
        # A value starting with "!" is the demo seed's "no password" marker
        # (docs/demo-seed.md). Refuse it before the verifier sees the marker.
        if user.hashed_password.startswith("!") or not verify_password(password, user.hashed_password):
            raise invalid_credentials()
        # Only reveal that an account is disabled to someone who knows its
        # password; a wrong password still gets the ordinary 401.
        if user.status != "active":
            raise account_disabled()
        return UserItem.model_validate(user)


def _require_active_user(factory, user_id) -> None:
    with factory() as db:
        user = db.get(User, user_id)
        if user is None:
            raise not_authenticated()
        if user.status != "active":
            raise account_disabled()


@router.post(
    "/login",
    response_model=LoginResponse,
    responses={**_ERRORS, **_BODY_ERRORS},
    summary="Sign in",
    description="Returns a bearer access token, a refresh token and the user's profile.",
    openapi_extra=_json_body(LoginBody),
)
async def login(request: Request, response: Response) -> LoginResponse:
    settings = request.app.state.settings
    if signing_secret(settings) is None:
        raise auth_unavailable()

    body = await read_json_object(request, max_bytes=MAX_BODY_BYTES, timeout=BODY_TIMEOUT_SECONDS)
    require_keys(body, LOGIN_KEYS)
    email = _email(body)
    password = _password(body)

    factory = request.app.state.session_factory
    profile = await run_in_threadpool(_authenticate, factory, email, password)
    access, refresh, expires_in = issue_token_pair(profile.id, settings)

    response.headers["Cache-Control"] = "no-store"
    return LoginResponse(
        access_token=access,
        refresh_token=refresh,
        token_type="bearer",
        expires_in=expires_in,
        user=profile,
    )


@router.post(
    "/refresh",
    response_model=TokenPair,
    responses={**_ERRORS, **_BODY_ERRORS},
    summary="Refresh a session",
    description="Exchanges a valid refresh token for a new access token and refresh token.",
    openapi_extra=_json_body(RefreshBody),
)
async def refresh(request: Request, response: Response) -> TokenPair:
    settings = request.app.state.settings
    if signing_secret(settings) is None:
        raise auth_unavailable()

    body = await read_json_object(request, max_bytes=MAX_BODY_BYTES, timeout=BODY_TIMEOUT_SECONDS)
    require_keys(body, REFRESH_KEYS)
    token = _refresh_token(body)

    user_id = decode_token(token, settings, expected_type=REFRESH_TOKEN_TYPE)
    factory = request.app.state.session_factory
    await run_in_threadpool(_require_active_user, factory, user_id)
    access, refresh_token, expires_in = issue_token_pair(user_id, settings)

    response.headers["Cache-Control"] = "no-store"
    return TokenPair(
        access_token=access,
        refresh_token=refresh_token,
        token_type="bearer",
        expires_in=expires_in,
    )
