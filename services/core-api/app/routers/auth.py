"""Accounts and sessions (CE-3).

POST /api/v1/auth/login checks an e-mail and password against the users row and
returns a signed access token, a refresh token and the user's public profile.
POST /api/v1/auth/register creates an active student account and returns the
same session shape. POST /api/v1/auth/password replaces the signed-in user's
password after checking the current one. POST /api/v1/auth/refresh exchanges a
valid refresh token for a new pair.

The access token only names the user (`sub`) and its type; role and status are
read from the database on every request (app/auth.py), so a role change or a
disabled account takes effect immediately. Refresh tokens are stateless: the
old one stays valid until it expires, because no revocation store exists yet.
Changing a password therefore does not end sessions started with it, and
rotating JWT_SECRET invalidates every token at once.

Login, registration and refresh require no bearer token, and none of the auth
routes is rate-limited here. Add a per-account/per-address limiter before
exposing them beyond a trusted network (the in-process RateLimiter in
app/limits.py is the existing pattern).
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request, Response
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from ..auth import (
    REFRESH_TOKEN_TYPE,
    CurrentUser,
    account_disabled,
    auth_unavailable,
    decode_token,
    get_current_user,
    issue_token_pair,
    not_authenticated,
    signing_secret,
)
from ..errors import ApiError
from ..json_body import read_json_object, require_keys
from ..models import User
from ..passwords import dummy_hash, hash_password, password_problem, verify_password
from ..schemas.auth import (
    LoginBody,
    LoginResponse,
    PasswordChangeBody,
    RefreshBody,
    RegisterBody,
    TokenPair,
    UserItem,
)
from ..schemas.documents import ErrorBody
from ..schemas.openapi import BEARER, json_body

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

LOGIN_KEYS = frozenset({"email", "password"})
REGISTER_KEYS = frozenset({"email", "password", "display_name"})
PASSWORD_CHANGE_KEYS = frozenset({"current_password", "new_password"})
REFRESH_KEYS = frozenset({"refresh_token"})
# A 1024-byte password plus an e-mail, a display name and JSON punctuation fits.
MAX_BODY_BYTES = 8192
BODY_TIMEOUT_SECONDS = 10.0
EMAIL_MAX_CHARS = 255
DISPLAY_NAME_MAX_CHARS = 100
PASSWORD_MAX_CHARS = 1024
TOKEN_MAX_CHARS = 4096

_ERRORS: dict[int | str, dict[str, Any]] = {
    500: {"model": ErrorBody},
    401: {"model": ErrorBody, "description": "Invalid e-mail/password or token"},
    403: {"model": ErrorBody, "description": "Account disabled"},
    503: {"model": ErrorBody, "description": "Sign-in is not configured (JWT_SECRET is unset)"},
}
_REGISTER_ERRORS: dict[int | str, dict[str, Any]] = {
    500: {"model": ErrorBody},
    409: {"model": ErrorBody, "description": "An account with this e-mail already exists"},
    503: {"model": ErrorBody, "description": "Sign-in is not configured (JWT_SECRET is unset)"},
}
_PASSWORD_ERRORS: dict[int | str, dict[str, Any]] = {
    500: {"model": ErrorBody},
    401: {"model": ErrorBody, "description": "Not signed in", "headers": BEARER},
    403: {"model": ErrorBody, "description": "Account disabled, or the current password is incorrect"},
}
_BODY_ERRORS = {status: {"model": ErrorBody} for status in (400, 408, 413, 415, 422)}


def _json_body(model) -> dict[str, Any]:
    return json_body({**model.model_json_schema(), "additionalProperties": False})


def invalid_credentials() -> ApiError:
    return ApiError(401, "invalid_credentials", "The e-mail or password is incorrect.")


def email_taken() -> ApiError:
    return ApiError(409, "email_taken", "An account with this e-mail already exists.")


def invalid_password() -> ApiError:
    return ApiError(403, "invalid_password", "The current password is incorrect.")


def _email(body: dict) -> str:
    value = body["email"]
    if not isinstance(value, str):
        raise ApiError(422, "invalid_fields", "email must be a string.")
    email = value.strip()
    if not email or len(email) > EMAIL_MAX_CHARS:
        raise ApiError(422, "invalid_fields", "Enter a valid e-mail address.")
    return email


def _registration_email(body: dict) -> str:
    """A new account's e-mail, lower-cased so sign-in finds it case-insensitively."""
    value = body["email"]
    if not isinstance(value, str):
        raise ApiError(422, "invalid_fields", "email must be a string.")
    email = value.strip().lower()
    if not email or len(email) > EMAIL_MAX_CHARS or email.count("@") != 1:
        raise ApiError(422, "invalid_fields", "Enter a valid e-mail address.")
    local, domain = email.split("@")
    if not local or not domain or any(char.isspace() for char in email):
        raise ApiError(422, "invalid_fields", "Enter a valid e-mail address.")
    return email


