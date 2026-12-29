# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Customer-side support-entry authentication; never opens or authorizes a session.

The normative protocol lives in packages/commercial-contracts/src/support-entry.ts.
Configuration is injected by the trusted operator, never by a browser or tenant
setting. This module has no Odoo registry, database, environment or network access.
"""
import base64
import binascii
import json
import math
import re
import time
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

_KEY_SETTING = 'SUPPORT_ENTRY_PUBLIC_KEYS'
_KEY_ID = re.compile(r'[A-Za-z0-9_-]{1,32}')
_UUID = re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}')
_MAX_INTEGER = (1 << 53) - 1
_TEST_PUBLIC_KEY = 'KU1RwJo9y_Qkrx28M0uaV4bmXkNtMf8LWbGjgU4ncys'
# These are the prohibited encodings specified by the contract, not a signature implementation.
_SMALL_ORDER_Y = frozenset((
    0, 1, (1 << 255) - 20,
    int.from_bytes(bytes.fromhex('26e8958fc2b227b045c3f489f2ef98f0d5dfac05d3c63339b13802886d53fc05'), 'little'),
    int.from_bytes(bytes.fromhex('c7176a703d4dd84fba3c0b760d10670f2a2053fa2c39ccc64ec7fd7792ac037a'), 'little'),
))
_FORBIDDEN_NAME = re.compile(r'[\x00-\x1f\x7f-\x9f\u2028-\u202e\u2066-\u2069\ud800-\udfff]')
_VISIBLE_NAME = re.compile(
    r'[^\u0020\u00a0\u00ad\u034f\u061c\u115f-\u1160\u1680\u17b4-\u17b5\u180b-\u180f'
    r'\u2000-\u200f\u202f\u205f-\u2065\u206a-\u206f\u2800\u3000\u3164\ufe00-\ufe0f'
    r'\ufeff\uffa0\ufff0-\ufffb\U0001bca0-\U0001bca3\U0001d173-\U0001d17a\U000e0000-\U000e0fff]',
)


class SupportEntryConfigError(ValueError):
    """A trusted setting is invalid; its value must never enter the error."""


class SupportEntryRefused(ValueError):
    """The reason is internal evidence; callers expose only the public message."""

    def __init__(self, reason: str):
        super().__init__('support_entry_refused')
        self.reason = reason


@dataclass(frozen=True, slots=True)
class SupportEntryEmployee:
    id: int
    name: str


@dataclass(frozen=True, slots=True)
class CheckedSupportEntry:
    """Authentic claims only: consumption, live authority and session gates remain."""

    entry_id: str
    workspace_id: str
    employee: SupportEntryEmployee
    iat: int
    exp: int


@dataclass(frozen=True, slots=True)
class SupportEntryConfig:
    public_keys: Mapping[str, Ed25519PublicKey]

    @property
    def enabled(self) -> bool:
        return bool(self.public_keys)


def _decode_segment(segment: str) -> bytes:
    raw = base64.b64decode(
        (segment + '=' * (-len(segment) % 4)).encode('ascii'), altchars=b'-_', validate=True,
    )
    if base64.urlsafe_b64encode(raw).decode('ascii').rstrip('=') != segment:
        raise ValueError
    return raw


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError
        result[key] = value
    return result


def load_support_entry_config(settings: Mapping, *, commercial_mode: str = 'non_saas') -> SupportEntryConfig:
    """Validate operator keys at startup; absence disables support entry in either mode.

    SUPPORT_ENTRY_PUBLIC_KEYS is a mapping or JSON object of kid to canonical raw
    32-byte public key. An explicitly configured empty/invalid value is an error.
    Non-SaaS accepts absence only and needs no vendor configuration or connection.
    """
    if commercial_mode not in ('saas', 'non_saas'):
        message = 'commercial_mode must be saas or non_saas'
        raise SupportEntryConfigError(message)
    if not isinstance(settings, Mapping):
        raise SupportEntryConfigError(f'{_KEY_SETTING} settings must be a mapping')
    if _KEY_SETTING not in settings:
        return SupportEntryConfig(MappingProxyType({}))
    if commercial_mode != 'saas':
        raise SupportEntryConfigError(f'{_KEY_SETTING} is only available in saas mode')
    value = settings[_KEY_SETTING]
    if isinstance(value, str):
        try:
            value = json.loads(value, object_pairs_hook=_unique_object)
        except (ValueError, RecursionError):
            raise SupportEntryConfigError(f'{_KEY_SETTING} must be a nonempty key map') from None
    if not isinstance(value, Mapping) or not value:
        raise SupportEntryConfigError(f'{_KEY_SETTING} must be a nonempty key map')
    keys = {}
    for kid, public_key in value.items():
        if not isinstance(kid, str) or not _KEY_ID.fullmatch(kid) or kid.startswith('test-'):
            raise SupportEntryConfigError(f'{_KEY_SETTING} contains an invalid or test key id')
        try:
            keys[kid] = _read_public_key(public_key)
        except (ValueError, UnicodeError, binascii.Error, UnsupportedAlgorithm):
            raise SupportEntryConfigError(f'{_KEY_SETTING} contains an invalid or refused public key') from None
    return SupportEntryConfig(MappingProxyType(keys))


def _read_public_key(value) -> Ed25519PublicKey:
    raw = _decode_segment(value) if isinstance(value, str) else b''
    if len(raw) != 32 or value == _TEST_PUBLIC_KEY:
        raise ValueError
    y = (int.from_bytes(raw, 'little') & ((1 << 255) - 1)) % ((1 << 255) - 19)
    if y in _SMALL_ORDER_Y:
        raise ValueError
    return Ed25519PublicKey.from_public_bytes(raw)


def _json_constant(_value):
    raise ValueError


def _has_canonical_values(value) -> bool:
    if type(value) is int:
        return -_MAX_INTEGER <= value <= _MAX_INTEGER
    if isinstance(value, str):
        return not any(0xd800 <= ord(character) <= 0xdfff for character in value)
    if value is None or type(value) is bool:
        return True
    if isinstance(value, list):
        return all(_has_canonical_values(item) for item in value)
    if isinstance(value, dict):
        return all(_has_canonical_values(key) and _has_canonical_values(item) for key, item in value.items())
    return False


def _integer(value, minimum: int) -> bool:
    return type(value) is int and minimum <= value <= _MAX_INTEGER


def _valid_claims(payload) -> bool:
    if type(payload) is not dict or set(payload) != {'employee', 'entry_id', 'exp', 'iat', 'workspace_id'}:
        return False
    employee = payload['employee']
    if type(employee) is not dict or set(employee) != {'id', 'name'}:
        return False
    name = employee['name']
    return (
        _integer(employee['id'], 1) and isinstance(name, str) and 1 <= len(name) <= 120
        and not _FORBIDDEN_NAME.search(name) and bool(_VISIBLE_NAME.search(name))
        and all(isinstance(payload[key], str) and _UUID.fullmatch(payload[key]) for key in ('entry_id', 'workspace_id'))
        and _integer(payload['iat'], 0) and _integer(payload['exp'], 0)
    )


def _refuse(reason: str):
    raise SupportEntryRefused(reason) from None


def verify_support_entry(token: str, public_keys: Mapping[str, Ed25519PublicKey], *,
                         workspace_id: str | None, now: float | None = None) -> CheckedSupportEntry:
    """Apply the normative first-failure order using configured keys and local audience.

    The clock is Unix seconds, rounded down; omission uses the local clock. Never
    pass an audience or clock supplied by the requesting browser. No token is
    logged, retained or redeemed here. Even valid claims grant no customer access.
    """
    if not isinstance(token, str):
        _refuse('malformed')
    if len(token) > 2048:
        _refuse('too_long')
    parts = token.split('.')
    if len(parts) != 3 or not all(parts) or not _KEY_ID.fullmatch(parts[0]):
        _refuse('malformed')
    kid, segment, signature_segment = parts
    key = public_keys.get(kid)
    if key is None:
        _refuse('unknown_key')
    try:
        payload_bytes = _decode_segment(segment)
        signature = _decode_segment(signature_segment)
    except (ValueError, UnicodeError, binascii.Error):
        _refuse('bad_encoding')
    if len(signature) != 64:
        _refuse('bad_encoding')
    try:
        key.verify(signature, f'liwan-support-entry\n{kid}.{segment}'.encode('ascii'))
    except Exception:  # noqa: BLE001 -- the protocol requires every signature-library error to refuse, never escape.
        _refuse('bad_signature')
    try:
        payload = json.loads(payload_bytes.decode('utf-8'), parse_constant=_json_constant)
    except (ValueError, UnicodeError, RecursionError):
        _refuse('bad_payload')
    try:
        canonical = _has_canonical_values(payload) and json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8') == payload_bytes
    except (ValueError, UnicodeError, RecursionError):
        _refuse('non_canonical')
    if not canonical:
        _refuse('non_canonical')
    if not _valid_claims(payload):
        _refuse('bad_claims')
    iat, exp = payload['iat'], payload['exp']
    if not 0 < exp - iat <= 60:
        _refuse('bad_lifetime')
    if not workspace_id or payload['workspace_id'] != workspace_id:
        _refuse('foreign_workspace')
    clock = time.time() if now is None else now
    if type(clock) not in (int, float) or not math.isfinite(clock) or clock < 0:
        message = 'now must be nonnegative finite Unix seconds'
        raise ValueError(message)
    seconds = math.floor(clock)
    if iat > seconds + 30:
        _refuse('not_yet_valid')
    if seconds >= exp:
        _refuse('expired')
    return CheckedSupportEntry(
        payload['entry_id'], payload['workspace_id'], SupportEntryEmployee(**payload['employee']), iat, exp,
    )
