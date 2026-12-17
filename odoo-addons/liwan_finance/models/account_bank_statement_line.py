# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import models


class AccountBankStatementLine(models.Model):
    """The reconciliation of a statement line goes through the routes of Finance only.

    OCA reconciles a line by itself when it is created outside a test (its rules and a loose reference match), without a
    person ever seeing it; every LiwanOS reconciliation is asked for through ``auto-reconcile``, ``reconcile`` or the
    confirmation of a proposal. In ``keep`` mode OCA creates the entry that mirrors the matched lines without a date and
    posts it as a plain journal entry, so the lock dates would judge today and the approval of journal entries would block
    the bank reconciliation; both are corrected here.
    """
    _inherit = 'account.bank.statement.line'

    def _auto_reconcile(self):
        """No silent reconciliation when a line is created."""
        return

    def _reconcile_bank_line_keep_move_vals(self):
        return {**super()._reconcile_bank_line_keep_move_vals(), 'date': self.date}

    def _reconcile_bank_line_keep(self, data):
        origin = self.env['account.move']._liwan_as_posting_kind('bank_statement_line')
        return super(AccountBankStatementLine, self.with_env(origin.env))._reconcile_bank_line_keep(data)
