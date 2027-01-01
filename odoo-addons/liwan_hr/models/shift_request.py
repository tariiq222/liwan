# Part of Odoo. See LICENSE file for full copyright and licensing details.
from psycopg2.errors import UniqueViolation

from odoo import api, fields, models
from odoo.exceptions import ConcurrencyError, LockError, ValidationError

from .notification_types import SHIFT_DECISION_KIND, SHIFT_REQUEST_KIND
from odoo.addons.liwan_hr.rules import LiwanHrRule

SHIFT_FEATURES = ('hr.enabled', 'hr.shifts')
SHIFTS_MANAGE = 'hr.shifts.manage'
PENDING_CODE = 'shift_request_pending'
DECIDED_CODE = 'shift_request_decided'
OWN_DECISION_CODE = 'shift_request_own_decision'
NOT_REQUESTER_CODE = 'shift_request_not_requester'
EMPLOYEE_UNAVAILABLE_CODE = 'shift_request_employee_unavailable'


class LiwanHrShiftRequest(models.Model):
    """A change of one employee's shifts that someone asks for and the company's shift managers apply or reject.

    The requester names the period and says why; the shift manager who applies it picks the schedule. Until then the
    requester may withdraw it. An employee has one pending request at a time, and an applied request keeps the schedule it
    was applied with, whatever becomes of its assignment.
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
        [('pending', 'Pending'), ('applied', 'Applied'), ('rejected', 'Rejected'), ('withdrawn', 'Withdrawn')],
        required=True, default='pending', index=True,
    )
    decided_by_id = fields.Many2one('res.users', readonly=True)
    decided_at = fields.Datetime(readonly=True)
    rejection_reason = fields.Text(readonly=True)
    assignment_id = fields.Many2one('hr.employee.calendar', readonly=True, ondelete='set null')
    schedule_id = fields.Many2one('resource.calendar', readonly=True, ondelete='restrict')

    _dates_ordered = models.Constraint(
        'CHECK(date_end IS NULL OR date_end >= date_start)', 'a shift request cannot end before it starts',
    )
    _one_pending_per_employee = models.UniqueIndex(
        "(employee_id) WHERE state = 'pending'", 'an employee has one pending shift request',
    )
    _note_filled = models.Constraint("CHECK(TRIM(note) != '')", 'a shift request needs a note')
    _pending_undecided = models.Constraint(
        "CHECK(state NOT IN ('pending', 'withdrawn') OR decided_at IS NULL)",
        'a pending or withdrawn shift request has no decision time',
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
        """Ask the current company's shift managers for a change of the employee's shifts; the caller is the requester.

        The caller's relation to the employee is the producer's to check. Vendor support may not withdraw a request, so it
        raises none: the employee's one pending request would wait for a decision.
        """
        self.env['liwan.access.service']._liwan_require_decider()
        for feature in SHIFT_FEATURES:
            self.env['liwan.entitlement.service'].require(feature)
        self.env['hr.employee.calendar']._liwan_require_plannable(date_start, date_end)
        try:
            with self.env.cr.savepoint():
                request = self.create({
                    'company_id': self.env.company.id,
                    'employee_id': employee_id,
                    'requested_by_id': self.env.uid,
                    'date_start': date_start,
                    'date_end': date_end or False,
                    'note': note,
                })
        except UniqueViolation as error:
            raise LiwanHrRule(
                PENDING_CODE, 'a shift request of this employee is already pending', status=409,
            ) from error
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

    def _liwan_notify_requester(self):
        """One bell row for the requester once the request is applied or rejected; none for vendor support.

        The decider may not read an account homed in another company, so the account is read through ``with_user``: that
        ``env.user`` record is elevated (superuser mode), and only the vendor support check, the capability checks a bridge
        makes to choose the kind (``_liwan_decision_bell_kind``) and ``partner_id`` use it.
        The row keeps the employee's name, which the requester may not read.
        """
        self.ensure_one()
        requester = self.with_user(self.requested_by_id).env.user
        if self.env['liwan.access.service']._liwan_is_vendor_support(requester):
            return
        kind = self._liwan_decision_bell_kind(requester)
        self.env['liwan.notify.service']._liwan_deliver(
            self._name, self.id, kind, requester.partner_id,
            self.env._('Your shift change request was decided'),
            key=f'{kind}:{self.id}:{requester.partner_id.id}',
            values={'subject': self.employee_id.name},
        )

    def _liwan_decision_bell_kind(self, requester):
        """The notification kind that tells ``requester`` the outcome; a bridge names its own for people who do not open HR."""
        return SHIFT_DECISION_KIND

    def _liwan_can_withdraw(self):
        """Whether the caller may withdraw the request now: it waits, it is theirs, and they are not vendor support."""
        self.ensure_one()
        return (
            self.state == 'pending' and self.requested_by_id == self.env.user
            and self.env['liwan.access.service']._liwan_may_decide()
        )

    def _liwan_withdraw(self):
        """Take the caller's own request back before anyone decides it; it is no decision, so nobody is recorded as its decider.

        The requester may hold read rights only: once they are known to be the requester, the change of state is elevated.
        """
        self.ensure_one()
        self.env['liwan.access.service']._liwan_require_decider()
        if self.requested_by_id != self.env.user:
            raise LiwanHrRule(NOT_REQUESTER_CODE, 'only the requester withdraws this request', status=403)
        request = self.sudo()
        request._liwan_lock_pending()
        request.write({'state': 'withdrawn'})

    def _liwan_apply(self, schedule):
        """Plan ``schedule`` for the requested period and close the request."""
        self.env['liwan.access.service']._liwan_require_decider()
        self._liwan_lock_for_decision()
        employee = self.employee_id
        if not employee.active:
            raise LiwanHrRule(EMPLOYEE_UNAVAILABLE_CODE, 'the employee of the request is archived', field='employee_id')
        assignment = self.env['hr.employee.calendar']._liwan_plan(employee, schedule, self.date_start, self.date_end)
        self._liwan_close({'state': 'applied', 'assignment_id': assignment.id, 'schedule_id': schedule.id})

    def _liwan_reject(self, reason):
        """Close the request without a change; ``reason`` tells the requester why."""
        self.env['liwan.access.service']._liwan_require_decider()
        self._liwan_lock_for_decision()
        self._liwan_close({'state': 'rejected', 'rejection_reason': reason})

    def _liwan_lock_for_decision(self):
        """Lock the request for the caller's decision: it is still pending, and neither theirs nor about them."""
        self._liwan_lock_pending()
        if self.env.user in (self.requested_by_id, self.employee_id.user_id):
            raise LiwanHrRule(OWN_DECISION_CODE, 'another shift manager decides this request', status=403)

    def _liwan_lock_pending(self):
        """Lock the request, which must still be pending."""
        self.ensure_one()
        try:
            self.lock_for_update()
        except LockError as error:
            # A decision or a withdrawal holds the row: Odoo replays the request, which then finds it closed.
            message = 'concurrent shift request change; retry transaction'
            raise ConcurrencyError(message) from error
        self.invalidate_recordset()
        if self.state != 'pending':
            raise LiwanHrRule(DECIDED_CODE, 'the shift request is no longer pending', status=409)

    def _liwan_close(self, vals):
        self.write({**vals, 'decided_by_id': self.env.uid, 'decided_at': fields.Datetime.now()})
        self._liwan_notify_requester()
