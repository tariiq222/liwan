# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The body of a lead reference write (``PUT /api/v1/integration/crm/leads/<id>/reference``)."""
import re
from datetime import datetime, timedelta
from urllib.parse import urlsplit

from odoo import fields

from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_crm.models.lead_reference import (
    DETAIL_MAX,
    EXTERNAL_ID_MAX,
    KIND_MAX,
    STATES,
    TITLE_MAX,
    URL_MAX,
)
from odoo.addons.liwan_crm.serializers.intake import KEY_ECHO_MAX, body_text

REFERENCE_FIELDS = ('kind', 'id', 'title', 'state', 'detail', 'url', 'expires_at', 'reported_at')
UTC_TIME = re.compile(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,6})?Z', re.ASCII)
# How far ahead of the server's clock a caller's ``reported_at`` may be.
CLOCK_AHEAD_MAX = timedelta(seconds=300)
URL_SCHEMES = ('http', 'https')


def _utc_time(value, name):
    invalid = ApiError(422, 'invalid', 'must be a UTC time such as 2026-01-31T09:00:00Z', field=name)
    if not isinstance(value, str) or not UTC_TIME.fullmatch(value):
        raise invalid
    try:
        return datetime.strptime(value, '%Y-%m-%dT%H:%M:%S.%fZ' if '.' in value else '%Y-%m-%dT%H:%M:%SZ')
    except ValueError as error:
        raise invalid from error


def _web_url(value):
    """``value`` as a link a browser may follow (http or https with a host), or False when there is none."""
    if not value:
        return False
    invalid = ApiError(422, 'invalid', 'must be an http or https address', field='url')
    try:
        parts = urlsplit(value)
        # Reading the port is what validates it: one that is not a number up to 65535 raises.
        host, _port = parts.hostname, parts.port
    except ValueError as error:
        raise invalid from error
    if parts.scheme not in URL_SCHEMES or not host or any(char.isspace() for char in value):
        raise invalid
    return value


def parse_reference_body(body):
    """Validate the body of a reference write into the values of the reference, or 422 ``invalid`` naming the field.

    Every optional value is present in the result (False when the body has none), so a write replaces the reference.
    """
    unknown = sorted(set(body) - set(REFERENCE_FIELDS))
    if unknown:
        raise ApiError(422, 'invalid', 'field is not accepted', field=unknown[0][:KEY_ECHO_MAX])
    state = body.get('state')
    if state not in STATES:
        raise ApiError(422, 'invalid', 'value is not an allowed option', field='state')
    reported_at = _utc_time(body.get('reported_at'), 'reported_at')
    if reported_at > fields.Datetime.now() + CLOCK_AHEAD_MAX:
        raise ApiError(422, 'invalid', 'is ahead of the server clock', field='reported_at')
    expires_at = body.get('expires_at')
    return {
        'kind': body_text(body, 'kind', KIND_MAX, required=True),
        'external_id': body_text(body, 'id', EXTERNAL_ID_MAX, required=True),
        'title': body_text(body, 'title', TITLE_MAX, required=True),
        'state': state,
        'detail': body_text(body, 'detail', DETAIL_MAX) or False,
        'url': _web_url(body_text(body, 'url', URL_MAX)),
        'expires_at': False if expires_at is None else _utc_time(expires_at, 'expires_at'),
        'reported_at': reported_at,
    }
