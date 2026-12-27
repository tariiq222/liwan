# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import models


class AccountAnalyticAccount(models.Model):
    _inherit = 'account.analytic.account'
    # Nothing of the account itself: its company places the projects linked to it.
    _liwan_approval_fields = frozenset()

    def _liwan_fence_approvals(self, vals=None, *, deleted=False):
        """Stock moves the projects of an account to its new company without a write: the fence is asked about each of them as if
        it were written. An account that loses its company leaves them where they are."""
        super()._liwan_fence_approvals(vals, deleted=deleted)
        if vals and vals.get('company_id'):
            projects = self.env['project.project']
            projects.browse(
                projects._search([('account_id', 'in', self.ids)], active_test=False, bypass_access=True),
            )._liwan_fence_approvals({'company_id': vals['company_id']})
