# Part of Odoo. See LICENSE file for full copyright and licensing details.
from contextvars import ContextVar
from typing import NamedTuple

from odoo import api, fields, models
from odoo.exceptions import UserError

from .posting_gate import PostingRefused, zatca_blocks_posting

NOT_LINKED = 'not_linked'
ZATCA_NOT_ONBOARDED = 'zatca_not_onboarded'


class _Settlement(NamedTuple):
    cursor: object
    transaction_ids: frozenset
    invoices: set
    credits: frozenset
    customers: dict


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
    """Only CE's new invoice inside an elevated, completed provider settlement, never an existing draft. A final invoice may
    also name the earlier receipts of the same order."""
    ids = gateway_ids(move.env)
    if (not ids or not move.env.su or move._name != 'account.move' or move.id not in _SETTLEMENT.get().invoices
            or move.move_type != 'out_invoice'):
        return False
    tx = move.transaction_ids.filtered(lambda receipt: receipt.id in ids)
    return (len(tx) == 1 and move in tx.invoice_ids and all(
        receipt.state == 'done' and receipt.company_id == move.company_id and receipt.sale_order_ids == tx.sale_order_ids
        for receipt in move.transaction_ids
    ))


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

    liwan_invoice_cause = fields.Selection(
        selection_add=[(NOT_LINKED, "The sales journal is not linked to ZATCA")], ondelete={NOT_LINKED: 'set pending'},
    )

    def _liwan_check_collection(self, *, refund_links=()):
        """Refuse to settle on a document that is not posted, except the new credit notes a refund was given (``refund_links``),
        which are returned. A refund gives money back whatever became of the invoices of its payment: a cancelled one is
        no obstacle, a draft of them still is."""
        credits = set()
        for tx in self:
            paid = tx.source_transaction_id.invoice_ids
            cancelled = paid.filtered(lambda move: move.state == 'cancel') if tx.operation == 'refund' else paid.browse()
            for invoice in (tx.invoice_ids | paid) - cancelled:
                if invoice.company_id == tx.company_id:
                    if invoice.state == 'posted':
                        continue
                    if refund_links and _refund_credit(tx, invoice, refund_links):
                        credits.add(invoice.id)
                        continue
                raise PostingRefused(self.env._('Post the invoices before settling the transaction.'), 'not_posted', 'invoice_ids')
        return frozenset(credits)

    def _liwan_withdrawn_invoices(self):
        """``{transaction: invoices}`` of these payments, and of the ones they are parts of, that are not posted any more."""
        found = {tx: tx.invoice_ids.filtered(lambda move: move.state != 'posted') for tx in self | self.source_transaction_id}
        return {tx: withdrawn for tx, withdrawn in found.items() if withdrawn}

    def _get_processing_values(self):
        self._liwan_check_collection()
        return super()._get_processing_values()

    def _charge_with_token(self):
        self._liwan_check_collection()
        return super()._charge_with_token()

    def _post_process(self):
        """The provider confirms a payment, never the invoices it happens to reference.

        CE otherwise validates draft invoices before creating the payment, and again while
        reconciling a partial capture. A captured payment is recorded without the invoices that are
        not posted any more, on the customer they were for, and is linked to them again afterwards:
        what the money was paid for stays known, and staff who post such a draft find it paid. A
        refund is refused with one.
        """
        done = self.filtered(lambda tx: tx.state == 'done')
        refunds = done.filtered(lambda tx: tx.operation == 'refund')
        withdrawn = (done - refunds)._liwan_withdrawn_invoices()
        customers = {
            tx.id: tx._liwan_payment_customer().id for tx in done - refunds if tx in withdrawn or tx.source_transaction_id in withdrawn
        }
        for tx, invoices in withdrawn.items():
            tx.invoice_ids -= invoices
        links = self.env.cr.precommit.data.get('liwan.payments.refund_credits', ())
        credits = refunds._liwan_check_collection(refund_links=links)
        token = _SETTLEMENT.set(_Settlement(self.env.cr, frozenset(done.ids), set(), credits, customers))
        try:
            super()._post_process()
        finally:
            _SETTLEMENT.reset(token)
        for tx, invoices in withdrawn.items():
            tx.invoice_ids |= invoices

    def _create_payment(self, **extra_create_values):
        """Book the payment of a withdrawn invoice on the customer that invoice had."""
        settlement = _SETTLEMENT.get()
        customer = settlement and settlement.cursor is self.env.cr and settlement.customers.get(self.id)
        if customer:
            extra_create_values = {'partner_id': customer, **extra_create_values}
        return super()._create_payment(**extra_create_values)


class LiwanPaymentsService(models.AbstractModel):
    _inherit = 'liwan.payments.service'

    @api.model
    def _liwan_post_order_documents(self, order, moves):
        """Name the refusal of a journal that is not linked to ZATCA: stock only lists it in a text, and the draft that tells
        it apart is gone once the step is undone."""
        try:
            return super()._liwan_post_order_documents(order, moves)
        except UserError as error:
            if type(error) is UserError and any(zatca_blocks_posting(move) for move in moves):
                raise PostingRefused(str(error), ZATCA_NOT_ONBOARDED) from error
            raise

    @api.model
    def _liwan_invoice_cause_of(self, error, default='other'):
        if isinstance(error, PostingRefused) and error.code == ZATCA_NOT_ONBOARDED:
            return NOT_LINKED
        return super()._liwan_invoice_cause_of(error, default)
