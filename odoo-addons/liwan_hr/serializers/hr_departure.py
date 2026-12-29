# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The base employee departure, stored on stock ``hr.version`` fields."""
from odoo import fields
from odoo.tools.mail import html2plaintext

from odoo.addons.liwan_api.controllers.common import ApiError, parse_positive_int
from odoo.addons.liwan_api.serializers.common import ref
from odoo.addons.liwan_hr.serializers.dates import parse_optional_date

DEPARTURE_CREATE_FIELDS = {
    'departure_date', 'departure_reason_id', 'description', 'set_contract_end',
}
DEPARTURE_PATCH_FIELDS = {'departure_date', 'departure_reason_id', 'description'}


def _reject_unknown(payload, allowed):
    unknown = sorted(set(payload) - allowed)
    if unknown:
        raise ApiError(422, 'invalid', f'unknown field: {unknown[0]}', field=unknown[0])


def dump_departure(employee, *, include_description=True):
    return {
        'employee': ref(employee),
        'active': bool(employee.active),
        'departure_date': fields.Date.to_string(employee.departure_date) if employee.departure_date else None,
        'reason': ref(employee.departure_reason_id) if employee.departure_date else None,
        'description': (html2plaintext(employee.departure_description or '').strip()
                        if include_description and employee.departure_date else None),
    }


def parse_departure_create(payload):
    """Validate a departure registration: date and reason are required."""
    _reject_unknown(payload, DEPARTURE_CREATE_FIELDS)
    description = _description(payload)
    set_contract_end = payload.get('set_contract_end', True)
    if not isinstance(set_contract_end, bool):
        raise ApiError(422, 'invalid', 'set_contract_end must be a boolean', field='set_contract_end')
    return {
        'departure_date': _required_date(payload, 'departure_date'),
        'departure_reason_id': parse_positive_int(payload.get('departure_reason_id'), 'departure_reason_id'),
        'description': description,
        'set_contract_end': set_contract_end,
    }


def parse_departure_patch(payload):
    """Validate a departure patch; every listed key is optional, at least one is required."""
    _reject_unknown(payload, DEPARTURE_PATCH_FIELDS)
    vals = {}
    if 'departure_date' in payload:
        vals['departure_date'] = _required_date(payload, 'departure_date')
    if 'departure_reason_id' in payload:
        vals['departure_reason_id'] = parse_positive_int(
            payload.get('departure_reason_id'), 'departure_reason_id',
        )
    if 'description' in payload:
        vals['departure_description'] = _description(payload)
    if not vals:
        raise ApiError(422, 'invalid', 'no fields to update')
    return vals


def _required_date(payload, field):
    value = parse_optional_date(payload.get(field), field)
    if not value:
        raise ApiError(422, 'invalid', f'{field} must be a YYYY-MM-DD date', field=field)
    return value


def _description(payload):
    value = payload.get('description', '')
    if not isinstance(value, str):
        raise ApiError(422, 'invalid', 'description must be a string', field='description')
    return value.strip()
