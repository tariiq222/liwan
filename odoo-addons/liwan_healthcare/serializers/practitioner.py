# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.addons.liwan_api.controllers.access_admin import require_exact
from odoo.addons.liwan_api.controllers.common import ApiError, parse_positive_int
from odoo.addons.liwan_api.serializers.common import parse_iso_date, ref
from odoo.addons.liwan_healthcare.models.practitioner import KINDS
from odoo.addons.liwan_healthcare.serializers.practitioner_lists import parse_name

NAME_MAX_LENGTH = 120
LICENSE_NUMBER_MAX_LENGTH = 64
# The fields that name another record.
LINKS = ('user_id', 'specialty_id', 'grade_id', 'supervisor_id')
NO_GRADE = 'none'


def dump_link(record):
    """A specialty, grade or practitioner as another record shows it, archived or not."""
    return {**ref(record, label='display_name'), 'active': record.active} if record else None


def dump_practitioner(practitioner, today):
    """The wire shape of a practitioner; ``today`` is the day its license is judged on."""
    expires_on = practitioner.license_expires_on
    return {
        'id': practitioner.id,
        'name': practitioner.display_name,
        'user': _dump_account(practitioner.user_id),
        'kind': practitioner.kind,
        'specialty': dump_link(practitioner.specialty_id),
        'grade': dump_link(practitioner.grade_id),
        'supervisor': dump_link(practitioner.supervisor_id),
        'license_number': practitioner.license_number or None,
        'license_expires_on': expires_on.isoformat() if expires_on else None,
        'license_expired': bool(expires_on and expires_on < today),
        'active': practitioner.active,
    }


def _dump_account(user):
    """The account in the shape of one item of ``/api/v1/people``."""
    return {'id': user.id, 'name': user.name, 'user_id': user.id} if user else None


def parse_practitioner(payload, *, creating):
    """The values of a create or PATCH body, False where the body clears a field, or a 422 naming the field."""
    require_exact(payload, PARSERS, {'kind'} if creating else ())
    return {field: parse(payload[field], field) for field, parse in PARSERS.items() if field in payload}


def parse_filters(args):
    """The domain of the ``kind``, ``specialty_id`` and ``grade_id`` query arguments; ``grade_id=none`` is no grade."""
    domain = []
    if args.get('kind'):
        domain.append(('kind', '=', _parse_kind(args['kind'], 'kind')))
    if args.get('specialty_id'):
        domain.append(('specialty_id', '=', parse_positive_int(args['specialty_id'], 'specialty_id')))
    if args.get('grade_id'):
        grade = args['grade_id']
        domain.append(('grade_id', '=', False if grade == NO_GRADE else parse_positive_int(grade, 'grade_id')))
    return domain


def _parse_link(value, field):
    return False if value is None else parse_positive_int(value, field)


def _parse_own_name(value, _field):
    return False if value is None else parse_name(value, NAME_MAX_LENGTH)


def _parse_kind(value, field):
    if value not in KINDS:
        raise ApiError(422, 'invalid', f'must be one of {", ".join(KINDS)}', field=field)
    return value


def _parse_license_number(value, field):
    if value is None:
        return False
    if not isinstance(value, str) or len(value.strip()) > LICENSE_NUMBER_MAX_LENGTH:
        raise ApiError(422, 'invalid', f'must be at most {LICENSE_NUMBER_MAX_LENGTH} characters', field=field)
    return value.strip() or False


def _parse_day(value, field):
    return parse_iso_date(value, field) or False


PARSERS = {
    'user_id': _parse_link,
    'name': _parse_own_name,
    'kind': _parse_kind,
    'specialty_id': _parse_link,
    'grade_id': _parse_link,
    'supervisor_id': _parse_link,
    'license_number': _parse_license_number,
    'license_expires_on': _parse_day,
}
