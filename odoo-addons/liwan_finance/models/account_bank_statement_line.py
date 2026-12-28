# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models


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

    @api.model
    def _liwan_unreconciled_count(self, company, day):
        """The statement lines of ``company`` and its branches up to ``day`` that are not reconciled.

        A fiscal or hard lock up to ``day`` needs none, so the lock routes and the year close both ask here. The count
        spans every branch, whatever the caller can read: a lock date binds them all, and only the number leaves this
        method.
        """
        return self.sudo().search_count([
            ('company_id', 'child_of', company.ids), ('is_reconciled', '=', False), ('date', '<=', day),
            ('move_id.state', 'in', ('draft', 'posted')),
        ])
