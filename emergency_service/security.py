"""HMAC authentication for Node -> Emergency and agent callbacks."""

from __future__ import annotations

import hashlib
import hmac
import time

SERVICE_AUTH_TTL_SECONDS = 300


def _service_message(
    *,
    service_id: str,
    timestamp: str,
    method: str,
    path: str,
    body: bytes,
) -> bytes:
    body_hash = hashlib.sha256(body).hexdigest()
    return f"{service_id}.{timestamp}.{method.upper()}.{path}.{body_hash}".encode("utf-8")


def sign_service_request(
    *,
    secret: str,
    service_id: str,
    timestamp: str,
    method: str,
    path: str,
    body: bytes,
) -> str:
    message = _service_message(
        service_id=service_id,
        timestamp=timestamp,
        method=method,
        path=path,
        body=body,
    )
    return hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()


def verify_service_request(
    *,
    secret: str,
    service_id: str,
    expected_service_id: str,
    timestamp: str,
    method: str,
    path: str,
    body: bytes,
    signature: str,
    now: int | None = None,
) -> tuple[bool, str]:
    if not secret:
        return False, "service authentication is not configured"
    if service_id != expected_service_id:
        return False, "unknown service identity"
    try:
        timestamp_int = int(timestamp)
    except (TypeError, ValueError):
        return False, "invalid timestamp"
    current = int(time.time()) if now is None else now
    if abs(current - timestamp_int) > SERVICE_AUTH_TTL_SECONDS:
        return False, "stale request timestamp"
    expected = sign_service_request(
        secret=secret,
        service_id=service_id,
        timestamp=timestamp,
        method=method,
        path=path,
        body=body,
    )
    if not hmac.compare_digest(expected, signature):
        return False, "invalid request signature"
    return True, ""


def attempt_token(*, attempt_id: str, secret: str) -> str:
    return hmac.new(
        secret.encode("utf-8"),
        f"attempt:{attempt_id}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def verify_attempt_token(*, attempt_id: str, secret: str, token: str | None) -> bool:
    if not secret or not token:
        return False
    expected = attempt_token(attempt_id=attempt_id, secret=secret)
    return hmac.compare_digest(expected, token)
