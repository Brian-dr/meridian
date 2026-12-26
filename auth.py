"""Small, in-memory single-administrator session layer.

Meridian is a local/self-hosted tool.  This is intentionally not a user
directory: one administrator password is supplied by the environment, and a
successful login receives an HttpOnly session cookie plus a CSRF token.
The password is never written to disk.
"""

from __future__ import annotations

import hmac
import os
import secrets
import threading
import time
from typing import Any, Dict, Optional


SESSION_TTL_SECONDS = 12 * 60 * 60
COOKIE_NAME = "meridian_session"
MAX_FAILURES = 8
FAILURE_WINDOW_SECONDS = 5 * 60


class AdminAuth:
    def __init__(self, password: Optional[str]):
        self._password = password or ""
        self._sessions: Dict[str, Dict[str, Any]] = {}
        self._failures: list[float] = []
        self._lock = threading.Lock()

    @property
    def configured(self) -> bool:
        return bool(self._password)

    def login(self, password: Any) -> Optional[Dict[str, Any]]:
        """Create a session, or return None for a failed/throttled attempt."""
        if not self.configured or not isinstance(password, str):
            return None
        now = time.monotonic()
        with self._lock:
            self._failures = [
                when
                for when in self._failures
                if now - when < FAILURE_WINDOW_SECONDS
            ]
            if len(self._failures) >= MAX_FAILURES:
                return None
            valid = hmac.compare_digest(password.encode("utf-8"), self._password.encode("utf-8"))
            if not valid:
                self._failures.append(now)
                return None
            token = secrets.token_urlsafe(32)
            session = {
                "csrf": secrets.token_urlsafe(24),
                "expires_at": time.time() + SESSION_TTL_SECONDS,
            }
            self._sessions[token] = session
            self._purge_locked()
            return {"token": token, "csrf": session["csrf"], "expires_in": SESSION_TTL_SECONDS}

    def _purge_locked(self) -> None:
        now = time.time()
        expired = [token for token, item in self._sessions.items() if item["expires_at"] <= now]
        for token in expired:
            self._sessions.pop(token, None)

    def session(self, token: Optional[str]) -> Optional[Dict[str, Any]]:
        if not token:
            return None
        with self._lock:
            self._purge_locked()
            item = self._sessions.get(token)
            if item is None:
                return None
            return {"csrf": item["csrf"], "expires_at": item["expires_at"]}

    def logout(self, token: Optional[str]) -> None:
        if not token:
            return
        with self._lock:
            self._sessions.pop(token, None)

    @staticmethod
    def csrf_valid(session: Dict[str, Any], supplied: Optional[str]) -> bool:
        return bool(supplied) and hmac.compare_digest(
            str(supplied), str(session.get("csrf") or "")
        )


def from_environment() -> AdminAuth:
    password = os.environ.get("MERIDIAN_ADMIN_PASSWORD")
    if not password:
        password_file = os.environ.get("MERIDIAN_ADMIN_PASSWORD_FILE", "")
        if password_file:
            try:
                with open(password_file, "r", encoding="utf-8") as fh:
                    password = fh.read().rstrip("\r\n")
            except OSError:
                password = ""
    return AdminAuth(password)
