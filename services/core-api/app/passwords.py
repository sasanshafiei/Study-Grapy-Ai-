"""Password hashing for sign-in (CE-3).

Uses scrypt from the Python standard library, so no extra runtime dependency
is needed. A stored value is self-describing:

    scrypt$<n>$<r>$<p>$<salt-hex>$<digest-hex>

A value starting with ``!`` means "no password" (the marker the demo seed
writes, the same convention as Unix shadow files and Django's unusable
passwords). Sign-in must refuse such a value *before* running the verifier;
``verify_password`` returns False for it, which the login route turns into the
ordinary invalid-credentials answer.

Never compare a submitted password with a stored value directly: always call
``verify_password``, which uses a constant-time comparison and a fresh salt per
hash.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from functools import lru_cache

SCHEME = "scrypt"
DEFAULT_N = 2**14
DEFAULT_R = 8
DEFAULT_P = 1
SALT_BYTES = 16
DIGEST_BYTES = 32
MAX_PASSWORD_BYTES = 1024
# Policy for a password being created or replaced. Sign-in accepts anything
# non-empty so that an existing short password keeps working.
MIN_PASSWORD_CHARS = 8

# Bounds accepted from a stored value, so a damaged or hostile row cannot make
# verification allocate an unbounded amount of memory. scrypt also requires n
# to be a power of two; a bad value is rejected by the verifier itself.
MIN_N, MAX_N = 2**10, 2**15
MAX_R = 16
MAX_P = 4
MAX_MEMORY_BYTES = 80 * 1024 * 1024

_UNUSABLE_PREFIX = "!"


def password_problem(value: object) -> str | None:
    """A user-facing reason a new password is unacceptable, or None when it is fine."""
    if not isinstance(value, str):
        return "password must be a string."
    if len(value) < MIN_PASSWORD_CHARS:
        return f"Use at least {MIN_PASSWORD_CHARS} characters."
    try:
        encoded = value.encode("utf-8")
    except UnicodeEncodeError:
        return "The password contains characters that cannot be used."
    if len(encoded) > MAX_PASSWORD_BYTES:
        return "The password is too long."
    return None


def hash_password(
    password: str, *, n: int = DEFAULT_N, r: int = DEFAULT_R, p: int = DEFAULT_P
) -> str:
    """Hash a password with a fresh random salt. Raises ValueError for an unusable input."""
    if not password:
        raise ValueError("password must not be empty")
    try:
        encoded = password.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError("password contains characters that cannot be used") from None
    if len(encoded) > MAX_PASSWORD_BYTES:
        raise ValueError("password is too long")
    salt = secrets.token_bytes(SALT_BYTES)
    digest = hashlib.scrypt(
        encoded, salt=salt, n=n, r=r, p=p, dklen=DIGEST_BYTES, maxmem=MAX_MEMORY_BYTES
    )
    return f"{SCHEME}${n}${r}${p}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    """True only when `password` matches `stored`. Never raises for a bad stored value."""
    if not stored or stored.startswith(_UNUSABLE_PREFIX):
        return False
    try:
        scheme, n_text, r_text, p_text, salt_hex, digest_hex = stored.split("$")
    except ValueError:
        return False
    if scheme != SCHEME:
        return False
    try:
        n, r, p = int(n_text), int(r_text), int(p_text)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(digest_hex)
    except ValueError:
        return False
    if not (MIN_N <= n <= MAX_N and 1 <= r <= MAX_R and 1 <= p <= MAX_P):
        return False
    if len(salt) < 8 or not expected:
        return False
    try:
        encoded = password.encode("utf-8")
    except UnicodeEncodeError:
        return False
    if len(encoded) > MAX_PASSWORD_BYTES:
        return False
    try:
        actual = hashlib.scrypt(
            encoded, salt=salt, n=n, r=r, p=p, dklen=len(expected), maxmem=MAX_MEMORY_BYTES
        )
    except (ValueError, MemoryError):
        return False
    return hmac.compare_digest(actual, expected)


@lru_cache(maxsize=1)
def dummy_hash() -> str:
    """A valid hash of a random password.

    Used by the login route when no user matches, so an unknown e-mail costs
    the same scrypt work as a known one (no timing oracle for account names).
    """
    return hash_password(secrets.token_urlsafe(32))
