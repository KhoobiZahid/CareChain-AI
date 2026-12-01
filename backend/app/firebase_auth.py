"""Firebase Authentication adapter (free Spark plan).

Only ID-token VERIFICATION is done here, which needs the public project id and Google's public
certificates - NO service-account key. A service account (GOOGLE_APPLICATION_CREDENTIALS, kept outside
the repository) is optional and only used to disable users / revoke refresh tokens.

Role and permissions NEVER come from the token: the local database is the single source of truth.
"""
from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass
from typing import Optional

from fastapi import HTTPException

from .config import get_settings

log = logging.getLogger("carechain.firebase")
_app = None


@dataclass
class FirebaseIdentity:
    uid: str
    email: Optional[str]
    email_verified: bool
    provider: str


def _get_app():
    global _app
    if _app is None:
        import firebase_admin
        s = get_settings()
        try:
            _app = firebase_admin.get_app("carechain")
        except ValueError:
            _app = firebase_admin.initialize_app(options={"projectId": s.firebase_project_id}, name="carechain")
    return _app


def reset():
    """Test helper."""
    global _app
    if _app is not None:
        import firebase_admin
        try:
            firebase_admin.delete_app(_app)
        except Exception:
            pass
    _app = None


def looks_like_firebase_token(token: str) -> bool:
    """Local tokens are HS256; Firebase ID tokens are RS256 (or unsigned 'none' in the emulator)."""
    try:
        import jwt
        alg = jwt.get_unverified_header(token).get("alg", "")
    except Exception:
        return False
    return alg in ("RS256", "none")


def verify(token: str) -> FirebaseIdentity:
    s = get_settings()
    if not s.firebase_enabled():
        raise HTTPException(401, "Firebase authentication is not enabled on this server")
    from firebase_admin import auth as fb_auth
    from firebase_admin import exceptions as fb_exc
    try:
        claims = fb_auth.verify_id_token(token, app=_get_app(), check_revoked=s.firebase_check_revoked)
    except (fb_auth.ExpiredIdTokenError, fb_auth.RevokedIdTokenError):
        raise HTTPException(401, "Session expired. Please sign in again.", headers={"WWW-Authenticate": "Bearer"})
    except (fb_auth.InvalidIdTokenError, ValueError):
        raise HTTPException(401, "Invalid authentication token", headers={"WWW-Authenticate": "Bearer"})
    except fb_auth.CertificateFetchError:
        log.error("could not fetch Google public certificates")
        raise HTTPException(503, "Authentication service temporarily unavailable. Try again shortly.")
    except fb_exc.FirebaseError as e:
        log.error("firebase error: %s", e)
        raise HTTPException(503, "Authentication service error")
    # defence in depth (emulator mode does not enforce expiry)
    if claims.get("exp") and claims["exp"] < time.time() - 60:
        raise HTTPException(401, "Session expired. Please sign in again.")
    if claims.get("firebase", {}).get("sign_in_provider") == "anonymous":
        raise HTTPException(401, "Anonymous sign-in is not accepted")
    return FirebaseIdentity(uid=claims["uid"], email=(claims.get("email") or "").lower() or None,
                            email_verified=bool(claims.get("email_verified")), provider=claims.get("firebase", {}).get("sign_in_provider", ""))


def set_disabled(uid: str, disabled: bool) -> str:
    """Best-effort disable/enable in Firebase. Returns 'done' | 'skipped' | 'failed'. The local is_active
    flag is authoritative either way, so a failure here never leaves access open."""
    if not (get_settings().firebase_enabled() and os.environ.get("GOOGLE_APPLICATION_CREDENTIALS")):
        return "skipped"
    try:
        from firebase_admin import auth as fb_auth
        fb_auth.update_user(uid, disabled=disabled, app=_get_app())
        if disabled:
            fb_auth.revoke_refresh_tokens(uid, app=_get_app())
        return "done"
    except Exception as e:  # noqa: BLE001
        log.warning("firebase disable failed: %s", type(e).__name__)
        return "failed"
