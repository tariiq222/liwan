"""What the agent signs and verifies: Odoo events (4.5), reverse-direction Odoo requests (12.6), recording links (4.4) and TURN REST credentials.

All HMAC-SHA256 operations use the two derived company keys of design 12.6. An event signature covers
``<timestamp>\\n<body>``; a reverse-direction request from Odoo covers ``<timestamp>\\n<METHOD>\\n<path>\\n<body>``; a
recording token binds ``(tenant, call, host, exp)`` together so a token from one tenant in a shared cell can never
access another tenant's recording.

Key form: Odoo derives each key as 64 hex characters. That text is the key's *encoding*, not its bytes: the HMAC key
is the 32 raw bytes obtained with ``bytes.fromhex``, never the 64 ASCII characters. This module only ever receives
those 32 bytes.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import re

EVENT_TIMESTAMP_HEADER = "X-Liwan-Telephony-Timestamp"
EVENT_SIGNATURE_HEADER = "X-Liwan-Telephony-Signature"
DATABASE_HEADER = "X-Liwan-Telephony-Database"
REVERSE_MAX_SKEW_SECONDS = 300
CALL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
TENANT_ID = re.compile(r"[a-z][a-z0-9_-]{0,62}")
TIMESTAMP_VALUE = re.compile(r"[0-9]{1,20}")
HEX_SIGNATURE = re.compile(r"[0-9a-fA-F]{64}")
TOKEN_FIELDS = frozenset({"tenant", "call", "host", "exp"})


def canonical_json(payload: dict) -> bytes:
    """The one serialization both the queue and the signature use: sorted keys, no spaces, UTF-8."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def event_signature(key: bytes, timestamp: int, body: bytes) -> str:
    """Hex HMAC-SHA256 over ``b"<timestamp>\\n<body>"``."""
    message = str(timestamp).encode("ascii") + b"\n" + body
    return hmac.new(key, message, hashlib.sha256).hexdigest()


def event_headers(key: bytes, body: bytes, timestamp: int) -> dict[str, str]:
    return {
        EVENT_TIMESTAMP_HEADER: str(timestamp),
        EVENT_SIGNATURE_HEADER: event_signature(key, timestamp, body),
    }


def reverse_signature(key: bytes, *, timestamp: int | str, method: str, path: str, body: bytes) -> str:
    """Hex HMAC-SHA256 over ``b"<timestamp>\\n<METHOD>\\n<path>\\n<body>"`` for Odoo -> pbx-agent requests."""
    canonical = f"{timestamp}\n{method.upper()}\n{path}\n".encode("ascii") + body
    return hmac.new(key, canonical, hashlib.sha256).hexdigest()


def reverse_headers(
    key: bytes,
    *,
    method: str,
    path: str,
    body: bytes,
    database: str,
    timestamp: int,
) -> dict[str, str]:
    return {
        EVENT_TIMESTAMP_HEADER: str(timestamp),
        EVENT_SIGNATURE_HEADER: reverse_signature(key, timestamp=timestamp, method=method, path=path, body=body),
        DATABASE_HEADER: database,
    }


def verify_reverse_request(
    key: bytes,
    *,
    timestamp: str | None,
    signature: str | None,
    method: str,
    path: str,
    body: bytes,
    now: float,
) -> bool:
    """Verify an Odoo -> pbx-agent signed request; returns ``False`` for any malformed, stale, or mismatched input."""
    if not isinstance(timestamp, str) or not TIMESTAMP_VALUE.fullmatch(timestamp):
        return False
    if not isinstance(signature, str) or not HEX_SIGNATURE.fullmatch(signature):
        return False
    if abs(int(now) - int(timestamp)) > REVERSE_MAX_SKEW_SECONDS:
        return False
    try:
        expected = reverse_signature(key, timestamp=timestamp, method=method, path=path, body=body)
    except UnicodeEncodeError:
        return False
    return hmac.compare_digest(expected, signature.lower())


def turn_rest_credentials(secret: str, extension: str, *, session_seconds: int, now: float) -> tuple[str, str]:
    """Per-session coturn ``use-auth-secret`` REST credentials (HMAC-SHA1, base64-encoded)."""
    expiry = int(now) + max(session_seconds * 2, 300)
    username = f"{expiry}:{extension}"
    digest = hmac.new(secret.encode("utf-8"), username.encode("utf-8"), hashlib.sha1).digest()
    credential = base64.b64encode(digest).decode("ascii")
    return username, credential


def recording_token(key: bytes, *, tenant_id: str, call_id: str, host: str, expires_at: int) -> str:
    """``<base64url payload>.<hex signature>`` binding ``(tenant, call, host, exp)`` under the tenant's reverse key."""
    if not isinstance(tenant_id, str) or not TENANT_ID.fullmatch(tenant_id):
        msg = "a recording token needs a valid tenant id"
        raise ValueError(msg)
    if not isinstance(call_id, str) or not CALL_ID.fullmatch(call_id):
        msg = "a recording token needs a call id of letters, digits, dot, underscore or hyphen"
        raise ValueError(msg)
    payload = canonical_json({"tenant": tenant_id, "call": call_id, "host": host, "exp": int(expires_at)})
    encoded = base64.urlsafe_b64encode(payload).rstrip(b"=").decode("ascii")
    signature = hmac.new(key, encoded.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{encoded}.{signature}"


def verify_recording_token(
    key: bytes,
    token: str,
    *,
    host: str,
    tenant_id: str,
    now: int,
) -> dict | None:
    """The payload of a valid token, or ``None`` for anything wrong: shape, signature, tenant, expiry, host or call id.

    Every rejection is the same ``None``, including a non-ASCII token, so a malformed or cross-tenant link is a 404
    and never leaks distinguishing error detail.
    """
    if not isinstance(token, str) or token.count(".") != 1:
        return None
    encoded, signature = token.split(".")
    try:
        expected = hmac.new(key, encoded.encode("ascii"), hashlib.sha256).hexdigest()
        matched = hmac.compare_digest(expected, signature)
    except (UnicodeEncodeError, TypeError):
        return None
    if not matched:
        return None
    try:
        padded = encoded + "=" * (-len(encoded) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))
    except (ValueError, binascii.Error):
        return None
    if not isinstance(payload, dict) or set(payload) != TOKEN_FIELDS:
        return None
    token_tenant, call_id, token_host, expires_at = (
        payload["tenant"],
        payload["call"],
        payload["host"],
        payload["exp"],
    )
    if not isinstance(token_tenant, str) or not TENANT_ID.fullmatch(token_tenant):
        return None
    if not hmac.compare_digest(token_tenant, tenant_id):
        return None
    if not isinstance(call_id, str) or not CALL_ID.fullmatch(call_id):
        return None
    if not isinstance(token_host, str) or token_host.lower() != host.lower():
        return None
    if not isinstance(expires_at, int) or isinstance(expires_at, bool) or expires_at <= now:
        return None
    return payload