def _display_name(body: dict) -> str:
    value = body["display_name"]
    if not isinstance(value, str):
        raise ApiError(422, "invalid_fields", "display_name must be a string.")
    name = value.strip()
    if not name or len(name) > DISPLAY_NAME_MAX_CHARS:
        raise ApiError(422, "invalid_fields", "Enter a display name of at most 100 characters.")
    return name


def _password(body: dict) -> str:
    value = body["password"]
    if not isinstance(value, str):
        raise ApiError(422, "invalid_fields", "password must be a string.")
    # Do not strip: spaces are part of a password.
    if not value or len(value) > PASSWORD_MAX_CHARS:
        raise ApiError(422, "invalid_fields", "Enter a valid password.")
    return value


def _validated_new_password(value: object) -> str:
    if not isinstance(value, str):
        raise ApiError(422, "invalid_fields", "password must be a string.")
    problem = password_problem(value)
    if problem is not None:
        raise ApiError(422, "invalid_fields", problem)
    return value


def _new_password(body: dict) -> str:
    return _validated_new_password(body["new_password"])


def _current_password(body: dict) -> str:
    value = body["current_password"]
    if not isinstance(value, str) or not value or len(value) > PASSWORD_MAX_CHARS:
        raise ApiError(422, "invalid_fields", "Enter your current password.")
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


def _register(factory, email: str, password: str, display_name: str) -> UserItem:
    """Create an active student account. Runs in a worker thread (scrypt + database)."""
    hashed = hash_password(password)
    with factory() as db:
        # users_email_key is case-sensitive, so check the lower-cased form too.
        if db.execute(select(User.id).where(func.lower(User.email) == email).limit(1)).first() is not None:
            raise email_taken()
        user = User(
            email=email,
            display_name=display_name,
            hashed_password=hashed,
            role="student",
            status="active",
        )
        db.add(user)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            raise email_taken() from None
        db.refresh(user)
        return UserItem.model_validate(user)


def _change_password(factory, user_id, current_password: str, new_password: str) -> None:
    """Replace the caller's password after checking the current one. Runs in a worker thread."""
    hashed = hash_password(new_password)
    with factory() as db:
        user = db.execute(select(User).where(User.id == user_id).with_for_update()).scalar_one_or_none()
        if user is None:
            raise not_authenticated()
        if user.status != "active":
            raise account_disabled()
        # A value starting with "!" is the demo seed's "no password" marker.
        if user.hashed_password.startswith("!") or not verify_password(current_password, user.hashed_password):
            raise invalid_password()
        user.hashed_password = hashed
        db.commit()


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
    "/register",
    status_code=201,
    response_model=LoginResponse,
    responses={**_REGISTER_ERRORS, **_BODY_ERRORS},
    summary="Create a student account",
    description="Creates an active student account and returns a bearer access token, a refresh token and the profile.",
    openapi_extra=_json_body(RegisterBody),
)
async def register(request: Request, response: Response) -> LoginResponse:
    settings = request.app.state.settings
    if signing_secret(settings) is None:
        raise auth_unavailable()

    body = await read_json_object(request, max_bytes=MAX_BODY_BYTES, timeout=BODY_TIMEOUT_SECONDS)
    require_keys(body, REGISTER_KEYS)
    email = _registration_email(body)
    password = _validated_new_password(body["password"])
    display_name = _display_name(body)

    factory = request.app.state.session_factory
    profile = await run_in_threadpool(_register, factory, email, password, display_name)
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
    "/password",
    status_code=204,
    responses={**_PASSWORD_ERRORS, **_BODY_ERRORS},
    summary="Change the signed-in user's password",
    description="Replaces the caller's password after checking the current one. Existing tokens stay valid until they expire.",
    openapi_extra=_json_body(PasswordChangeBody),
)
async def change_password(
    request: Request,
    user: CurrentUser = Depends(get_current_user),
) -> Response:
    body = await read_json_object(request, max_bytes=MAX_BODY_BYTES, timeout=BODY_TIMEOUT_SECONDS)
    require_keys(body, PASSWORD_CHANGE_KEYS)
    current_password = _current_password(body)
    new_password = _new_password(body)

    factory = request.app.state.session_factory
    await run_in_threadpool(_change_password, factory, user.id, current_password, new_password)
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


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
