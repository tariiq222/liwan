# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.addons.liwan_api.controllers.access_admin import require_exact
from odoo.addons.liwan_api.controllers.common import ApiError

NAME_MAX_LENGTH = 80
SEQUENCE_RANGE = (0, 9999)


def dump_entry(entry):
    """The wire shape of a specialty and of a practitioner grade."""
    return {'id': entry.id, 'name': entry.name, 'sequence': entry.sequence, 'active': entry.active}


def parse_entry(payload, *, creating):
    """The values of a create or PATCH body of a specialty or a grade, or a 422 naming the field."""
    require_exact(payload, {'name', 'sequence'}, {'name'} if creating else ())
    values = {}
    if 'name' in payload:
        values['name'] = _parse_name(payload['name'])
    if 'sequence' in payload:
        values['sequence'] = _parse_sequence(payload['sequence'])
    return values


def _parse_name(value):
    name = value.strip() if isinstance(value, str) else ''
    if not 1 <= len(name) <= NAME_MAX_LENGTH:
        raise ApiError(422, 'invalid', f'must be 1 to {NAME_MAX_LENGTH} characters', field='name')
    return name


def _parse_sequence(value):
    low, high = SEQUENCE_RANGE
    if type(value) is not int or not low <= value <= high:
        raise ApiError(422, 'invalid', f'must be a whole number from {low} to {high}', field='sequence')
    return value
