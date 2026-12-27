# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import models


class AccountPayment(models.Model):
    _inherit = 'account.payment'

    def _liwan_open_receivables(self):
        """The posted receivable lines of these payments that nothing has settled in full yet."""
        return self.move_id.line_ids.filtered(
            lambda line: line.account_id.account_type == 'asset_receivable' and line.parent_state == 'posted' and not line.reconciled,
        )
