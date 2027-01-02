# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The wire shapes of a lead intake: its settings (``/api/v1/crm/intakes``) and the lead submission body."""
import re
import unicodedata
from uuid import UUID

from odoo.tools import email_normalize

from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_crm.models.crm_lead import EMAIL_MAX, NAME_MAX
from odoo.addons.liwan_crm.models.crm_lead_intake import (
    DEDUPS,
    HUMAN_CHECKS,
    MODES,
    PER_CLIENT_LIMIT_RANGE,
    RATE_LIMIT_RANGE,
    SUBMISSION_PURPOSES,
)
from odoo.addons.liwan_crm.serializers.opportunity import parse_id, parse_text

BOOLEANS = ('active', 'business_email_only', 'allow_sales_requests')
ENUMS = {'dedup': DEDUPS, 'human_check': HUMAN_CHECKS, 'submission_purpose': SUBMISSION_PURPOSES}
RANGES = {
    'rate_limit_per_minute': RATE_LIMIT_RANGE,
    'per_client_limit_per_minute': PER_CLIENT_LIMIT_RANGE,
}
IDS = ('source_id', 'team_id', 'user_id')
# Fields of the create body; the patch body takes the same without ``mode``, plus ``revision``.
PATCH_FIELDS = ('name', *BOOLEANS, *ENUMS, *RANGES, *IDS, 'tag_ids')
CREATE_FIELDS = (*PATCH_FIELDS, 'mode')

PHONE_MAX = 32
COMPANY_MAX = 200
MESSAGE_MAX = 5000
PAGE_URL_MAX = 2048
TOKEN_MAX = 2048
# Only the message may span lines; every other body text is one line, and no text holds a NUL or another control character.
MULTILINE_FIELDS = ('message',)
MULTILINE_ALLOWED = '\n\r\t'
LINE_BREAKING_CHARACTERS = frozenset('\u2028\u2029\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069')
KEY_ECHO_MAX = 64
LEAD_FIELDS = ('name', 'email', 'phone', 'company', 'message', 'page_url', 'human_check_token', 'sales_request')


def dump_intake(intake, turnstile):
    """``turnstile`` is the usable Turnstile connection of the company, or an empty recordset."""
    source = intake.source_id
    return {
        'id': intake.id,
        'name': intake.name,
        'active': intake.active,
        'mode': intake.mode,
        'submission_purpose': intake.submission_purpose,
        'source_id': source.id,
        'source_name': source.name,
        'source_code': source.code or None,
        'team_id': intake.team_id.id or None,
        'team_name': intake.team_id.name or None,
        'user_id': intake.user_id.id or None,
        'user_name': intake.user_id.name or None,
        'tag_ids': intake.tag_ids.ids,
        'tags': [{'id': tag.id, 'name': tag.name} for tag in intake.tag_ids],
        'dedup': intake.dedup,
        'business_email_only': intake.business_email_only,
        'allow_sales_requests': intake.allow_sales_requests,
        'human_check': intake.human_check,
        'human_check_available': bool(turnstile),
        'turnstile_site_key': turnstile.external_id or None,
        'rate_limit_per_minute': intake.rate_limit_per_minute,
        'per_client_limit_per_minute': intake.per_client_limit_per_minute,
        'revision': intake.revision,
    }


def parse_intake_body(payload, *, creating):
    """Validate a create or patch body into ``(revision, values)``; ``revision`` is None on create.

    ``values`` holds model fields (a create without ``mode`` is a ``server`` intake), ``tag_ids`` as the sorted distinct ids. Whether the records the ids name exist and
    belong to the company, and the rules that cross fields, are the route's.
    """
    allowed = CREATE_FIELDS if creating else (*PATCH_FIELDS, 'revision')
    unknown = sorted(set(payload) - set(allowed))
    if unknown:
        raise ApiError(422, 'invalid', 'field is not writable', field=unknown[0])
    revision = None
    if not creating:
        revision = payload.get('revision')
        if type(revision) is not int or revision < 1:
            raise ApiError(422, 'invalid', 'revision must be a positive integer', field='revision')
        if not set(payload) - {'revision'}:
            raise ApiError(422, 'invalid', 'send at least one field to change', field='revision')
    required = ('name', 'source_id') if creating else ()
    missing = [name for name in required if name not in payload]
    if missing:
        raise ApiError(422, 'invalid', 'field is required', field=missing[0])
    values = {'mode': 'server'} if creating else {}
    for name in payload:
        if name != 'revision':
            values[name] = _parse_field(name, payload[name])
    return revision, values


def _parse_field(name, value):
    if name == 'name':
        return parse_text(value, name, NAME_MAX)
    if name == 'mode':
        return _enum(name, value, MODES)
    if name in ENUMS:
        return _enum(name, value, ENUMS[name])
    if name in BOOLEANS:
        if type(value) is not bool:
            raise ApiError(422, 'invalid', 'must be true or false', field=name)
        return value
    if name in RANGES:
        low, high = RANGES[name]
        if type(value) is not int or not low <= value <= high:
            raise ApiError(422, 'invalid', f'must be a whole number from {low} to {high}', field=name)
        return value
    if name == 'tag_ids':
        if not isinstance(value, list):
            raise ApiError(422, 'invalid', 'must be a list of tag ids', field=name)
        return sorted({parse_id(item, name) for item in value})
    if name == 'source_id' or value is not None:
        return parse_id(value, name)
    return None


