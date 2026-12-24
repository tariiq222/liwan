# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

# Stock lets the employee's time-off approver refuse a pending leave (stage one of the workflow)
# only when the leave type validates in two steps, so every validating type is kept on 'both'.
SINGLE_STEP_VALIDATIONS = ('hr', 'manager')


class HrLeaveType(models.Model):
    _inherit = 'hr.leave.type'
    # Who agrees to a leave, whether it needs a balance, and how far below that balance an employee may go.
    _liwan_approval_fields = frozenset({
        'responsible_ids', 'leave_validation_type', 'allocation_validation_type',
        'requires_allocation', 'allows_negative', 'max_allowed_negative',
    })

    def _liwan_approval_baseline(self, name):
        # The create below turns stock's default into this.
        return 'both' if name == 'leave_validation_type' else super()._liwan_approval_baseline(name)

    @api.model_create_multi
    def create(self, vals_list):
        return super().create([
            {**vals, 'leave_validation_type': 'both'} if vals.get('leave_validation_type', 'hr') in SINGLE_STEP_VALIDATIONS else vals
            for vals in vals_list
        ])

    def write(self, vals):
        if vals.get('leave_validation_type') in SINGLE_STEP_VALIDATIONS:
            vals = {**vals, 'leave_validation_type': 'both'}
        return super().write(vals)
