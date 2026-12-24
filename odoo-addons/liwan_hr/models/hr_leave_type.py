# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

# Stock lets the employee's time-off approver refuse a pending leave (stage one of the workflow)
# only when the leave type validates in two steps, so every validating type is kept on 'both'.
SINGLE_STEP_VALIDATIONS = ('hr', 'manager')
# The values that free a leave from its balance or from somebody's approval.
EXEMPTIONS = {
    'requires_allocation': False, 'allows_negative': True,
    'leave_validation_type': 'no_validation', 'allocation_validation_type': 'no_validation',
}


class HrLeaveType(models.Model):
    _inherit = 'hr.leave.type'
    # Who agrees to a leave, whether it needs a balance, and how far below that balance an employee may go.
    _liwan_approval_fields = frozenset({
        'responsible_ids', 'leave_validation_type', 'allocation_validation_type',
        'requires_allocation', 'allows_negative', 'max_allowed_negative', 'active',
    })

    def _liwan_approval_baseline(self, name):
        # The create below turns stock's default into this.
        return 'both' if name == 'leave_validation_type' else super()._liwan_approval_baseline(name)

    def _liwan_approval_matters(self, changes):
        """Restoring a type that carries an exemption brings it back; any other archive or restore is open."""
        return changes.keys() != {'active'} or bool(changes['active'][1] and self._liwan_carries_exemption())

    def _liwan_carries_exemption(self):
        return any(self[name] == value for name, value in EXEMPTIONS.items())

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
