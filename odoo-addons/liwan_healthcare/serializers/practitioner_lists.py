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
        values['name'] = parse_name(payload['name'])
    if 'sequence' in payload:
        values['sequence'] = _parse_sequence(payload['sequence'])
    return values


def parse_name(value, max_length=NAME_MAX_LENGTH):
    """The trimmed ``name`` of a body, from 1 to ``max_length`` characters, or a 422 naming the field."""
    name = value.strip() if isinstance(value, str) else ''
    if not 1 <= len(name) <= max_length:
        raise ApiError(422, 'invalid', f'must be 1 to {max_length} characters', field='name')
    return name


def _parse_sequence(value):
    low, high = SEQUENCE_RANGE
    if type(value) is not int or not low <= value <= high:
        raise ApiError(422, 'invalid', f'must be a whole number from {low} to {high}', field='sequence')
    return value
