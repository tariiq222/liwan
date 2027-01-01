# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class LiwanHrMailMessage(models.Model):
    _inherit = 'mail.message'

    # The HR kinds (registered in models/notification_types.py). A bell row points at its
    # leave request through ``res_id`` and keeps the leave dates in ``subject``; an onboarding step row points
    # at its plan run and keeps the step summary in ``subject``; a warning row points at its warning and keeps
    # the warning type's name in ``subject`` (never the reason); a shift request row points at its request and keeps
    # nothing else: the employee's name is read from the request when the row is shown. The row of its outcome keeps that
    # name in ``subject``, for a requester who reads no employee; the outcome and its reason are read from the request.
    liwan_notification_kind = fields.Selection(selection_add=[
        ('hr.leave_approved', 'Leave request approved'),
        ('hr.leave_refused', 'Leave request refused'),
        ('hr.leave_awaits_first_approval', 'Leave request awaiting first approval'),
        ('hr.leave_awaits_final_approval', 'Leave request awaiting final approval'),
        ('hr.onboarding_step', 'Onboarding step assigned'),
        ('hr.warning_issued', 'Warning issued'),
        ('hr.insurance_plan_expiring', 'Insurance plan about to expire'),
        ('hr.shift_change_requested', 'Shift change requested'),
        ('hr.shift_request_decided', 'Shift change request decided'),
    ])
