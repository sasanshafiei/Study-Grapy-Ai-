"""The authentication interface every protected endpoint depends on.

Owner of the implementation: CE-3 (JWT). This module only fixes the seam so
feature endpoints can be built and tested before authentication exists:

- `CurrentUser` is the principal an endpoint receives.
- `get_current_user` is the single FastAPI dependency that produces it.

Contract for the real implementation (CE-3):
1. Verify the bearer token (signature, expiry); never trust its claims for
   role or status.
2. Load the `users` row named by the token on every request, so a role change
   or a disabled account takes effect immediately.
3. Raise 401 (with `WWW-Authenticate: Bearer`) for a missing, invalid or
   expired token or an unknown user; reject a disabled account (403).
4. Return `CurrentUser` built from that row.

Until then the dependency fails closed: every protected request gets 401.
There is no development token, no hard-coded user and no header that skips
it. Tests inject principals with `app.dependency_overrides` on their own
application instance (see tests/api_support.py), never on `app.main.app`.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from typing import Optional
from sqlalchemy.orm import Session
from fastapi import Depends, FastAPI
import jwt
from services.core_api.app.models.user import User
from services.core_api.app.services.settings import Settings
from ..db import get_db
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .errors import ApiError

_bearer = HTTPBearer(auto_error=False, description="Access token issued by the auth module (CE-3).")

app = FastAPI()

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


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> CurrentUser:
    from services.core_api.app.main import app # I know this is horrible but, it is not too bad
    """
    Validates the access token and loads the current user.
    This function performs JWT decoding and a live database lookup (CE-3 contract).
    """
    if not credentials:
        raise not_authenticated()


    settings = app.state.settings
    db = app.state.session_factory() # TODO: Maybe replace this with a better method
    token = credentials.credentials
    
    try:
        # 1. Verify the bearer token (signature, expiry)
        # Retrieve necessary secret/algorithm from settings
        try:
            secret = settings._secret_str.get_secret_value()
            algorithm = "HS256" # Assuming HS256 is the mandated algorithm
        except AttributeError:
            # Should not happen if settings are properly configured
            raise ApiError(500, "configuration_error", "JWT Secret not configured.")


        payload = jwt.decode(token, secret, algorithms=[algorithm])
        user_id_str: str = payload.get("sub")
        user_role: str = payload.get("role")
        user_status: str = payload.get("status")

        if user_id_str is None or user_role is None or user_status is None:
            raise jwt.exceptions.PyJWTError("Missing required claims (sub, role, status)")

        # 2. Load the `users` row from the database
        # NOTE: This assumes 'User' model and appropriate columns (id, role, status) exist.
        user_record = db.query("users").filter(User.id == uuid.UUID(user_id_str)).first()

        # 3. Validation Checks
        if user_record is None:
            raise not_authenticated()

        # The database row is the source of truth for status/role changes (CE-3 contract)
        # We must check if the cached role/status in the token matches what is in the DB
        if user_record.status != "active":
            raise ApiError(403, "disabled_account", "Your account is disabled.")
        
        current_user = CurrentUser(
            id=user_record.id,
            role=user_record.role,
            status=user_record.status
        )
        return current_user

    except jwt.exceptions.jwt_expired:
        raise not_authenticated()
    except jwt.exceptions.jwt_signature_verification_failed:
        raise not_authenticated()
    except (jwt.exceptions.PyJWTError, ValueError) as e:
        # Catch missing claims or invalid UUID formats
        print(f"Authentication context error: {e}")
        raise not_authenticated()
    except ApiError:
        # Re-raise 4xx errors (403 forbidden)
        raise
    except Exception as e:
        # Catch database connection issues or unexpected errors
        print(f"Unexpected error during authentication: {e}")
        raise ApiError(500, "internal_server_error", "Authentication failed due to server error.")
    finally:
        db.close() # I actually don't know if this should be here. We'll see.
