# Part of Odoo. See LICENSE file for full copyright and licensing details.
import contextlib
import functools

from psycopg2.errors import UniqueViolation

from odoo.exceptions import AccessError, MissingError
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_hr.rules import LiwanHrRule


def own_employee(*, public=False, required=False):
    """The caller's own employee in the request company, or an empty record.

    A personal route (``serves_own_data``) runs in the home company, where the employment lives; any other
    route looks in the company the session works in. ``public`` reads the public record, which carries no
    private employment fields. ``required`` answers 422 instead of an empty record.
    """
    if public:
        employee = request.env['hr.employee.public'].search([
            ('user_id', '=', request.env.uid),
            ('company_id', '=', request.env.company.id),
        ], limit=1)
    else:
        employee = request.env.user.employee_ids.filtered(
            lambda record: record.company_id == request.env.company,
        )[:1]
    if required and not employee:
        raise ApiError(422, 'invalid', 'the current user has no employee record in this company')
    return employee


def asks_for_own_data(arguments):
    """The ``serves_own_data`` predicate of a route that also serves other people: the client sends ``mine=1`` for the caller's own."""
    return arguments.get('mine') == '1'


def related_record(model, record_id, field):
    """A record a payload names (a manager, a department) among the current companies the caller may read.

    A target that is missing, in another company or hidden by access answers a 422 on ``field``, not an opaque
    403 or 404 with Odoo's own wording.
    """
    record = request.env[model].browse(int(record_id))
    try:
        if not record.exists():
            raise ApiError(422, 'invalid', f'{field} does not reference an existing record', field=field)
        if record.company_id not in request.env.companies:
            raise ApiError(422, 'invalid', f'{field} is outside the current company', field=field)
        record.check_access('read')
    except AccessError:
        raise ApiError(422, 'invalid', f'{field} is not available', field=field) from None
    return record


def hr_rule_handler(func):
    """Translate structured HR model refusals before ``api_handler`` runs."""
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except LiwanHrRule as error:
            raise ApiError(
                error.status, error.code, error.message, error.field, error.details,
            ) from None
    return wrapper


@contextlib.contextmanager
def unique_conflict(message):
    """Run a write a concurrent request may win on a UNIQUE constraint: the loser answers 409, never a 500.

    The savepoint flushes on exit, so the violation surfaces here and the transaction stays usable.
    Wrap only a block whose one UNIQUE key is the raced row's: every UniqueViolation inside answers 409, so a
    second constrained table written in the same block would hide its own fault behind a conflict. The audit
    rows written alongside carry no UNIQUE constraint.
    """
    try:
        with request.env.cr.savepoint():
            yield
    except UniqueViolation as error:
        raise ApiError(409, 'conflict', message) from error


def _employee(employee_id, *, current_company=False):
    """An employee in the pinned company scope, optionally restricted to the current company."""
    company_ids = [request.env.company.id] if current_company else request.env.companies.ids
    employee = request.env['hr.employee'].with_context(active_test=False).search([
        ('id', '=', employee_id),
        ('company_id', 'in', company_ids),
    ], limit=1)
    if not employee:
        raise MissingError(request.env._(
            '%(model)s %(id)s does not exist', model='hr.employee', id=employee_id,
        ))
    return employee


def _is_own_employee(employee):
    """Whether EMPLOYEE is the caller's own employee record: the self-decision case."""
    return bool(employee) and employee in request.env.user.employee_ids


def _reject_self_decision(employee):
    if _is_own_employee(employee):
        raise ApiError(403, 'forbidden', 'the caller cannot decide on their own employee record')
