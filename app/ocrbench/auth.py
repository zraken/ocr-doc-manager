"""Shared-password login for the web UI.

One operator account is enough for a self-hosted LAN application. Credentials
come from the environment (`APP_USERNAME`, default "admin"; `APP_PASSWORD` or
its SHA-256 hex digest `APP_PASSWORD_HASH`). When neither password variable is
set, authentication is disabled and the UI is LAN-trusted, which keeps local
tests and development frictionless. The Android API is exempt here; it uses its
own `X-API-Key` (`ANDROID_API_KEY`) instead.

Sessions are stateless signed cookies: base64 payload "user:expiry" plus an
HMAC-SHA256 signature keyed by the password hash. No server-side session store.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import time

SESSION_COOKIE = "session"
SESSION_SECONDS = 7 * 24 * 3600


def _setting(name: str) -> str:
    return os.environ.get(name, "").strip()


def username() -> str:
    return _setting("APP_USERNAME") or "admin"


def password_hash() -> str:
    digest = _setting("APP_PASSWORD_HASH").lower()
    if digest:
        return digest
    password = _setting("APP_PASSWORD")
    return hashlib.sha256(password.encode()).hexdigest() if password else ""


def auth_enabled() -> bool:
    return bool(password_hash())


def check_credentials(candidate_user: str, candidate_password: str) -> bool:
    expected = password_hash()
    if not expected:
        return False
    candidate_hash = hashlib.sha256(candidate_password.encode()).hexdigest()
    user_ok = hmac.compare_digest(candidate_user, username())
    password_ok = hmac.compare_digest(candidate_hash, expected)
    return user_ok and password_ok


def make_token() -> str:
    expiry = int(time.time()) + SESSION_SECONDS
    payload = f"{username()}:{expiry}"
    signature = hmac.new(password_hash().encode(), payload.encode(), hashlib.sha256).hexdigest()
    encoded = base64.urlsafe_b64encode(payload.encode()).decode()
    return f"{encoded}.{signature}"


def valid_token(token: str | None) -> bool:
    if not token or "." not in token:
        return False
    encoded, signature = token.rsplit(".", 1)
    try:
        payload = base64.urlsafe_b64decode(encoded.encode()).decode()
        user, expiry = payload.rsplit(":", 1)
        if user != username() or int(expiry) < int(time.time()):
            return False
    except Exception:  # noqa: BLE001 - any malformed cookie is simply invalid
        return False
    expected = hmac.new(password_hash().encode(), payload.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(signature, expected)
