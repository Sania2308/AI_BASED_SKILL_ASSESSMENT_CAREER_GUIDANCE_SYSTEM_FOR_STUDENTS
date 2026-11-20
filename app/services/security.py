"""
Application Security Controls for SkillGuide:
- Synchronizer CSRF token generation & constant-time verification
- Sliding-window rate limiter (IP / user scoped)
- Safe skill slug generator (handles C++, C#, Node.js, spaces)
- Input validation helpers & security response headers
"""

import hmac
import re
import secrets
import threading
import time
from collections import deque
from flask import request, session, current_app


def get_or_create_csrf_token() -> str:
    """Returns the current session's CSRF token, creating one if missing."""
    token = session.get("csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["csrf_token"] = token
    return token


def validate_csrf_request() -> bool:
    """
    Validates CSRF token on state-changing HTTP methods (POST, PUT, PATCH, DELETE).
    Checks X-CSRF-Token header, form field `csrf_token`, or JSON body `csrf_token`.
    In TESTING mode, skips validation unless `CSRF_ENFORCE_IN_TESTS` is explicitly True,
    preserving backward compatibility with legacy unit tests while allowing dedicated CSRF tests.
    """
    if request.method not in ("POST", "PUT", "PATCH", "DELETE"):
        return True

    if current_app.config.get("TESTING") and not current_app.config.get("CSRF_ENFORCE_IN_TESTS", False):
        return True

    expected = session.get("csrf_token")
    if not expected:
        return False

    provided = (
        request.headers.get("X-CSRF-Token")
        or request.form.get("csrf_token")
        or (request.get_json(silent=True) or {}).get("csrf_token")
        or ""
    )
    if not provided or not isinstance(provided, str):
        return False

    return hmac.compare_digest(expected, provided)


class SlidingWindowRateLimiter:
    """Thread-safe in-memory sliding-window rate limiter."""

    def __init__(self):
        self._lock = threading.Lock()
        self._buckets = {}

    def is_allowed(self, key: str, max_requests: int, window_seconds: int) -> tuple[bool, int]:
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            dq = self._buckets.get(key)
            if dq is None:
                dq = deque()
                self._buckets[key] = dq
            while dq and dq[0] < cutoff:
                dq.popleft()
            if len(dq) >= max_requests:
                retry_after = max(1, int(dq[0] + window_seconds - now))
                return False, retry_after
            dq.append(now)
            return True, 0

    def reset(self):
        with self._lock:
            self._buckets.clear()


rate_limiter = SlidingWindowRateLimiter()


def check_rate_limit(bucket: str, max_requests: int, window_seconds: int, scope_id=None) -> tuple[bool, int]:
    """
    Checks whether the current request is within the allowed rate limit.
    Skips in TESTING mode unless RATE_LIMIT_ENFORCE_IN_TESTS is True.
    """
    if current_app.config.get("TESTING") and not current_app.config.get("RATE_LIMIT_ENFORCE_IN_TESTS", False):
        return True, 0

    ident = scope_id if scope_id is not None else (
        request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
        or request.remote_addr
        or "unknown"
    )
    return rate_limiter.is_allowed(f"{bucket}:{ident}", max_requests, window_seconds)


EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")


def is_valid_email(email: str) -> bool:
    return bool(email and len(email) <= 254 and EMAIL_RE.match(email.strip()))


def slugify_skill(name: str) -> str:
    """Generates a deterministic URL-safe slug for any technical skill name."""
    raw = (name or "").strip().lower()
    special = {
        "c++": "cpp",
        "c#": "csharp",
        "c": "c",
        "node.js": "nodejs",
        "asp.net": "aspnet",
        ".net": "dotnet",
        "ci/cd": "cicd",
    }
    if raw in special:
        return special[raw]
    slug = raw.replace("++", "pp").replace("#", "sharp").replace(".", "")
    slug = re.sub(r"[^a-z0-9]+", "-", slug).strip("-")
    return slug or "skill"


def apply_security_headers(response):
    """Attaches standard defensive HTTP response headers."""
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    if request.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    return response
