# Part of Odoo. See LICENSE file for full copyright and licensing details.
from contextvars import ContextVar
from typing import NamedTuple

from odoo import models

from .posting_gate import PostingRefused


class _Settlement(NamedTuple):
    cursor: object
    transaction_ids: frozenset
    invoices: set
    credits: frozenset


# CE's nested sales and invoice savepoints flush the cursor's precommit data. Tie the
# short-lived provenance to both this call stack and its cursor, not a wire context.
_SETTLEMENT = ContextVar('liwan_finance_settlement', default=None)


def gateway_ids(env):
    settlement = _SETTLEMENT.get()
    return settlement.transaction_ids if settlement and settlement.cursor is env.cr else ()


def remember_invoices(moves):
    if gateway_ids(moves.env):
        _SETTLEMENT.get().invoices.update(moves.ids)


def generated_invoice(move):
    """Only CE's new invoice inside an elevated, completed provider settlement, never an existing draft."""
    ids = gateway_ids(move.env)
    if (not ids or not move.env.su or move._name != 'account.move' or move.id not in _SETTLEMENT.get().invoices
            or move.move_type != 'out_invoice' or len(move.transaction_ids) != 1):
        return False
    tx = move.transaction_ids
    return (tx.id in ids and tx.state == 'done' and tx.company_id == move.company_id
            and move in tx.invoice_ids)


def generated_credit(move):
    """The refund service alone may nominate a new credit, never an arbitrary provider callback."""
    return (move._name == 'account.move' and move.env.su and bool(gateway_ids(move.env))
            and move.id in _SETTLEMENT.get().credits and move.move_type == 'out_refund' and move.state == 'draft'
            and not move.liwan_approval_request_id)


def _refund_credit(tx, note, links):
    source = tx.source_transaction_id
    invoice = note._liwan_credited_invoice()
    return ((tx.id, note.id) in links and tx.env.su and tx.operation == 'refund' and tx.state == 'done'
            and tx.amount < 0 and source.state == 'done' and source.is_post_processed and source.provider_id == tx.provider_id
            and note.state == 'draft' and not note.liwan_approval_request_id and tx in note.transaction_ids and note in tx.invoice_ids
            and invoice and invoice.state == 'posted' and invoice.company_id == note.company_id
            and invoice.currency_id == note.currency_id == tx.currency_id)


class PaymentTransaction(models.Model):
    _inherit = 'payment.transaction'

    def _liwan_check_collection(self, *, refund_links=()):
        credits = set()
        for tx in self:
            for invoice in tx.invoice_ids | tx.source_transaction_id.invoice_ids:
                if invoice.company_id == tx.company_id:
                    if invoice.state == 'posted':
                        continue
                    if refund_links and _refund_credit(tx, invoice, refund_links):
                        credits.add(invoice.id)
                        continue
                raise PostingRefused(self.env._('Post the invoices before settling the transaction.'), 'not_posted', 'invoice_ids')
        return frozenset(credits)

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
        credits = frozenset()
        if done:
            # CE invokes action_post on the entire batch's invoice_ids, not just those of tx.
            links = self.env.cr.precommit.data.get('liwan.payments.refund_credits', ())
            credits = self._liwan_check_collection(refund_links=links)
        token = _SETTLEMENT.set(_Settlement(self.env.cr, frozenset(done.ids), set(), credits))
        try:
            return super()._post_process()
        finally:
            _SETTLEMENT.reset(token)
