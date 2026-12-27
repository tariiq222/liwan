# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models


class HrLeaveAllocation(models.Model):
    """The three decisions of a leave manager on a balance.

    They have their own methods because stock itself writes and refuses allocations as a consequence of other records (a
    departure shortens them, a contract change recomputes their hours), which decides no balance.
    """

    _inherit = 'hr.leave.allocation'

    @api.model
    def _liwan_grant(self, vals):
        """Grant days: the manager's decision is the approval, whatever validation the leave type asks for."""
        self.env['liwan.access.service']._liwan_require_decider()
        allocation = self.create(vals)
        if allocation.state != 'validate':
            allocation.action_approve()
        return allocation

    def _liwan_change(self, vals):
        """Correct the days or the validity of a grant."""
        self.env['liwan.access.service']._liwan_require_decider()
        return self.write(vals)

    def _liwan_revoke(self):
        """Withdraw a grant through stock's refusal."""
        self.env['liwan.access.service']._liwan_require_decider()
        return self.action_refuse()
