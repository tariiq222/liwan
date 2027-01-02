# Part of Odoo. See LICENSE file for full copyright and licensing details.
import logging

from odoo import Command, api, fields, models
from odoo.exceptions import LockError

from .order_service import OPEN_STATES, OtherCurrency
from .payer_service import (
    OPEN_CHECKOUT,
    awaiting_gateway,
    checkout_open,
    payment_on_its_way,
)

_logger = logging.getLogger(__name__)

PAY_PATH = '/pay/order/%s'
# Context key of a confirmation by payment: its e-mail is sent by ``_liwan_mail_confirmation`` once it can not be undone.
MAIL_AFTER_CONFIRMATION = 'liwan_payments_mail_after_confirmation'
# The cause of a receipt whose listeners refused it (``payment.transaction._liwan_after_receipt``).
FOLLOW_UP = 'follow_up'


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    def _liwan_quantity_lines(self):
        """Business lines with a nonzero quantity: no display lines or down-payment bookkeeping."""
        self.ensure_one()
        return self.order_line.filtered(lambda line: not line.is_downpayment and not line.display_type and line.product_uom_qty)

    def _liwan_refund_open_amount(self, payments):
        """Cap a recorded return at this order's net receipts and the supplied payments' open credit."""
        left = -sum(payments._liwan_open_receivables().mapped('amount_residual'))
        return max(0.0, min(self._liwan_net_received(), left))

    def _liwan_refund_recordable_amount(self):
        """An external return staff may record; this is not permission to initiate a payout."""
        return self.liwan_refund_due_amount

    def _liwan_total_at_prices(self, prices):
        """The tax-inclusive line total at explicit tax-exclusive unit prices, with no additional discount."""
        AccountTax = self.env['account.tax']
        base_lines = [
            line._prepare_base_line_for_taxes_computation(price_unit=price, discount=0.0, special_mode='total_excluded')
            for line, price in prices.items()
        ]
        AccountTax._add_tax_details_in_base_lines(base_lines, self.company_id)
        AccountTax._round_base_lines_tax_details(base_lines, self.company_id)
        return AccountTax._get_tax_totals_summary(base_lines, self.currency_id, self.company_id)['total_amount_currency']

    # Set by liwan.payments.service on the online orders it creates. An order still unpaid after it is
    # cancelled by the expiry cron, which releases what the order holds.
    liwan_payment_deadline = fields.Datetime(copy=False, readonly=True, index='btree_not_null')
    # What the merchant keeps of a cancelled order under the refund rules of its products, set once when the
    # customer asks for the cancellation; zero for every other cancellation (spec 6.4, ticket 07).
    liwan_retained_amount = fields.Monetary(copy=False, readonly=True)
    # The money this order holds that it must give back: what it received less its refunds, beyond what it
    # keeps (its total while it stands, the retained amount once cancelled). Stored so staff filter on it.
    liwan_refund_due_amount = fields.Monetary(compute='_compute_liwan_refund_due_amount', store=True)
    # Changed by every recording and every finish of this order (``_liwan_take``).
    liwan_finish_revision = fields.Integer(copy=False, readonly=True)

    def _compute_access_url(self):
        # The customer pays an online order on the LiwanOS pay page; the stock /my/orders page is closed by the guard.
        super()._compute_access_url()
        for order in self.filtered('require_payment'):
            order.access_url = PAY_PATH % order.id

    # A payable document of liwan.payments.payer, like a customer account.move.

    def _liwan_is_pay_document(self):
        """Whether a pay link may name this order: one that asks to be paid online."""
        self.ensure_one()
        return self.require_payment

    def _liwan_pay_state(self):
        """``paid`` once the payment the order asked for confirmed it, ``under_review`` once it is received and the order is
        still open, ``payable`` while it may still be paid and would be confirmed by it."""
        self.ensure_one()
        if self.state == 'sale' and self._is_confirmation_amount_reached():
            return 'paid'
        if self._liwan_under_review():
            return 'under_review'
        return 'payable' if self._liwan_may_be_paid() and not self._liwan_confirmation_held() else 'not_payable'

    def _liwan_may_be_paid(self):
        """Whether this order asks for a payment now that could be recorded."""
        return self._has_to_be_paid() and not self._liwan_past_deadline() and self._liwan_payment_recordable()

    def _liwan_under_review(self):
        """Whether this open online order received what it asks: its confirmation was refused and is retried until its deadline."""
        self.ensure_one()
        return bool(
            self.liwan_payment_deadline and self._liwan_payment_may_confirm()
            and self.currency_id.compare_amounts(self._liwan_net_received(), 0.0) > 0,
        )

    def _liwan_confirmation_held(self):
        """Extension point: whether this open order could not be confirmed once it is paid what it asks. No lock is taken."""
        self.ensure_one()
        return False

    def _liwan_payment_may_confirm(self):
        """Extension point: whether the money this open order holds confirms it, now or once it is held no more: it is what the
        order asks, and nobody has to sign first."""
        self.ensure_one()
        return bool(
            self.state in OPEN_STATES and not self._has_to_be_signed()
            and self.currency_id.compare_amounts(self._liwan_net_received(), self._get_prepayment_required_amount()) >= 0,
        )

    def _liwan_pay_amount(self):
        """What the payer pays now: the part the order asks for (all of it, or the deposit) not received yet."""
        self.ensure_one()
        return max(self.currency_id.round(self._get_prepayment_required_amount() - self.amount_paid), 0.0)

    def _liwan_amount_paid(self):
        """What has been settled on this order across all payments so far: authorized and done payments, less done refunds."""
        self.ensure_one()
        payments = self.transaction_ids.filtered(lambda tx: tx.state in ('authorized', 'done') and tx.operation != 'refund')
        refunds = payments.child_transaction_ids.filtered(lambda tx: tx.state == 'done' and tx.operation == 'refund')
        return max(self.currency_id.round(sum(payments.mapped('amount')) + sum(refunds.mapped('amount'))), 0.0)

    def _liwan_pay_link(self):
        """The ``payment.transaction`` values that link a payment to this order."""
        return {'sale_order_ids': [Command.set(self.ids)]}

    def _liwan_past_deadline(self):
        self.ensure_one()
        return bool(self.liwan_payment_deadline) and self.liwan_payment_deadline <= fields.Datetime.now()

    def _liwan_net_received(self):
        """The money this order kept: its received payments less their done refunds (negative child transactions)."""
        self.ensure_one()
        payments = self.transaction_ids.filtered(lambda tx: tx.state == 'done' and tx.operation != 'refund')
        refunds = payments.child_transaction_ids.filtered(lambda tx: tx.state == 'done' and tx.operation == 'refund')
        return sum(payments.mapped('amount')) + sum(refunds.mapped('amount'))

    @api.depends(
        'state', 'amount_total', 'liwan_retained_amount', 'transaction_ids.state', 'transaction_ids.amount',
        'transaction_ids.child_transaction_ids.state', 'transaction_ids.child_transaction_ids.amount',
    )
    def _compute_liwan_refund_due_amount(self):
        """A late payment is never refused or refunded automatically (spec 5.4 rule 3): staff refund it."""
        for order in self:
            kept = order.liwan_retained_amount if order.state == 'cancel' else order.amount_total
            order.liwan_refund_due_amount = max(order.currency_id.round(order._liwan_net_received() - kept), 0.0)

    def _liwan_retain_for_customer_cancellation(self, service_start, now):
        """Set what the merchant keeps when the customer cancels this order ``service_start`` from ``now``.

        Each line keeps its product's share of what was received (refund_policy.py), weighted by the
        line total; nothing beyond the order total is ever kept.
        """
        self.ensure_one()
        notice = self.env['product.template']._liwan_notice_hours(service_start, now)
        received = min(self._liwan_net_received(), self.amount_total)
        if not self.amount_total or self.currency_id.compare_amounts(received, 0.0) <= 0:
            return
        kept_total = sum(
            line.price_total * (1 - line.product_id.product_tmpl_id._liwan_refund_share(self.company_id, notice))
            for line in self._liwan_sold_lines()
        )
        self.liwan_retained_amount = self.currency_id.round(received * kept_total / self.amount_total)

    def _liwan_allows_partial_refunds(self):
        """Whether one refund may be less than the amount due: only when every line's product allows it."""
        self.ensure_one()
        return all(
            line.product_id.product_tmpl_id._liwan_allows_partial_refunds(self.company_id) for line in self._liwan_sold_lines()
        )

    def _liwan_sold_lines(self):
        """The lines that sell a product: no section or note, and no down-payment line stock adds when it invoices a deposit."""
        return self.order_line.filtered(lambda line: not line.display_type and not line.is_downpayment and line.product_id)

    def _liwan_invoices_and_credit_notes(self):
        """The posted customer invoices of this order and the posted credit notes reversing them, found by the invoice they reverse."""
        self.ensure_one()
        invoices = self.invoice_ids.filtered(lambda move: move.state == 'posted' and move.move_type == 'out_invoice')
        credit_notes = self.env['account.move'].search([('reversed_entry_id', 'in', invoices.ids), ('state', '=', 'posted')])
        return invoices, credit_notes

    def _liwan_uncredited(self):
        """``[(invoice, its credit notes, what they left of it in its own currency)]`` of the posted invoices of this order, the
        newest first."""
        invoices, credit_notes = self._liwan_invoices_and_credit_notes()
        found = []
        for invoice in invoices.sorted('id', reverse=True):
            credited = credit_notes.filtered(lambda move, invoice=invoice: move.reversed_entry_id == invoice)
            given_back = sum(self._liwan_converted(note, note.amount_total, invoice.currency_id) for note in credited)
            found.append((invoice, credited, invoice.amount_total - given_back))
        return found

    def _liwan_converted(self, move, amount, currency):
        """``amount`` of ``move`` in ``currency``, at the rate of its date: staff may post a document of this order in another one."""
        date = move.invoice_date or fields.Date.context_today(self)
        return move.currency_id._convert(amount, currency, move.company_id, date, round=False)

    def _liwan_open_invoiced(self):
        """What this order invoiced and has not credited yet, in its currency."""
        return sum(self._liwan_converted(invoice, left, self.currency_id) for invoice, _credited, left in self._liwan_uncredited())

    def _liwan_creditable(self):
        """What a refund of this order may still credit: what it invoiced above what it keeps, once it is cancelled."""
        self.ensure_one()
        return max(self._liwan_open_invoiced() - self.liwan_retained_amount, 0.0) if self.state == 'cancel' else 0.0

    def _liwan_open_credit_notes(self, refund):
        """The posted credit notes of these orders the customer was not paid yet, the oldest first, but none in another currency
        than ``refund`` and none linked to another refund that needs it: one that is still open, or that the ledger cannot match."""
        notes = self.env['account.move'].union(*(order._liwan_invoices_and_credit_notes()[1] for order in self))
        return notes.filtered(
            lambda note: note.currency_id == refund.currency_id and note.currency_id.compare_amounts(note.amount_residual, 0.0) > 0
            and not (note.transaction_ids - refund).filtered(
                lambda other: other._liwan_lacks_entry() or other.payment_id._liwan_open_receivables(),
            ),
        ).sorted('id')

    def _liwan_draft_credit_notes(self):
        """The draft credit notes of the posted invoices of these orders that are not credited whole yet."""
        invoices = self.env['account.move'].union(*(
            invoice for order in self for invoice, _credited, left in order._liwan_uncredited()
            if invoice.currency_id.compare_amounts(left, 0.0) > 0
        ))
        return self.env['account.move'].search([
            ('reversed_entry_id', 'in', invoices.ids), ('move_type', '=', 'out_refund'), ('state', '=', 'draft'),
        ])

    def _liwan_unpaid_invoices(self):
        """The posted customer invoices of this order that still owe something, the oldest first."""
        return self._liwan_invoices_and_credit_notes()[0].filtered(
            lambda move: move.currency_id == self.currency_id and move.currency_id.compare_amounts(move.amount_residual, 0.0) > 0,
        ).sorted('id')

    def _liwan_draft_invoices(self):
        """The draft invoices of these orders: someone's work in progress."""
        return self.invoice_ids.filtered(lambda move: move.state == 'draft')

    def _liwan_invoice_owed(self):
        """What this order received and must invoice, less what it invoiced and has not credited.

        Extension point: every step of this service that makes an invoice of an order asks it first, at the payment and in the
        cron. An addon that invoices its orders itself answers zero for them: the money is recorded and stays open.
        """
        self.ensure_one()
        kept = self.liwan_retained_amount if self.state == 'cancel' else self.amount_total
        return self.currency_id.round(min(self._liwan_net_received(), kept) - self._liwan_open_invoiced())

    def _liwan_invoice_state(self):
        """What the payer is told of the invoice of this order: ``issued``, ``preparing`` (paid, and it waits) or None."""
        self.ensure_one()
        if self.state != 'sale':
            return None
        waiting = self.transaction_ids.filtered(lambda tx: tx.liwan_invoice_cause not in (False, FOLLOW_UP))
        if waiting and self.currency_id.compare_amounts(self._liwan_invoice_owed(), 0.0) > 0:
            return 'preparing'
        return 'issued' if self.invoice_ids.filtered(lambda move: move.state == 'posted' and move.move_type == 'out_invoice') else None

    # ---- the receipts of this order ----

    def _liwan_take(self):
        """Take these order rows for one recording or finish: a real change of each, so of two at once the second waits for
        the first to commit and then fails serialization instead of deciding on what it read before."""
        for order in self.sorted('id'):
            order.liwan_finish_revision += 1
        self.flush_recordset(['liwan_finish_revision'])

    def _liwan_receipts(self):
        """The recorded payments of this order alone (of exactly these orders, for a payment of several), the oldest first."""
        return self.transaction_ids.filtered(
            lambda tx: tx._liwan_is_receipt() and tx.payment_id and tx.sale_order_ids == self,
        ).sorted('id')

    def _liwan_recorded_refunds(self):
        """The recorded refunds of the payments of these orders, the oldest first: a list, since the parts one gateway refund took
        from several payments are one refund. They share its reference and its whole amount, which staff record once."""
        parts = self.transaction_ids._liwan_done_refunds().filtered('payment_id').sorted('id')
        return list(parts.grouped(
            lambda tx: (tx.provider_reference, tx.liwan_refund_amount) if tx.liwan_refund_amount else tx.id,
        ).values())

    def _liwan_invoices_receipts(self):
        """Extension point: whether each receipt of this order gets its invoice here, as those of an online order do."""
        self.ensure_one()
        return bool(self.liwan_payment_deadline)

    def _liwan_due_receipts(self):
        """The receipts of this order that wait: the one rule, the table of the README. Their money is open, and the order owes
        them something: an open order its confirmation, a confirmed one an invoice, the match with a posted one or a draft, and a
        cancelled one the invoice of what it keeps."""
        self.ensure_one()
        confirmed = self.state == 'sale'
        invoices = self._liwan_invoices_receipts() and self.env['liwan.payments.settings']._liwan_invoices_when_paid()
        if self.state in OPEN_STATES:
            owes = self._liwan_payment_may_confirm()
        else:
            owes = invoices and (
                self.currency_id.compare_amounts(self._liwan_invoice_owed(), 0.0) > 0 or (confirmed and self._liwan_draft_invoices())
            )
        return self._liwan_receipts().filtered(
            lambda tx: tx.currency_id.compare_amounts(tx._liwan_open_amount(), 0.0) > 0
            and (owes or (confirmed and invoices and tx._liwan_payable_invoices())),
        )

    def _liwan_wait_untried(self):
        """Leave ``pending`` on the receipts of this order that wait and have no cause yet."""
        self.ensure_one()
        self._liwan_due_receipts().filtered(lambda tx: not tx.liwan_invoice_cause)._liwan_wait('pending')

    def _liwan_wait_for(self, cause):
        """Leave ``cause`` on the receipts of this order that wait, and none on the others. One that also waits for what listens
        to it keeps that cause, which outlives a cancellation."""
        self.ensure_one()
        self._liwan_due_receipts().filtered(lambda tx: tx.liwan_invoice_cause != FOLLOW_UP)._liwan_wait(cause)
        self._liwan_drop_causes()

    def _send_order_confirmation_mail(self):
        if self.env.context.get(MAIL_AFTER_CONFIRMATION):
            return None
        return super()._send_order_confirmation_mail()

    def _create_upsell_activity(self):
        """Only the salesperson of an order is told that more was delivered than ordered. For an order without one, stock
        gives the activity to the employee responsible for the customer, which also makes them a follower of the order."""
        return super(SaleOrder, self.filtered('user_id'))._create_upsell_activity()

    def _action_cancel(self):
        """A cancelled order owes no invoice, and its receipts stop waiting for one, unless it keeps money that has none."""
        result = super()._action_cancel()
        self._liwan_drop_causes()
        for order in self.env['liwan.payments.service']._liwan_elevated(self).filtered(lambda order: order.state == 'cancel'):
            order._liwan_wait_untried()
        return result

    def _liwan_drop_causes(self):
        """Clear the causes on the receipts of these orders that wait no more. What listens to a payment is still told by the
        cron. On a cancelled order, a cause that outlives the cancel stays while some of the money is due back. A refund is no
        receipt: its cause is left alone."""
        service = self.env['liwan.payments.service']
        for order in service._liwan_elevated(self):
            if order.state != 'cancel':
                kept = (FOLLOW_UP,)
            elif order.currency_id.compare_amounts(order.liwan_refund_due_amount, 0.0) > 0:
                kept = service._liwan_causes_outliving_cancel()
            else:
                kept = ()
            waiting = order._liwan_receipts().filtered(lambda tx, kept=kept: tx.liwan_invoice_cause and tx.liwan_invoice_cause not in kept)
            (waiting - order._liwan_due_receipts()).liwan_invoice_cause = False

    def _liwan_asked(self, invoice, left):
        """What ``invoice``, of which ``left`` is not credited, still asks of the customer: nothing if it also bills an order that is none of
        these, or is in another currency than theirs, which a person credits. A payment of the invoice's own pay link names no order, and the ledger does not show one that is not
        recorded yet or has no journal entry: it is taken off here."""
        if invoice.invoice_line_ids.sale_line_ids.order_id - self or invoice.currency_id != self.currency_id:
            return 0.0
        unseen = invoice.transaction_ids.filtered(
            lambda tx: not tx.sale_order_ids and tx._liwan_is_receipt() and (not tx.payment_id or tx._liwan_lacks_entry()),
        )
        return max(min(invoice.amount_residual, left) - sum(tx._liwan_net_amount() for tx in unseen), 0.0)

    def _liwan_credit_notes(self, amount, unpaid=None, refund=None):
        """Draft credit notes of what this cancelled order invoiced, in the order they may be posted: the newest invoice first.

        ``unpaid`` is what nobody paid, ``{invoice: amount}``. ``amount`` is what is given back: it is credited of what that leaves, by notes
        of its own, which are linked to ``refund``. The others give no money back and are linked to none.

        :raise OtherCurrency: when either reaches an invoice in another currency than the order: a person credits that one.
        """
        self.ensure_one()
        drafts = self.env['account.move']
        for invoice, credited, uncredited in self._liwan_uncredited():
            if invoice.currency_id.compare_amounts(uncredited, 0.0) <= 0:
                continue
            asked = (unpaid or {}).get(invoice, 0.0)
            given_back = min(amount, self._liwan_converted(invoice, uncredited, self.currency_id) - asked)
            if self.currency_id.compare_amounts(asked + given_back, 0.0) <= 0:
                continue
            if invoice.currency_id != self.currency_id:
                message = 'an invoice to credit is in another currency than its order'
                raise OtherCurrency(message)
            if self.currency_id.compare_amounts(asked, 0.0) > 0:
                note = invoice._liwan_reversal(asked, credited)
                note.write({'ref': self.env._("Unpaid part of %s", invoice.name), 'liwan_credits_unpaid': True})
                credited |= note
                drafts |= note
            if self.currency_id.compare_amounts(given_back, 0.0) > 0:
                note = invoice._liwan_reversal(given_back, credited)
                if refund:
                    note.transaction_ids = refund
                drafts |= note
                amount -= given_back
        return drafts

    def _liwan_payment_recordable(self):
        """Whether stock can record a payment of this order: it cannot invoice it when invoicing on payment is on
        and the company has no sales journal of its own (finance not set up; a parent's journal never serves a branch). No pay
        link is offered then, so the customer's money never lands on an order whose payment fails to be recorded.
        """
        self.ensure_one()
        if not self.env['liwan.payments.settings']._liwan_invoices_when_paid():
            return True
        return bool(self.env['account.journal'].search_count([('company_id', '=', self.company_id.id), ('type', '=', 'sale')], limit=1))

    @api.model
    def _liwan_cron_expire_unpaid(self):
        """Cancel the online orders still unpaid past their deadline, one order per transaction.

        Each order is decided in a fresh transaction whose first statement locks it, so a checkout or
        a payment committed meanwhile is seen. A failure on one order is logged and left to the next
        run; it never holds the others back.
        """
        orders = self.search([('liwan_payment_deadline', '<=', fields.Datetime.now()), ('state', 'in', OPEN_STATES)])
        Cron = self.env['ir.cron']
        Cron._commit_progress(remaining=len(orders))
        for order in orders:
            try:
                with self.env.cr.savepoint():
                    order._liwan_expire_if_unpaid()
            except Exception:
                _logger.exception("Expiry of online order %s failed; the next run retries it", order.id)
            Cron._commit_progress(1)

    def _liwan_expire_if_unpaid(self):
        """Cancel this order through stock ``_action_cancel`` if it is still open past its deadline.

        An order that holds a recorded payment is finished once first: what refused its confirmation may be over. If it is
        still open then, it is cancelled and the money is due back.

        An order with a payment on its way, with a checkout opened less than ``OPEN_CHECKOUT`` ago, or with a
        gateway checkout still unanswered less than ``AWAIT_GATEWAY`` after it was created (the
        reconciliation may yet learn a payment whose notification was lost), is left to a later run, so a
        payer already on the gateway page is not cancelled under them; an order whose checkout is being
        started right now (row locked) too.
        """
        self.ensure_one()
        try:
            self.lock_for_update(allow_referencing=True)
        except LockError:
            return
        self.invalidate_recordset()
        now = fields.Datetime.now()
        if (
            self.state not in OPEN_STATES or not self._liwan_past_deadline()
            or payment_on_its_way(self.transaction_ids, now) or checkout_open(self.transaction_ids, now - OPEN_CHECKOUT)
            or awaiting_gateway(self.transaction_ids, now)
        ):
            return
        if self._liwan_receipts():
            self.env['liwan.payments.service']._liwan_finish_order(self)
        if self.state in OPEN_STATES:
            self._action_cancel()
