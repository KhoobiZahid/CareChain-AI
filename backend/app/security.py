from __future__ import annotations

import datetime as dt
import re

import bcrypt
import jwt

from .config import get_settings

ROLES = ("patient", "provider", "admin")

# RBAC: role -> permission set (enforced in routers through require_permission)
ROLE_PERMISSIONS = {
    "patient": {"document:upload", "document:read_own", "document:review_own", "document:delete_own", "timeline:read_own",
                "chain:read_own", "compare:read_own", "qa:ask_own", "access:decide", "access:history_own", "findings:read_own",
                "summary:read_own"},
    "provider": {"access:request", "session:read_records", "insights:read", "summary:read_session"},
    "admin": {"user:manage", "provider:verify", "audit:read", "audit:verify", "system:stats"},
}


def has_permission(role: str, perm: str) -> bool:
    return perm in ROLE_PERMISSIONS.get(role, set())


def validate_password(pw: str):
    if len(pw) < 10:
        raise ValueError("Password must be at least 10 characters")
    if not re.search(r"[A-Za-z]", pw) or not re.search(r"\d", pw):
        raise ValueError("Password must contain letters and digits")


def hash_password(pw: str) -> str:
    return bcrypt.hashpw(pw.encode()[:72], bcrypt.gensalt(rounds=12)).decode()


def verify_password(pw: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(pw.encode()[:72], hashed.encode())
    except ValueError:
        return False


def create_token(user_id: int, role: str) -> str:
    s = get_settings()
    now = dt.datetime.now(dt.timezone.utc)
    payload = {"sub": str(user_id), "role": role, "iat": now, "exp": now + dt.timedelta(minutes=s.jwt_expire_minutes)}
    return jwt.encode(payload, s.secret(), algorithm="HS256")


def decode_token(token: str) -> dict:
    return jwt.decode(token, get_settings().secret(), algorithms=["HS256"])
