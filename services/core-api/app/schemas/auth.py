"""Public account and session shapes (snake_case of the web client's Session and User).

`apps/web/src/lib/api/live.ts` posts `{email, password}` to `/auth/login` and
reads `access_token` and `user`; the extra token fields are ignored there.
`/auth/register` returns the same shape, and `/auth/password` takes the current
and new password. The `users` table has no `last_active_at` column, so that key
is always null (the web type allows it).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class UserItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    display_name: str
    # Plain strings, like CurrentUser: an unexpected stored value is shown
    # rather than turning sign-in into a 500 (the database has no CHECK here).
    role: str
    status: str
    created_at: datetime = Field(description="UTC, ISO 8601")
    last_active_at: datetime | None = None


class LoginBody(BaseModel):
    """Documentation only: the handler reads and validates the raw body itself."""

    email: str
    password: str


class RegisterBody(BaseModel):
    """Documentation only, as LoginBody. The new account is always an active student."""

    email: str
    password: str
    display_name: str


class RefreshBody(BaseModel):
    """Documentation only, as LoginBody."""

    refresh_token: str


class PasswordChangeBody(BaseModel):
    """Documentation only, as LoginBody."""

    current_password: str
    new_password: str


class TokenPair(BaseModel):
    access_token: str
    refresh_token: str
    token_type: Literal["bearer"]
    expires_in: int = Field(description="Access-token lifetime in seconds.")


class LoginResponse(TokenPair):
    user: UserItem
