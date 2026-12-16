# Part of Odoo. See LICENSE file for full copyright and licensing details.
from contextvars import ContextVar

from odoo import models

from .posting_gate import PostingRefused

# CE's nested sales and invoice savepoints flush the cursor's precommit data. Tie the
# short-lived provenance to both this call stack and its cursor, not a wire context.
_SETTLEMENT = ContextVar('liwan_finance_settlement', default=None)


def gateway_ids(env):
    settlement = _SETTLEMENT.get()
    return settlement[1] if settlement and settlement[0] is env.cr else ()


def remember_invoices(moves):
    if gateway_ids(moves.env):
        _SETTLEMENT.get()[2].update(moves.ids)


def generated_invoice(move):
    """Only CE's new invoice inside an elevated, completed provider settlement, never an existing draft."""
    ids = gateway_ids(move.env)
    if (not ids or not move.env.su or move._name != 'account.move' or move.id not in _SETTLEMENT.get()[2]
            or move.move_type != 'out_invoice' or len(move.transaction_ids) != 1):
        return False
    tx = move.transaction_ids
    return (tx.id in ids and tx.state == 'done' and tx.company_id == move.company_id
            and move in tx.invoice_ids)


class PaymentTransaction(models.Model):
    _inherit = 'payment.transaction'

    def _liwan_check_collection(self):
        for tx in self:
            invoices = tx.invoice_ids | tx.source_transaction_id.invoice_ids
            if any(invoice.state != 'posted' or invoice.company_id != tx.company_id for invoice in invoices):
                raise PostingRefused(self.env._('Post the invoices before settling the transaction.'), 'not_posted', 'invoice_ids')

    def _get_processing_values(self):
        self._liwan_check_collection()
        return super()._get_processing_values()

    def _charge_with_token(self):
        self._liwan_check_collection()
        return super()._charge_with_token()

    def _post_process(self):
        """The provider confirms a payment, never the invoices it happens to reference.

        CE otherwise validates draft invoices before creating the payment, and again while
        reconciling a partial capture. Refuse both paths before any provider-side effect.
        """
        done = self.filtered(lambda tx: tx.state == 'done')
        if done:
            # CE invokes action_post on the entire batch's invoice_ids, not just those of tx.
            self._liwan_check_collection()
        token = _SETTLEMENT.set((self.env.cr, frozenset(done.ids), set()))
        try:
            return super()._post_process()
        finally:
            _SETTLEMENT.reset(token)