def _enum(name, value, options):
    if value not in options:
        raise ApiError(422, 'invalid', 'value is not an allowed option', field=name)
    return value


# The lead submission

def _has_control_character(value, name):
    multiline = name in MULTILINE_FIELDS
    allowed = MULTILINE_ALLOWED if multiline else ''
    # Cc: control characters; Cs: lone surrogates, which no database or JSON encoder accepts. A single-line field also
    # refuses the characters that reorder or break its line (bidirectional embeddings, overrides and isolates, the
    # line and paragraph separators), which could disguise what a record shows.
    return any(
        (unicodedata.category(char) in ('Cc', 'Cs') and char not in allowed)
        or (not multiline and char in LINE_BREAKING_CHARACTERS)
        for char in value
    )


def body_text(body, name, maximum, *, required=False):
    """The stripped one-line (or multiline) text of ``body[name]``, or '' when absent; 422 naming the field."""
    value = body.get(name)
    if value is None and not required:
        return ''
    if not isinstance(value, str) or (required and not value.strip()) or len(value) > maximum:
        raise ApiError(422, 'invalid', f'must be text of {1 if required else 0} to {maximum} characters', field=name)
    if _has_control_character(value, name):
        raise ApiError(422, 'invalid', 'must not contain control characters', field=name)
    return value.strip()


def parse_lead_body(body):
    """Validate the body of a lead submission into the dict the intake stores, or 422 ``invalid`` naming the field.

    ``email`` is normalized to lower case or empty, ``phone`` is the raw text (the route normalizes it in the
    tenant's phone country), and ``human_check_token`` is passed through for the human check.
    """
    unknown = sorted(set(body) - set(LEAD_FIELDS))
    if unknown:
        # The caller chose the key name: echo no more than a short prefix of it.
        raise ApiError(422, 'invalid', 'field is not accepted', field=unknown[0][:KEY_ECHO_MAX])
    name = body_text(body, 'name', NAME_MAX, required=True)
    email = body_text(body, 'email', EMAIL_MAX)
    normalized = email_normalize(email, strict=True) if email else ''
    if email and normalized != email.lower():
        raise ApiError(422, 'invalid', 'must be a valid email address', field='email')
    phone = body_text(body, 'phone', PHONE_MAX)
    if not normalized and not phone:
        raise ApiError(422, 'invalid', 'send an email or a phone', field='email')
    page_url = body_text(body, 'page_url', PAGE_URL_MAX)
    if page_url and not page_url.startswith('https://'):
        raise ApiError(422, 'invalid', 'must be an https address', field='page_url')
    parsed = {
        'name': name,
        'email': normalized or '',
        'phone': phone,
        'company': body_text(body, 'company', COMPANY_MAX),
        'message': body_text(body, 'message', MESSAGE_MAX),
        'page_url': page_url,
        'human_check_token': body_text(body, 'human_check_token', TOKEN_MAX),
    }
    if 'sales_request' in body:
        if set(body) != {'name', 'email', 'phone', 'company', 'sales_request'} or not all(parsed[name] for name in ('email', 'phone', 'company')):
            raise ApiError(422, 'invalid', 'a sales request needs the original registration identity only', field='sales_request')
        parsed['sales_request'] = parse_sales_request(body['sales_request'])
    return parsed


def parse_sales_request(body):
    """Only the explicitly consented structured quote; alternate contacts are not verified identities."""
    field = 'sales_request'
    if not isinstance(body, dict):
        raise ApiError(422, 'invalid', 'must be a sales request', field=field)
    contact = body.get('contact')
    required = {'id', 'company', 'activity', 'contact'}
    if contact == 'alternate':
        required |= {'contact_name', 'contact_mobile'}
    if contact not in ('registered', 'alternate') or set(body) != required:
        raise ApiError(422, 'invalid', 'send only the fields of the selected contact', field=field)
    try:
        identifier = str(UUID(body['id']))
    except (TypeError, ValueError, AttributeError):
        raise ApiError(422, 'invalid', 'id must be a UUID', field=field) from None
    if not re.fullmatch(r'[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}', body['id']):
        raise ApiError(422, 'invalid', 'id must be a canonical UUID', field=field)
    parsed = {name: body_text(body, name, 120, required=True) for name in ('company', 'activity')}
    parsed.update(id=identifier, contact=contact)
    if contact == 'alternate':
        parsed['contact_name'] = body_text(body, 'contact_name', 120, required=True)
        mobile = body.get('contact_mobile')
        if not isinstance(mobile, str) or not re.fullmatch(r'\+[1-9][0-9]{7,14}', mobile):
            raise ApiError(422, 'invalid', 'send an E.164 mobile number', field=field)
        parsed['contact_mobile'] = mobile
    return parsed
