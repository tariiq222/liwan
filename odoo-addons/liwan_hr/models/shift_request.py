# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import ConcurrencyError, LockError, ValidationError

from .notification_types import SHIFT_REQUEST_KIND
from odoo.addons.liwan_hr.rules import LiwanHrRule

SHIFTS_MANAGE = 'hr.shifts.manage'
DECIDED_CODE = 'shift_request_decided'
OWN_DECISION_CODE = 'shift_request_own_decision'
EMPLOYEE_UNAVAILABLE_CODE = 'shift_request_employee_unavailable'


class LiwanHrShiftRequest(models.Model):
    """A change of one employee's shifts that someone asks for and the company's shift managers apply or reject.

    The requester names the period and says why; the shift manager who applies it picks the schedule.
    """

    _name = 'liwan.hr.shift.request'
    _description = 'LiwanOS HR shift change request'
    _liwan_scope = 'company'
    _order = 'id desc'

    company_id = fields.Many2one(
        'res.company', required=True, index=True, ondelete='cascade', default=lambda self: self.env.company,
    )
    employee_id = fields.Many2one('hr.employee', required=True, index=True, ondelete='cascade')
    requested_by_id = fields.Many2one('res.users', required=True, index=True, ondelete='restrict')
    date_start = fields.Date(required=True)
    date_end = fields.Date()
    note = fields.Text(required=True)
    state = fields.Selection(
        [('pending', 'Pending'), ('applied', 'Applied'), ('rejected', 'Rejected')],
        required=True, default='pending', index=True,
    )
    decided_by_id = fields.Many2one('res.users', readonly=True)
    decided_at = fields.Datetime(readonly=True)
    rejection_reason = fields.Text(readonly=True)
    assignment_id = fields.Many2one('hr.employee.calendar', readonly=True, ondelete='set null')

    _dates_ordered = models.Constraint(
        'CHECK(date_end IS NULL OR date_end >= date_start)', 'a shift request cannot end before it starts',
    )
    _note_filled = models.Constraint("CHECK(TRIM(note) != '')", 'a shift request needs a note')
    _pending_undecided = models.Constraint(
        "CHECK(state != 'pending' OR decided_at IS NULL)", 'a pending shift request has no decision time',
    )
    _rejection_explained = models.Constraint(
        "CHECK(state != 'rejected' OR TRIM(COALESCE(rejection_reason, '')) != '')", 'a rejected shift request needs a reason',
    )

    @api.constrains('employee_id', 'company_id')
    def _check_employee_company(self):
        for request in self:
            if request.employee_id.company_id != request.company_id:
                raise ValidationError(self.env._('The employee of a shift request belongs to another company.'))

    @api.model
    def _liwan_submit(self, employee_id, date_start, date_end, note):
        """Ask the current company's shift managers for a change of the employee's shifts; the caller is the requester."""
        request = self.create({
            'company_id': self.env.company.id,
            'employee_id': employee_id,
            'requested_by_id': self.env.uid,
            'date_start': date_start,
            'date_end': date_end or False,
            'note': note,
        })
        request._liwan_notify_managers()
        return request

    def _liwan_notify_managers(self):
        """One bell row per shift manager who may decide: never the requester nor the employee the request is for.

        Each manager reads the request in their own environment: the requester may read no employee.
        """
        self.ensure_one()
        managers = self.env['liwan.access.service']._liwan_users_with_capability(self.company_id, SHIFTS_MANAGE)
        for user in managers - self.requested_by_id:
            request = self.with_user(user).with_context(
                allowed_company_ids=self.company_id.ids, liwan_capability_scope=None,
            )
            if request.employee_id.user_id == user:
                continue
            self.env['liwan.notify.service']._liwan_deliver(
                self._name, self.id, SHIFT_REQUEST_KIND, user.partner_id,
                self.env._('A shift change was requested'),
                key=f'{SHIFT_REQUEST_KIND}:{self.id}:{user.partner_id.id}',
            )

    def _liwan_apply(self, schedule):
        """Plan ``schedule`` for the requested period and close the request."""
        self.env['liwan.access.service']._liwan_require_decider()
        self._liwan_lock_pending()
        employee = self.employee_id
        if not employee.active:
            raise LiwanHrRule(EMPLOYEE_UNAVAILABLE_CODE, 'the employee of the request is archived', field='employee_id')
        assignment = self.env['hr.employee.calendar']._liwan_plan(employee, schedule, self.date_start, self.date_end)
        self._liwan_close({'state': 'applied', 'assignment_id': assignment.id})

    def _liwan_reject(self, reason):
        """Close the request without a change; ``reason`` tells the requester why."""
        self.env['liwan.access.service']._liwan_require_decider()
        self._liwan_lock_pending()
        self._liwan_close({'state': 'rejected', 'rejection_reason': reason})

    def _liwan_lock_pending(self):
        """Lock the request for the caller's decision: it is still pending, and neither theirs nor about them."""
        self.ensure_one()
        try:
            self.lock_for_update()
        except LockError as error:
            # Another decision holds the row: Odoo replays the request, which then finds it decided.
            message = 'concurrent shift request decision; retry transaction'
            raise ConcurrencyError(message) from error
        self.invalidate_recordset()
        if self.state != 'pending':
            raise LiwanHrRule(DECIDED_CODE, 'the shift request is already decided', status=409)
        if self.env.user in (self.requested_by_id, self.employee_id.user_id):
            raise LiwanHrRule(OWN_DECISION_CODE, 'another shift manager decides this request', status=403)

    def _liwan_close(self, vals):
        self.write({**vals, 'decided_by_id': self.env.uid, 'decided_at': fields.Datetime.now()})
