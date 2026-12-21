# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The logo of a party on the wire: ``{name, mimetype, data}`` with base64 ``data``, checked before it is stored.

The stored field (``image_1920``) decodes and resizes the image itself and refuses one it cannot read.
"""
import base64
import binascii

from odoo.tools.mimetypes import guess_mimetype

from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

LOGO_FIELD = 'logo'
LOGO_KEYS = frozenset({'name', 'mimetype', 'data'})
LOGO_MIMETYPES = frozenset({'image/jpeg', 'image/png'})
LOGO_NAME_MAX = 255
MAX_LOGO_BYTES = 5 * 1024 * 1024
# Four base64 characters encode three bytes: the longest canonical text of MAX_LOGO_BYTES.
MAX_ENCODED_CHARS = 4 * ((MAX_LOGO_BYTES + 2) // 3)


def _refuse_logo(message):
    code = 'invalid'
    raise LiwanAccessRule(code, message, field=LOGO_FIELD, status=422)


def parse_logo(value):
    """The base64 image (bytes, as ``image_1920`` stores it) of a wire ``value``, or ``False`` for null (no logo);
    422 ``invalid`` on ``logo`` otherwise: JPEG or PNG only, at most 5 MB, and the bytes must be the format named."""
    if value is None:
        return False
    if not isinstance(value, dict) or set(value) != LOGO_KEYS:
        _refuse_logo('logo must be an object with name, mimetype and data')
    name, mimetype, data = value['name'], value['mimetype'], value['data']
    if not isinstance(name, str) or not name.strip() or len(name) > LOGO_NAME_MAX:
        _refuse_logo(f'the logo name is required, at most {LOGO_NAME_MAX} characters')
    if mimetype not in LOGO_MIMETYPES:
        _refuse_logo('the logo must be a JPEG or PNG')
    if not isinstance(data, str) or len(data) > MAX_ENCODED_CHARS:
        _refuse_logo('the logo must be base64 text of at most 5 MB')
    try:
        raw = base64.b64decode(''.join(data.split()), validate=True)
    except (binascii.Error, ValueError):
        _refuse_logo('the logo data must be valid base64')
    if not raw or len(raw) > MAX_LOGO_BYTES:
        _refuse_logo('the logo must not be empty or larger than 5 MB')
    if guess_mimetype(raw) != mimetype:
        _refuse_logo('the file is not the JPEG or PNG image it says')
    return base64.b64encode(raw)
