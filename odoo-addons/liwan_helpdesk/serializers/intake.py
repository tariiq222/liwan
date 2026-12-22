# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The wire shapes of the Support Desk intake: the product's request, the intake rows and the request type rows.

The request a product sends is data, never markup: every string is stripped, bounded and refused when it holds a
control character, and anything the contract does not name is a 422. Nothing here reads a raw ORM result.
"""
import unicodedata

from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_helpdesk.models.helpdesk_intake import NAME_MAX
from odoo.addons.liwan_helpdesk.models.helpdesk_request_type import (
    ARABIC,
    ENGLISH,
    NEXT_STEP_MAX,
    REQUEST_TYPE_CODES,
)
from odoo.addons.liwan_helpdesk.models.helpdesk_settings import PRIORITIES

REQUEST_FIELDS = frozenset({'type', 'subject', 'body', 'application', 'page', 'user'})
USER_FIELDS = frozenset({'name', 'email', 'login'})
INTAKE_FIELDS = frozenset({'name', 'enabled', 'team_id', 'category_id', 'priority'})
REQUEST_TYPE_FIELDS = frozenset({'team_id', 'next_step_ar', 'next_step_en'})
SUBJECT_MAX = 200
BODY_MAX = 5000
APPLICATION_MAX = 64
PAGE_MAX = 2048
NAME_FIELD_MAX = 200
LOGIN_MAX = 200
EMAIL_MAX = 254
# One character rule for every string, mirrored by the zod contract: control characters are refused (a body keeps its
# line breaks and tabs), and so are lone surrogates and the bidi embeddings, overrides and isolates that reorder
# what a reader sees. Joiners and the left-to-right, right-to-left and Arabic letter marks stay: Arabic and emoji need them.
MULTILINE_ALLOWED = frozenset('\n\r\t')
# What zod's ``.trim()`` and ``/\s/`` (JavaScript) call white space: the same set here, so both sides cut and refuse alike.
# Python's own ``strip()`` also cuts U+001C to U+001F and U+0085, which JavaScript keeps (those are refused as controls).
JS_WHITESPACE = (
    '\t\n\v\f\r \u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a'
    '\u2028\u2029\u202f\u205f\u3000\ufeff'
)
BIDI_CONTROLS = frozenset(chr(code) for code in (*range(0x202A, 0x202F), *range(0x2066, 0x206A)))


def reject(message, field):
    raise ApiError(422, 'invalid', message, field=field)


def refused_character(char, allowed):
    category = unicodedata.category(char)
    return char in BIDI_CONTROLS or category == 'Cs' or (category == 'Cc' and char not in allowed)


def text(value, field, maximum, *, multiline=False):
    """``value`` stripped, when it is a non-empty string of at most ``maximum`` characters with no control character."""
    if not isinstance(value, str):
        reject('must be text', field)
    value = value.strip(JS_WHITESPACE)
    if not value or len(value) > maximum:
        reject('must be 1 to %d characters' % maximum, field)
    allowed = MULTILINE_ALLOWED if multiline else frozenset()
    if any(refused_character(char, allowed) for char in value):
        reject('must not contain control or direction-override characters', field)
    return value


def email(value):
    value = text(value, 'user.email', EMAIL_MAX)
    local, _at, domain = value.partition('@')
    if not local or not domain or '@' in domain or any(char in JS_WHITESPACE for char in value):
        reject('must be an email address', 'user.email')
    return value


def page(value):
    value = text(value, 'page', PAGE_MAX)
    if not value.startswith('/'):
        reject('must start with /', 'page')
    return value


def parse_request(payload):
    """The clean values of a product's request, or a 422 naming the field.

    No customer is named here: the ticket belongs to the key's own customer.
    """
    if not isinstance(payload, dict) or set(payload) - REQUEST_FIELDS:
        raise ApiError(422, 'invalid', 'Invalid request fields.')
    user = payload.get('user')
    if not isinstance(user, dict) or set(user) - USER_FIELDS:
        reject('must name the requester', 'user')
    if payload.get('type') not in REQUEST_TYPE_CODES:
        reject('unknown request type', 'type')
    values = {
        'type': payload['type'],
        'subject': text(payload.get('subject'), 'subject', SUBJECT_MAX),
        'body': text(payload.get('body'), 'body', BODY_MAX, multiline=True),
        'name': text(user.get('name'), 'user.name', NAME_FIELD_MAX),
        'email': email(user.get('email')),
        'login': text(user.get('login'), 'user.login', LOGIN_MAX),
        'page': page(payload.get('page')),
    }
    if 'application' in payload:
        values['application'] = text(payload['application'], 'application', APPLICATION_MAX)
    return values


def ref(record):
    return {'id': record.id, 'name': record.name} if record else None


def dump_intake(intake):
    return {
        'id': intake.id,
        'name': intake.name,
        'enabled': intake.active,
        'team': ref(intake.team_id),
        'category': ref(intake.category_id),
        'priority': intake.priority or None,
    }


def dump_request_type(row):
    return {
        'code': row.code,
        'team': ref(row.team_id),
        'next_step_ar': row._liwan_next_step(ARABIC),
        'next_step_en': row._liwan_next_step(ENGLISH),
    }


def _optional_id(payload, field):
    value = payload[field]
    if value is None:
        return None
    if type(value) is not int or value <= 0:
        reject('must be a record id', field)
    return value


def parse_intake(payload, *, create):
    """The values of an intake write; a create names its ``name``, an update any subset of the fields."""
    if not isinstance(payload, dict) or set(payload) - INTAKE_FIELDS:
        raise ApiError(422, 'invalid', 'Invalid request fields.')
    if create and 'name' not in payload:
        reject('is required', 'name')
    values = {}
    if 'name' in payload:
        values['name'] = text(payload['name'], 'name', NAME_MAX)
    if 'enabled' in payload:
        if type(payload['enabled']) is not bool:
            reject('must be true or false', 'enabled')
        values['active'] = payload['enabled']
    for field in ('team_id', 'category_id'):
        if field in payload:
            values[field] = _optional_id(payload, field)
    if 'priority' in payload:
        if payload['priority'] is not None and payload['priority'] not in dict(PRIORITIES):
            reject('unknown priority', 'priority')
        values['priority'] = payload['priority']
    return values


def parse_request_type(payload):
    """The values of a request type write: the team and the two next step texts (``null`` clears each)."""
    if not isinstance(payload, dict) or set(payload) - REQUEST_TYPE_FIELDS:
        raise ApiError(422, 'invalid', 'Invalid request fields.')
    values = {}
    if 'team_id' in payload:
        values['team_id'] = _optional_id(payload, 'team_id')
    for field in ('next_step_ar', 'next_step_en'):
        if field in payload:
            # ``null`` returns the text to its default: nothing is stored.
            values[field] = False if payload[field] is None else text(payload[field], field, NEXT_STEP_MAX, multiline=True)
    return values
