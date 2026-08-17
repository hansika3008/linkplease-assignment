import os
import threading
import time
from collections import deque
from typing import Optional

import httpx
from dotenv import load_dotenv

load_dotenv()

PSEUDOGRAM_API_KEY = os.getenv("PSEUDOGRAM_API_KEY")
PSEUDOGRAM_BASE_URL = os.getenv(
    "PSEUDOGRAM_BASE_URL",
    "https://pseudogram-api.onrender.com",
).rstrip("/")

# PseudoGram allows 10 DM sends per rolling 60 seconds. Keep a small
# safety margin so concurrent background tasks do not intentionally cross
# the provider limit. This limiter is process-local; see FAILURES.md for
# the multi-process deployment limitation.
_SEND_LIMIT = 9
_SEND_WINDOW = 60.0
_send_times = deque()
_send_lock = threading.Lock()


def _wait_for_send_slot():
    while True:
        with _send_lock:
            now = time.monotonic()
            while _send_times and now - _send_times[0] >= _SEND_WINDOW:
                _send_times.popleft()

            if len(_send_times) < _SEND_LIMIT:
                _send_times.append(now)
                return

            wait_for = _SEND_WINDOW - (now - _send_times[0])

        time.sleep(max(0.05, wait_for))


def _headers(idempotency_key: Optional[str] = None):
    headers = {"X-API-Key": PSEUDOGRAM_API_KEY or ""}
    if idempotency_key:
        headers["Idempotency-Key"] = idempotency_key
    return headers


def send_dm(recipient_user_id, message, comment_id, idempotency_key):
    """Send a DM with bounded retries for transient 500/429 responses."""
    url = f"{PSEUDOGRAM_BASE_URL}/v1/dm/send"
    payload = {
        "recipient_user_id": recipient_user_id,
        "message": message,
        "comment_id": comment_id,
    }

    max_attempts = 5
    response = None

    for attempt in range(max_attempts):
        _wait_for_send_slot()
        response = httpx.post(
            url,
            headers=_headers(idempotency_key),
            json=payload,
            timeout=10,
        )

        if response.status_code in (200, 202):
            return response

        if response.status_code == 429:
            retry_after = response.headers.get("Retry-After", "1")
            try:
                wait_seconds = max(1, int(float(retry_after)))
            except ValueError:
                wait_seconds = 1
            time.sleep(min(wait_seconds, 60))
            continue

        if response.status_code == 500:
            wait_seconds = min(2 ** attempt, 10)
            time.sleep(wait_seconds)
            continue

        return response

    return response


def get_dm_status(dm_id):
    url = f"{PSEUDOGRAM_BASE_URL}/v1/dm/{dm_id}"
    return httpx.get(
        url,
        headers=_headers(),
        timeout=10,
    )
