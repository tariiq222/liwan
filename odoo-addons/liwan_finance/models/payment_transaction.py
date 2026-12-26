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
    customers: dict


class _OrderPosting(NamedTuple):
    cursor: object
    order_ids: frozenset
    move_ids: frozenset


# CE's nested sales and invoice savepoints flush the cursor's precommit data. Tie the
# short-lived provenance to both this call stack and its cursor, not a wire context.
_SETTLEMENT = ContextVar('liwan_finance_settlement', default=None)
_ORDER_POSTING = ContextVar('liwan_finance_order_posting', default=None)


def gateway_ids(env):
    settlement = _SETTLEMENT.get()
    return settlement.transaction_ids if settlement and settlement.cursor is env.cr else ()


def generated_document(move):
    """The one rule for what the payment flow may post without a person's posting right and approval.

    It holds only while ``liwan.payments.service._liwan_post_order_documents`` posts ``move``, one of the documents the flow
    just made. The record must agree: a draft without an approval request, of the company of orders whose receipts that
    service invoices. An invoice is made of the lines of those orders alone; a credit note reverses a posted invoice of theirs.
    """
    posting = _ORDER_POSTING.get()
    if (not posting or posting.cursor is not move.env.cr or not move.env.su or move._name != 'account.move'
            or move.id not in posting.move_ids or move.state != 'draft' or move.liwan_approval_request_id):
        return False
    orders = move.env['sale.order'].browse(posting.order_ids)
    if orders.company_id != move.company_id or not all(order._liwan_invoices_receipts() for order in orders):
        return False
    if move.move_type == 'out_refund':
        invoice = move._liwan_credited_invoice()
        return invoice.state == 'posted' and invoice in orders.invoice_ids
    sold = move.invoice_line_ids.filtered(lambda line: line.display_type == 'product')
    return move.move_type == 'out_invoice' and bool(sold) and all(
        line.sale_line_ids and line.sale_line_ids.order_id <= orders for line in sold
    )


class PaymentTransaction(models.Model):
    _inherit = 'payment.transaction'

    liwan_invoice_cause = fields.Selection(
        selection_add=[(NOT_LINKED, "The sales journal is not linked to ZATCA")], ondelete={NOT_LINKED: 'set pending'},
    )

    def _liwan_check_collection(self):
        """Refuse to start a payment of a document that is not posted, or that is of another company."""
        for tx in self:
            linked = tx.invoice_ids | tx.source_transaction_id.invoice_ids
            tx._liwan_refuse_documents(linked.filtered(lambda move, tx=tx: move.state != 'posted' or move.company_id != tx.company_id))

    def _liwan_check_refund(self):
        """Refuse to record a refund that names a document of another company. The gateway has given the money back already, so
        a draft or a cancelled invoice of its payment is no obstacle."""
        for tx in self:
            linked = tx.invoice_ids | tx.source_transaction_id.invoice_ids.filtered(lambda move: move.state != 'cancel')
            tx._liwan_refuse_documents(linked.filtered(lambda move, tx=tx: move.company_id != tx.company_id))

    def _liwan_refuse_documents(self, documents):
        if documents:
            raise PostingRefused(self.env._('Post the invoices before settling the transaction.'), 'not_posted', 'invoice_ids')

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
        reconciling a partial capture. A captured payment, and a refund the gateway made, is recorded
        without the documents that are not posted any more, on the customer they were for, and is
        linked to them again afterwards: what the money was paid for stays known, and staff who post
        such a draft find it paid.
        """
        done = self.filtered(lambda tx: tx.state == 'done')
        done.filtered(lambda tx: tx.operation == 'refund')._liwan_check_refund()
        withdrawn = done._liwan_withdrawn_invoices()
        customers = {
            tx.id: tx._liwan_withdrawn_customer().id for tx in done if tx in withdrawn or tx.source_transaction_id in withdrawn
        }
        for tx, invoices in withdrawn.items():
            tx.invoice_ids -= invoices
        token = _SETTLEMENT.set(_Settlement(self.env.cr, frozenset(done.ids), customers))
        try:
            super()._post_process()
        finally:
            _SETTLEMENT.reset(token)
        for tx, invoices in withdrawn.items():
            tx.invoice_ids |= invoices

    def _liwan_withdrawn_customer(self):
        """The customer to book this payment of a withdrawn document on. A refund goes back to the one its payment is booked on:
        the draft may name another by now."""
        self.ensure_one()
        given_back = self.source_transaction_id.payment_id.partner_id if self.operation == 'refund' else self.env['res.partner']
        return given_back or self._liwan_payment_customer()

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
        """Post with the authority of ``generated_document``, for this call only, a refused one included.

        The refusal of a journal that is not linked to ZATCA is named: stock only lists it in a text, and the draft that tells
        it apart is gone once the step is undone."""
        token = _ORDER_POSTING.set(_OrderPosting(self.env.cr, frozenset(order.ids), frozenset(moves.ids)))
        try:
            return super()._liwan_post_order_documents(order, moves)
        except UserError as error:
            if type(error) is UserError and any(zatca_blocks_posting(move) for move in moves):
                raise PostingRefused(str(error), ZATCA_NOT_ONBOARDED) from error
            raise
        finally:
            _ORDER_POSTING.reset(token)

    @api.model
    def _liwan_invoice_cause_of(self, error, default='other'):
        if isinstance(error, PostingRefused) and error.code == ZATCA_NOT_ONBOARDED:
            return NOT_LINKED
        return super()._liwan_invoice_cause_of(error, default)
