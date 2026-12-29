import os
import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request

LOGIN_EMAIL_FAILURE_LIMIT = 5
LOGIN_EMAIL_WINDOW_SECONDS = 15 * 60
LOGIN_IP_FAILURE_LIMIT = 20
LOGIN_IP_WINDOW_SECONDS = 15 * 60
REGISTER_IP_LIMIT = 5
REGISTER_IP_WINDOW_SECONDS = 60 * 60
LLM_USER_LIMIT = 20
LLM_USER_WINDOW_SECONDS = 60 * 60
UPLOAD_USER_LIMIT = 30
UPLOAD_USER_WINDOW_SECONDS = 60 * 60
CHAT_USER_LIMIT = 60
CHAT_USER_WINDOW_SECONDS = 60

_windows: dict[str, deque[float]] = defaultdict(deque)
_lock = threading.Lock()


def client_ip(request: Request) -> str:
    if os.getenv("TRUSTED_PROXY", "").strip().lower() in {"1", "true", "yes"}:
        forwarded = request.headers.get("X-Forwarded-For", "")
        if forwarded.strip():
            return forwarded.split(",", 1)[0].strip()
    return request.client.host if request.client else "unknown"


def _trim(key: str, now: float, window_seconds: int) -> deque[float]:
    events = _windows[key]
    while events and now - events[0] >= window_seconds:
        events.popleft()
    return events


def check_rate_limit(key: str, limit: int, window_seconds: int) -> None:
    now = time.monotonic()
    with _lock:
        events = _trim(key, now, window_seconds)
        if len(events) >= limit:
            retry_after = max(1, int(window_seconds - (now - events[0])))
            raise HTTPException(
                status_code=429,
                detail="Too many requests. Please try again later.",
                headers={"Retry-After": str(retry_after)},
            )
        events.append(now)


def ensure_below_limit(key: str, limit: int, window_seconds: int) -> None:
    now = time.monotonic()
    with _lock:
        events = _trim(key, now, window_seconds)
        if len(events) >= limit:
            retry_after = max(1, int(window_seconds - (now - events[0])))
            raise HTTPException(
                status_code=429,
                detail="Too many requests. Please try again later.",
                headers={"Retry-After": str(retry_after)},
            )


def record_failure(key: str, window_seconds: int) -> None:
    now = time.monotonic()
    with _lock:
        _trim(key, now, window_seconds).append(now)


def clear_rate_limit_state() -> None:
    with _lock:
        _windows.clear()
