# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import models


class AccountBankStatementLine(models.Model):
    """The reconciliation of a statement line goes through the routes of Finance only.

    OCA reconciles a line by itself when it is created outside a test (its rules and a loose reference match), without a
    person ever seeing it; every LiwanOS reconciliation is asked for through ``auto-reconcile``, ``reconcile`` or the
    confirmation of a proposal.
    """
    _inherit = 'account.bank.statement.line'

    def _auto_reconcile(self):
        """No silent reconciliation when a line is created."""
        return
