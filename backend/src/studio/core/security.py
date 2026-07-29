"""Password hashing and small signed authentication tokens.

The token format is deliberately narrow: a versioned, URL-safe JSON payload signed
with HMAC-SHA256. Passwords use stdlib scrypt with a per-password random salt. This
keeps the self-hosted service free of a second authentication dependency while still
using modern, memory-hard password storage and constant-time signature checks.
"""

import base64
import hashlib
import hmac
import json
import secrets
import time
import uuid
from dataclasses import dataclass

from studio.core.config import Settings

_SCRYPT_N = 2**14
_SCRYPT_R = 8
_SCRYPT_P = 1


class AuthenticationError(ValueError):
    pass


@dataclass(frozen=True)
class TokenClaims:
    subject: uuid.UUID
    token_type: str
    expires_at: int
    session_id: uuid.UUID | None = None


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64(value: str) -> bytes:
    decoded = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    if _b64(decoded) != value:
        raise ValueError("non-canonical base64url encoding")
    return decoded


def hash_password(password: str) -> str:
    _validate_new_password(password)
    salt = secrets.token_bytes(16)
    derived = hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P, dklen=32
    )
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${_b64(salt)}${_b64(derived)}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        scheme, n, r, p, salt, expected = encoded.split("$", 5)
        if scheme != "scrypt":
            return False
        derived = hashlib.scrypt(
            password.encode("utf-8"),
            salt=_unb64(salt),
            n=int(n),
            r=int(r),
            p=int(p),
            dklen=len(_unb64(expected)),
        )
        return secrets.compare_digest(derived, _unb64(expected))
    except (ValueError, TypeError):
        return False


def _validate_new_password(password: str) -> None:
    if len(password) < 10:
        raise ValueError("password must be at least 10 characters")
    if len(password) > 1024:
        raise ValueError("password is too long")


def validate_new_password(password: str) -> None:
    _validate_new_password(password)


def create_token(
    settings: Settings,
    subject: uuid.UUID,
    *,
    token_type: str = "access",
    lifetime_seconds: int | None = None,
    session_id: uuid.UUID | None = None,
) -> str:
    now = int(time.time())
    lifetime = lifetime_seconds or settings.auth_token_expire_hours * 60 * 60
    claims = {
        "sub": str(subject),
        "typ": token_type,
        "iat": now,
        "exp": now + lifetime,
    }
    if session_id is not None:
        claims["sid"] = str(session_id)
    payload = _b64(
        json.dumps(
            claims,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
    )
    unsigned = f"v1.{payload}"
    signature = hmac.new(
        settings.secret_key.get_secret_value().encode("utf-8"),
        unsigned.encode("ascii"),
        hashlib.sha256,
    ).digest()
    return f"{unsigned}.{_b64(signature)}"


def decode_token(settings: Settings, token: str, *, token_type: str = "access") -> TokenClaims:
    try:
        version, payload, supplied_signature = token.split(".", 2)
        if version != "v1":
            raise AuthenticationError("unsupported token version")
        unsigned = f"{version}.{payload}"
        expected = hmac.new(
            settings.secret_key.get_secret_value().encode("utf-8"),
            unsigned.encode("ascii"),
            hashlib.sha256,
        ).digest()
        if not hmac.compare_digest(expected, _unb64(supplied_signature)):
            raise AuthenticationError("invalid token signature")
        data = json.loads(_unb64(payload))
        if data.get("typ") != token_type:
            raise AuthenticationError("invalid token type")
        expires_at = int(data["exp"])
        if expires_at <= int(time.time()):
            raise AuthenticationError("token expired")
        return TokenClaims(
            subject=uuid.UUID(str(data["sub"])),
            token_type=str(data["typ"]),
            expires_at=expires_at,
            session_id=uuid.UUID(str(data["sid"])) if data.get("sid") else None,
        )
    except AuthenticationError:
        raise
    except (ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
        raise AuthenticationError("invalid token") from exc
