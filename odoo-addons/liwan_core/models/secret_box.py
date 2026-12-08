# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Seal stored secrets as ``key_id.Fernet_token`` with the deployment keyring.

Each ring entry is a URL-safe base64 encoding of a master key of at least 32 bytes.
HKDF-SHA256 binds the selected key to the purpose and database identity (``database.uuid``).
"""
import base64
import binascii
import logging
import os
import re

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

KEYS_ENV = 'LIWAN_SECRET_KEYS'
KEY_ID_ENV = 'LIWAN_SECRET_KEY_ID'
MIN_MASTER_KEY_BYTES = 32
FERNET_KEY_BYTES = 32
DATABASE_UUID_PARAM = 'database.uuid'
KEY_ID = re.compile(r'[a-z0-9_-]{1,32}')
FERNET_TOKEN = re.compile(r'[A-Za-z0-9_-]+={0,2}')
FERNET_VERSION = 0x80
FERNET_OVERHEAD = 1 + 8 + 16 + 32  # Version, timestamp, IV, and HMAC.
FERNET_BLOCK_BYTES = 16


def _keyring(env):
    current = os.environ.get(KEY_ID_ENV, '').strip()
    masters = {}
    for entry in os.environ.get(KEYS_ENV, '').strip().split(','):
        key_id, _, secret = entry.partition(':')
        key_id = key_id.strip()
        if not KEY_ID.fullmatch(key_id) or key_id in masters:
            raise UserError(env._('Secret storage is not configured.'))
        try:
            master = base64.b64decode(secret, altchars=b'-_', validate=True)
        except (binascii.Error, ValueError):
            raise UserError(env._('Secret storage is not configured.')) from None
        if len(master) < MIN_MASTER_KEY_BYTES or base64.urlsafe_b64encode(master).decode() != secret:
            raise UserError(env._('Secret storage is not configured.'))
        masters[key_id] = master
    if current not in masters:
        raise UserError(env._('Secret storage is not configured.'))
    return current, masters


def _fernet(env, purpose, master):
    database_uuid = env['ir.config_parameter']._get_param(DATABASE_UUID_PARAM)
    if not database_uuid:
        raise UserError(env._('Secret storage is not configured.'))
    derived = HKDF(
        algorithm=hashes.SHA256(), length=FERNET_KEY_BYTES, salt=None,
        info=purpose.encode() + b':' + database_uuid.encode(),
    ).derive(master)
    return Fernet(base64.urlsafe_b64encode(derived))


def encrypt(env, purpose, plain):
    current, masters = _keyring(env)
    token = _fernet(env, purpose, masters[current]).encrypt(plain.encode()).decode()
    return f'{current}.{token}'


def stored_key_id(value):
    """Return a label only from a structurally valid envelope; this does not authenticate it."""
    key_id, _, body = value.partition('.')
    if not KEY_ID.fullmatch(key_id) or not FERNET_TOKEN.fullmatch(body):
        return None
    try:
        raw = base64.b64decode(body, altchars=b'-_', validate=True)
    except (binascii.Error, ValueError):
        return None
    payload_size = len(raw) - FERNET_OVERHEAD
    if (payload_size <= 0 or payload_size % FERNET_BLOCK_BYTES or raw[0] != FERNET_VERSION
            or base64.urlsafe_b64encode(raw).decode() != body):
        return None
    return key_id


def _opening_key(masters, token):
    key_id = stored_key_id(token)
    if key_id is None:
        raise InvalidToken
    if key_id not in masters:
        _logger.warning('Stored secret names key id %s, which is not in the ring.', key_id)
        raise InvalidToken
    return masters[key_id], token.partition('.')[2]


def decrypt(env, purpose, token):
    _, masters = _keyring(env)
    try:
        master, body = _opening_key(masters, token)
        return _fernet(env, purpose, master).decrypt(body.encode()).decode()
    except (InvalidToken, UnicodeDecodeError):
        raise UserError(env._('A stored secret cannot be decrypted with the configured key.')) from None
