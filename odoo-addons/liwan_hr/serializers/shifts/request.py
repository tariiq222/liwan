# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The shape of a shift change request and the bodies that decide or withdraw it."""
from odoo import fields

from odoo.addons.liwan_api.controllers.common import ApiError, parse_positive_int
from odoo.addons.liwan_api.serializers.common import iso, ref
from odoo.addons.liwan_hr.serializers.assets.common import reject_unknown

STATES = ('pending', 'applied', 'rejected', 'withdrawn')
MAX_REASON_LENGTH = 1000


def dump_shift_request(request):
    return {
        'id': request.id,
        'employee': ref(request.employee_id),
        'requested_by': ref(request.requested_by_id),
        'date_start': fields.Date.to_string(request.date_start),
        'date_end': fields.Date.to_string(request.date_end) or None,
        'note': request.note,
        'state': request.state,
        'rejection_reason': request.rejection_reason or None,
        'decided_by': ref(request.decided_by_id),
        'decided_at': iso(request.decided_at),
        'assignment_id': request.assignment_id.id or None,
        'schedule': ref(request.schedule_id),
        'can_withdraw': request._liwan_can_withdraw(),
        'created_at': iso(request.create_date),
    }


def parse_state_filter(value):
    if value in (None, ''):
        return None
    if value not in STATES:
        raise ApiError(422, 'invalid', f"state must be one of {', '.join(STATES)}", field='state')
    return value


def parse_apply(payload):
    """The id of the schedule the request is applied with."""
    reject_unknown(payload, ('schedule_id',))
    return parse_positive_int(payload.get('schedule_id'), 'schedule_id')


def parse_reject(payload):
    """The reason of a rejection, trimmed."""
    reject_unknown(payload, ('reason',))
    reason = payload.get('reason')
    if not isinstance(reason, str) or not 0 < len(reason.strip()) <= MAX_REASON_LENGTH:
        raise ApiError(422, 'invalid', f'reason must be 1 to {MAX_REASON_LENGTH} characters', field='reason')
    return reason.strip()


def parse_withdraw(payload):
    """A withdrawal carries nothing."""
    reject_unknown(payload, ())
