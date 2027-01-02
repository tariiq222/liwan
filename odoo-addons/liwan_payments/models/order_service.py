# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import AccessError, LockError, UserError

from .access_service import ORDERS_READ, REFUND, administers_links
from .payer_service import needs_a_person
from odoo.addons.liwan_api.controllers.common import ApiError

OPEN_STATES = ('draft', 'sent')
# Context key of the recording of a refund by who finishes it in the same call (``_liwan_finish_refund``): it does not wait for the cron.
FINISHED_BY_CALLER = 'liwan_payments_finished_by_caller'
ONLINE_ORDER = ('liwan_payment_deadline', '!=', False)


class NotPayable(UserError):
    """The document does not need a payment now."""


class NoGateway(UserError):
    """No live gateway can take this document's payment."""


class NotInvoiceable(UserError):
    """A payment of the document could not be recorded: it is not invoiceable as the tenant set it up."""


class InvoicingRefused(ApiError):
    """A payment of a new online order could not be invoiced. ``details.reason`` tells staff why; a public route answers its own
    generic refusal instead, since the reason describes the tenant's tax setup."""

    def __init__(self, reason, message):
        super().__init__(422, 'invalid', message, details={'reason': reason})


class OrderHeld(UserError):
    """The order could not be confirmed once it is paid what it asks, so no payment of it is offered."""


class RefundRefused(UserError):
    """The refund does not fit what the order must give back, or its refund rules."""


class RefundConflict(UserError):
    """The refund cannot be recorded now (another refund or a payment of the order is being recorded) or was already."""


class OtherCurrency(UserError):
    """The refund would credit an invoice in another currency than its own. It is named in the log only."""


class LiwanPaymentsService(models.AbstractModel):
    """What a selling application does with online orders, and the pay link of a payable document.

    The application authorizes its own record first and links it to the order line it gets back;
    this service never reads application data. No method takes a price or an amount: the
    product's price and the stock order computation decide them. The application's user holds no
    sales rights, so orders are elevated inside and returned unelevated: the caller keeps ids only
    and reads the payment facts through ``_liwan_summary``.
    """

    _name = 'liwan.payments.service'
    _description = 'LiwanOS payments service'

    @api.model
    def _liwan_elevated(self, records):
        """``records`` elevated: the one place of this service that is, for a caller whose right was checked on its own record."""
        return records.sudo()

    @api.model
    def _liwan_require_order_invoicing(self, company, partner):
        """Extension point: raise ``InvoicingRefused`` for a new online order of ``company`` for ``partner`` whose payment could
        not be invoiced; while the buyer is unknown (empty), only when no buyer's could be. It is asked before anything is
        created; an order that exists keeps its pay page and its payments."""

    @api.model
    def _liwan_new_order(self, company, partner, prepayment_percent=1.0):
        """A new online order of ``company`` for ``partner``, cancelled if it is still unpaid after the company's expiry.

        It is confirmed by stock once paid online: all of it, or ``prepayment_percent`` of it as a
        deposit. It asks for no signature. Nobody is its salesperson: everyone who reads online orders shares it, and
        stock would give it to the employee responsible for the customer.
        """
        self._liwan_require_order_invoicing(company, partner)
        elevated = self._liwan_elevated(self).env
        expiry = elevated['liwan.payments.settings']._liwan_expiry(company)
        order = elevated['sale.order'].with_company(company).create({
            'company_id': company.id,
            'partner_id': partner.id,
            'user_id': False,
            'require_payment': True,
            'require_signature': False,
            'prepayment_percent': prepayment_percent,
            'liwan_payment_deadline': fields.Datetime.now() + expiry,
        })
        return self.env['sale.order'].browse(order.id)

    @api.model
    def _liwan_add_line(self, order, product, quantity=1):
        """Add ``quantity`` of ``product`` at its own price to an open online order; the new line, unelevated.

        The line keeps the taxes stock computed for the product in the order's company, so it is priced under that
        company's own tax mode (``res.company.account_price_include``). A line of an establishment that is not
        registered for VAT is left untaxed by ``liwan_orders`` on the stock tax compute.
        """
        order = self._liwan_elevated(order)
        if not order.liwan_payment_deadline or order.state not in OPEN_STATES:
            raise UserError(self.env._("Only an open online order takes new lines."))
        line = order.env['sale.order.line'].with_company(order.company_id).create({
            'order_id': order.id,
            'product_id': product.id,
            'product_uom_qty': quantity,
        })
        return self.env['sale.order.line'].browse(line.id)

    @api.model
    def _liwan_orders_of(self, lines):
        """The orders of ``lines`` (the links an application keeps to the lines it added), unelevated."""
        return self.env['sale.order'].browse(self._liwan_elevated(lines).order_id.ids)

    @api.model
    def _liwan_request_cancel(self, orders, requested_by_customer=False, service_start=False):
        """Cancel ``orders`` not cancelled yet, through stock ``_action_cancel``.

        Money already received stays recorded and is due back (spec 5.4 rule 3): all of it, unless the
        customer asked for the cancellation, when the refund rules of the products keep their share
        (``service_start`` is when the sold service begins, for the notice tiers).
        """
        orders = self._liwan_elevated(orders).filtered(lambda order: order.state != 'cancel')
        if requested_by_customer:
            now = fields.Datetime.now()
            for order in orders:
                order._liwan_retain_for_customer_cancellation(service_start, now)
        orders._action_cancel()

    @api.model
    def _liwan_refund_recordable_amount(self, order):
        """Recording capacity for an order already authorized by its selling application."""
        return self._liwan_elevated(order)._liwan_refund_recordable_amount()

    @api.model
    def _liwan_record_refund(self, order, amount, reference):
        """Record ``amount`` the tenant refunded in the gateway dashboard under the gateway's ``reference``.

        Stock Paymob has no refund API (spec F14), so the money moves on the gateway first. Each part is
        a refund child of a received payment, newest first, done with ``reference``; stock post-processing
        then records the outbound payment. That stands whatever becomes of the credit note, which
        ``_liwan_finish_refund`` makes afterwards. The order is locked, so two refunds never both take the same
        amount due.

        :return: the refund transactions, unelevated.
        :raise AccessError: when the caller lacks ``payments.refund`` in the order's company.
        :raise RefundRefused: when ``amount`` exceeds what is due, or is not all of it where the rules
            ask for the whole amount.
        :raise RefundConflict: when another refund of the order is being recorded, a payment of it is not
            recorded yet, or a refund with the same ``reference`` and the same ``amount`` is recorded
            already (an exact replay of one gateway refund).
        """
        order = self._liwan_elevated(order)
        self._liwan_require_capability_in(REFUND, order.company_id)
        try:
            order.lock_for_update(allow_referencing=True)
        except LockError as error:
            raise RefundConflict(self.env._("Another refund of this order is being recorded.")) from error
        order.invalidate_recordset()
        payments = order.transaction_ids.filtered(lambda tx: tx.state == 'done' and tx.operation != 'refund')
        if any(not tx.is_post_processed for tx in payments):
            # Stock records no payment entry for a transaction that already has a done child.
            raise RefundConflict(self.env._("A payment of this order is still being recorded; try again later."))
        currency = order.currency_id
        recorded = self._liwan_recorded_refund(payments, reference, amount)
        if recorded:
            raise RefundConflict(self.env._(
                "This refund is already recorded on order %(order)s of %(date)s under the reference %(reference)s.",
                order=order.name,
                date=fields.Date.to_string(recorded.last_state_change.date()) if recorded.last_state_change else '',
                reference=reference,
            ))
        due = order._liwan_refund_recordable_amount()
        if currency.compare_amounts(amount, 0.0) <= 0 or currency.compare_amounts(amount, due) > 0:
            raise RefundRefused(self.env._("A refund is more than zero and at most the amount due."))
        if not order._liwan_allows_partial_refunds() and currency.compare_amounts(amount, due) != 0:
            raise RefundRefused(self.env._("The refund rules of this order ask for the whole amount due at once."))
        refunds = self._liwan_refund_payments(order, amount, reference)
        refunds._set_done()
        refunds.with_context(**{FINISHED_BY_CALLER: True})._post_process()
        # Who recorded which gateway refund: the order is elevated, so its author is the caller, named here.
        order.message_post(author_id=self.env.user.partner_id.id, body=self.env._(
            "Refund of %(amount)s recorded under the gateway reference %(reference)s.", amount=amount, reference=reference,
        ))
        self._liwan_finish_refund(refunds)
        if not all(refunds._liwan_credit_notes_in('posted').mapped('is_move_sent')):
            # The finishing cron mails the credit note: no PDF is made in the request of staff.
            refunds.env['liwan.payments.service']._liwan_finish_soon()
        return self.env['payment.transaction'].browse(refunds.ids)

    @api.model
    def _liwan_recorded_refund(self, payments, reference, amount):
        """A split part of an already recorded refund of ``amount`` under ``reference``, if any.

        Another amount under the same reference is a new refund the gateway made, not a replay.
        """
        currency = payments.currency_id[:1]
        return payments.child_transaction_ids.filtered(
            lambda tx: tx.state == 'done' and tx.operation == 'refund' and tx.provider_reference == reference
            and not currency.compare_amounts(tx.liwan_refund_amount, amount),
        )[:1]

    @api.model
    def _liwan_refund_payments(self, order, amount, reference):
        """The refund children taking ``amount`` from the order's received payments, newest first."""
        currency = order.currency_id
        payments = order.transaction_ids.filtered(lambda tx: tx.state == 'done' and tx.operation != 'refund')
        refunds = order.env['payment.transaction']
        left = amount
        for payment in payments.sorted('id', reverse=True):
            refunded = payment.child_transaction_ids.filtered(lambda tx: tx.state == 'done' and tx.operation == 'refund')
            part = min(left, payment.amount + sum(refunded.mapped('amount')))
            if currency.compare_amounts(part, 0.0) <= 0:
                continue
            refunds |= payment._create_child_transaction(
                part, is_refund=True, provider_reference=reference, liwan_refund_amount=amount,
            )
            left -= part
            if currency.compare_amounts(left, 0.0) <= 0:
                break
        return refunds

    # ---- what a recorded refund still needs ----

    @api.model
    def _liwan_finish_refund(self, refunds):
        """Credit what these recorded refunds give back of an invoice and match them in the ledger; it may run again at any time.

        The outbound payment is posted before and nothing here undoes it. A credit note that is refused leaves its cause on every
        part of its refund (``liwan_invoice_cause``) and no draft; a conflict with another transaction is raised.
        """
        refunds = self._liwan_elevated(refunds)
        # The order rows first, then the transactions: the order every recording and finish takes them in.
        refunds.source_transaction_id.sale_order_ids._liwan_take()
        refunds.source_transaction_id.sale_order_ids.invalidate_recordset()
        for orders, given_back in refunds.grouped(lambda tx: tx.source_transaction_id.sale_order_ids).items():
            orders = orders.with_company(orders.company_id[:1])
            for refund in orders._liwan_recorded_refunds():
                if refund & given_back:
                    self._liwan_finish_one_refund(orders, refund)
            orders._liwan_drop_causes()

    @api.model
    def _liwan_finish_one_refund(self, orders, refund):
        """Finish one gateway refund of ``orders``, all its parts together: the credit notes first, then the money no note takes.

        No note is made beside a draft one of an invoice to credit, which is someone's work in progress and may be it."""
        part = refund[:1]
        refund._liwan_forget_cancelled_notes()
        _matched, error = part._liwan_attempt(lambda: self._liwan_match_credit_notes(orders, refund))
        if error:
            refund._liwan_wait(self._liwan_invoice_cause_of(error))
            return
        due = self._liwan_refund_to_credit(orders, refund)
        notes, refused = None, None
        drafted = due and orders._liwan_draft_credit_notes()
        if not drafted:
            notes, refused = part._liwan_attempt(lambda: self._liwan_credit_refund(orders, refund, due))
        _returned, error = part._liwan_attempt(lambda: self._liwan_return_payments(orders, refund, due if drafted or refused else 0.0))
        if refused or error:
            refund._liwan_wait(self._liwan_invoice_cause_of(refused or error))
        elif drafted or self._liwan_refund_unsettled(orders, refund):
            refund._liwan_wait('other')
        else:
            refund._liwan_stop_waiting()
        if notes:
            self._liwan_explain_notes(orders, refund, due, notes)

    @api.model
    def _liwan_explain_notes(self, orders, refund, due, notes):
        """Say in the chatter of ``orders`` why the credit ``notes`` just posted do not total the ``due`` of ``refund``: some credit what
        nobody paid, or those of the refund itself miss it."""
        own = notes.filtered(lambda note: note.transaction_ids & refund)
        for order in orders:
            unpaid = (notes - own).filtered(lambda note, order=order: note.reversed_entry_id in order.invoice_ids)
            if unpaid:
                order.message_post(body=self.env._(
                    "%(unpaid)s of what this order invoiced is still open. It is credited too, beside the refund of %(amount)s: %(notes)s.",
                    unpaid=sum(unpaid.mapped('amount_total')), amount=due, notes=', '.join(unpaid.mapped('name')),
                ))
        credited = sum(own.mapped('amount_total'))
        if refund.currency_id.compare_amounts(credited, due) != 0:
            for order in orders:
                order.message_post(body=self.env._(
                    "The credit notes of this refund total %(credited)s, not %(amount)s: review them with an accountant.",
                    credited=credited, amount=due,
                ))

    @api.model
    def _liwan_open_refund(self, refund):
        """What of ``refund`` nothing took yet. A part recorded without a journal entry is open for all of it: the ledger can
        match it with nothing."""
        lines = refund.payment_id._liwan_open_receivables()
        unseen = refund.filtered(lambda tx: tx._liwan_lacks_entry())
        return refund.currency_id.round(sum(lines.mapped('amount_residual_currency')) - sum(unseen.mapped('amount')))

    @api.model
    def _liwan_refund_unsettled(self, orders, refund):
        """Whether ``refund`` of a cancelled order still waits once its steps are done: the ledger holds some of it open, since its
        credit note was matched with something else, or its credit note was reset to a draft, or credits more than the refund while
        no other refund is due that could take the rest: the customer would keep an open credit nobody sees."""
        if 'cancel' not in orders.mapped('state'):
            return False
        currency = refund.currency_id
        still_open = sum(refund.payment_id._liwan_open_receivables().mapped('amount_residual_currency'))
        if currency.compare_amounts(still_open, 0.0) > 0 or refund._liwan_credit_notes_in('draft'):
            return True
        if any(order.liwan_refund_due_amount for order in orders) or any(part._liwan_lacks_entry() for part in refund):
            return False
        return currency.compare_amounts(sum(refund._liwan_credit_notes_in('posted').mapped('amount_residual')), 0.0) > 0

    @api.model
    def _liwan_uncredited_refund(self, orders, refund):
        """What of ``refund`` nothing took and none of its posted credit notes credits. A note counts whole, whatever the ledger
        matched it with, less what other refunds took of it. One that misses the refund by a rounding is its note all the same."""
        still_open = self._liwan_open_refund(refund)
        notes = refund._liwan_credit_notes_in('posted')
        if not notes:
            return still_open
        currency = refund.currency_id
        others = (notes.transaction_ids - refund).payment_id.move_id
        shared = notes.line_ids.matched_debit_ids.filtered(lambda partial: partial.debit_move_id.move_id in others)
        credited = sum(orders[:1]._liwan_converted(note, note.amount_total, currency) for note in notes)
        missing = currency.round(-sum(refund.mapped('amount')) - credited + sum(shared.mapped('debit_amount_currency')))
        return min(still_open, missing) if currency.compare_amounts(missing, currency.rounding) > 0 else 0.0

    @api.model
    def _liwan_refunds_to_credit(self, orders, refund):
        """``{refund: what a credit note is still to be made for}`` of ``refund`` and the refunds of ``orders`` that wait, the oldest first:
        what nothing took or credits of each, up to what the cancelled orders invoiced above what they keep, less what those before
        it take."""
        left = sum(order._liwan_creditable() for order in orders)
        to_credit = {}
        for waiting in orders._liwan_recorded_refunds():
            if waiting == refund or any(waiting.mapped('liwan_invoice_cause')):
                to_credit[waiting] = refund.currency_id.round(min(self._liwan_uncredited_refund(orders, waiting), left))
                left -= to_credit[waiting]
        return to_credit

    @api.model
    def _liwan_refund_to_credit(self, orders, refund):
        """What of ``refund`` a credit note is still to be made for."""
        return self._liwan_refunds_to_credit(orders, refund).get(refund, 0.0)

    @api.model
    def _liwan_unpaid_to_credit(self, orders, refund, amount):
        """``{invoice: what nobody paid of it}``, to credit beside ``amount`` of ``refund``: the one place that decides it.

        In all it is what the cancelled ``orders`` invoiced above what they keep, less what ``refund`` and every refund that waits still
        credit, less the money they received and neither keep nor gave back yet, whose own refund credits it. A refund that is not
        recorded yet did not give its money back. It is no more than what the invoices ask (``sale.order._liwan_asked``) less what the
        customer may have paid already (``_liwan_unmatched_credit``).

        It is taken of the newest invoice first. A deposit waits while a newer invoice, which may deduct it, is not credited whole."""
        cancelled = orders.filtered(lambda order: order.state == 'cancel')
        receipts = orders.transaction_ids.filtered(lambda tx: tx._liwan_is_receipt())
        given_back = receipts._liwan_done_refunds().filtered('payment_id')
        kept = sum(order.liwan_retained_amount if order.state == 'cancel' else order.amount_total for order in orders)
        held = sum((receipts | given_back).mapped('amount')) - kept
        creditable = {order: order._liwan_creditable() for order in cancelled}
        left = sum(creditable.values()) - sum(self._liwan_refunds_to_credit(orders, refund).values()) - max(held, 0.0)
        # An invoice of two orders is listed once.
        open_invoices = {
            invoice: (order, uncredited, cancelled._liwan_asked(invoice, uncredited))
            for order in cancelled for invoice, _credited, uncredited in order._liwan_uncredited()
        }
        left = min(left, sum(asked for _order, _uncredited, asked in open_invoices.values())) - self._liwan_unmatched_credit(cancelled)
        unpaid, unfinished = {}, orders.browse()
        for invoice, (order, uncredited, asked) in open_invoices.items():
            whole = order._liwan_converted(invoice, uncredited, refund.currency_id)
            part = max(refund.currency_id.round(min(asked, left, creditable[order])), 0.0)
            if part and not (order in unfinished and invoice._is_downpayment()):
                unpaid[invoice] = part
                left -= part
                creditable[order] -= part
            else:
                part = 0.0
            given = max(min(amount, whole - part), 0.0)
            amount -= given
            if refund.currency_id.compare_amounts(part + given, whole) < 0:
                unfinished |= order
        return unpaid

    @api.model
    def _liwan_unmatched_credit(self, orders):
        """What the ledger holds open in favour of the customer of ``orders``, on the accounts and in the companies of their invoices, that
        may have paid them: a bank transfer that finance recorded and did not match yet, say. A credit note of these orders did not, nor
        did a gateway payment that names its orders, these or others."""
        invoices = orders.invoice_ids.filtered(lambda move: move.state == 'posted' and move.move_type == 'out_invoice')
        asked = invoices.line_ids.filtered(lambda line: line.account_id.account_type == 'asset_receivable')
        items = orders.env['account.move.line'].search([
            ('partner_id.commercial_partner_id', 'in', asked.partner_id.commercial_partner_id.ids), ('account_id', 'in', asked.account_id.ids),
            ('parent_state', '=', 'posted'), ('reconciled', '=', False), ('amount_residual', '<', 0),
            ('company_id', 'in', invoices.company_id.ids), ('move_id.reversed_entry_id', 'not in', invoices.ids),
        ]).filtered(lambda item: not item.move_id.origin_payment_id.payment_transaction_id.sale_order_ids)
        currency = orders.currency_id
        return sum(item.company_currency_id._convert(-item.amount_residual, currency, item.company_id, item.date, round=False) for item in items)

    @api.model
    def _liwan_match_credit_notes(self, orders, refund):
        """Match the open credit notes staff posted for ``orders`` with the refunds that wait for one, the oldest first, up to
        ``refund``: no second note is made for that money. Each is linked to the refund it was matched with, as a note made here is:
        that is how a run finds the refund again when the note is reset, cancelled or deleted. A refund the ledger cannot match with
        anything is linked to the notes until they credit all of it."""
        for waiting in orders._liwan_recorded_refunds():
            if waiting == refund or any(waiting.mapped('liwan_invoice_cause')):
                for note in orders._liwan_open_credit_notes(waiting):
                    lines = waiting.payment_id._liwan_open_receivables()
                    for line in lines.filtered(lambda line, note=note: line.account_id in note.line_ids.account_id):
                        if note.amount_residual:
                            note.js_assign_outstanding_line(line.id)
                            waiting.invoice_ids |= note
                    unseen = waiting.filtered(lambda tx: tx._liwan_lacks_entry())
                    if unseen and note not in waiting.invoice_ids and self._liwan_uncredited_refund(orders, waiting):
                        waiting.invoice_ids |= note
                        unseen.payment_id.invoice_ids |= note
            if waiting == refund:
                return

    @api.model
    def _liwan_credit_refund(self, orders, refund, amount):
        """Make and post the credit notes of ``orders`` for ``amount`` of ``refund``, and for what they invoiced and nobody paid. Stock
        matches each with what its invoice still asks, then with the refunds it is linked to, as it posts.

        They are posted one at a time, the newest invoice first: the note of a deposit invoice may be refused while the final
        invoice that deducts it is not credited."""
        notes = orders.env['account.move']
        currency = refund.currency_id
        if currency.compare_amounts(amount, 0.0) <= 0:
            return notes
        unpaid = self._liwan_unpaid_to_credit(orders, refund, amount)
        for order in orders:
            asked = {invoice: unpaid.pop(invoice) for invoice in order.invoice_ids if invoice in unpaid}
            part = max(min(amount, order._liwan_creditable() - sum(asked.values())), 0.0)
            drafts = order._liwan_credit_notes(part, asked, refund)
            # What the ledger cannot match is named on the payment, as stock does: the note then reads as paid.
            refund.filtered(lambda tx: tx._liwan_lacks_entry()).payment_id.invoice_ids |= drafts & refund.invoice_ids
            for note in drafts:
                self._liwan_post_order_documents(order, note)
            notes |= drafts
            amount -= part
        return notes

    @api.model
    def _liwan_return_payments(self, orders, refund, kept):
        """Match what no credit note takes of ``refund`` with the payments it gives back, then with the other open payments of
        ``orders``: a refund is taken from the newest payment, whose money an invoice may have taken.

        ``kept`` of it stays open for the note that was refused. Stock offers no way to match less than what is open, so a
        payment that would take more is left until that note is posted.
        """
        def may_take(payment, part):
            taken = min(payment._liwan_ledger_open(), self._liwan_open_refund(part))
            return refund.currency_id.compare_amounts(self._liwan_open_refund(refund) - taken, kept) >= 0

        for part in refund:
            payment = part.source_transaction_id
            # It takes every refund of the payment, so also one that waits for its note.
            others_wait = any((payment._liwan_done_refunds() - refund).mapped('liwan_invoice_cause'))
            if not others_wait and may_take(payment, part):
                payment._liwan_reconcile_own_refunds()
        for payment in orders._liwan_receipts():
            for part in refund:
                if not may_take(payment, part):
                    continue
                held = payment.payment_id._liwan_open_receivables()
                given = part.payment_id._liwan_open_receivables().filtered(lambda line, held=held: line.account_id in held.account_id)
                if given:
                    (held.filtered(lambda line, given=given: line.account_id in given.account_id) | given).reconcile()

    @api.model
    def _liwan_company_orders(self, company, refund_due=None, needs_attention=None, states=None, limit=None, offset=0):
        """The online orders of ``company`` for its payments staff, newest first, and how many match, unelevated.

        Staff hold no sales rights: the orders are read elevated once ``payments.orders.read`` is checked in
        ``company`` itself (a capability held only in a branch does not open the parent's orders).
        """
        self._liwan_require_capability_in(ORDERS_READ, company)
        domain = [ONLINE_ORDER, ('company_id', '=', company.id)]
        if refund_due is not None:
            domain.append(('liwan_refund_due_amount', '>' if refund_due else '=', 0))
        if needs_attention is not None:
            domain.append(('transaction_ids', 'any' if needs_attention else 'not any', needs_a_person(fields.Datetime.now())))
        if states:
            domain.append(('state', 'in', states))
        Order = self._liwan_elevated(self.env['sale.order'])
        orders = Order.search(domain, order='date_order desc, id desc', limit=limit, offset=offset)
        return self.env['sale.order'].browse(orders.ids), Order.search_count(domain)

    @api.model
    def _liwan_company_order(self, company, order_id):
        """The online order ``order_id`` of ``company``, unelevated, or an empty recordset."""
        self._liwan_require_capability_in(ORDERS_READ, company)
        order = self._liwan_elevated(self.env['sale.order']).search([('id', '=', order_id), ('company_id', '=', company.id), ONLINE_ORDER])
        return self.env['sale.order'].browse(order.ids)

    @api.model
    def _liwan_order_row(self, order):
        """The order's number, customer and date with its payment summary, for payments staff."""
        elevated = self._liwan_elevated(order)
        return {
            'number': elevated.name,
            'customer': elevated.partner_id.name or '',
            'date': elevated.date_order,
            **self._liwan_summary(order),
        }

    @api.model
    def _liwan_order_details(self, order):
        """What payments staff see of one online order beyond its summary: customer, lines, money moves, rules."""
        order = self._liwan_elevated(order)
        moves = order.transaction_ids.filtered(lambda tx: tx.operation != 'refund')
        moves |= moves.child_transaction_ids.filtered(lambda tx: tx.operation == 'refund')
        return {
            'lines': order._liwan_sold_lines(),
            'transactions': moves.sorted(lambda tx: (tx.create_date, tx.id)),
            'partial_refunds': order._liwan_allows_partial_refunds(),
        }

    @api.model
    def _liwan_require_capability_in(self, key, company):
        if not self.env['liwan.access.service']._liwan_has_capability(self.env.user, key, company=company):
            raise AccessError(self.env._('forbidden'))

    @api.model
    def _liwan_summary(self, order):
        """The payment facts of one online order, for the staff of the application selling through it.

        ``status`` is the payer's status, or ``cancelled``; ``expires_at`` is the payment deadline;
        ``amount_received`` is what it received less its refunds, ``amount_to_refund`` what it must give back.
        ``needs_attention``: money was received more than an hour ago and is not recorded on the order yet, or still
        waits for the order's confirmation, its invoice or what follows it, or a refund made more than an hour ago is not
        recorded or waits for its credit note (``needs_a_person``).
        """
        order = self._liwan_elevated(order)
        cancelled = order.state == 'cancel'
        return {
            'status': 'cancelled' if cancelled else self.env['liwan.payments.payer']._liwan_status(order),
            'needs_attention': bool(order.transaction_ids.filtered_domain(needs_a_person(fields.Datetime.now()))),
            'currency': order.currency_id.name,
            'amount_total': order.amount_total,
            'amount_due': 0.0 if cancelled else order._liwan_pay_amount(),
            'amount_received': order._liwan_net_received(),
            'amount_to_refund': order.liwan_refund_due_amount,
            'expires_at': order.liwan_payment_deadline,
        }

    @api.model
    def _liwan_system_admin_invoice(self, invoice_id):
        """The invoice a system administrator makes a pay link for without invoice access, or None.

        Only for whoever administers the links of the invoice's company (``administers_links``) and only for an invoice of
        the companies the session is in; the record is returned elevated so the caller can read what the link needs. An
        invoice that does not exist there is an empty record.
        """
        invoice = self._liwan_elevated(self.env['account.move']).search([
            ('id', '=', invoice_id), ('company_id', 'in', self.env.companies.ids),
        ], limit=1)
        # The invoice's own company decides, not the company the session happens to be in.
        if invoice and not administers_links(self.env['liwan.access.service'], invoice.company_id):
            return None
        return invoice

    @api.model
    def _liwan_payment_path(self, document):
        """The pay-page path of a payable document the caller has authorized; its access token is made once.

        The answer is a path, not a URL: the browser that shows it knows the tenant's public origin,
        which the server cannot always tell behind the edge.

        :raise NotInvoiceable: when a payment of the document could not be recorded.
        :raise OrderHeld: when the payment would not confirm the order.
        :raise NotPayable: when nothing is to be paid now.
        :raise NoGateway: when no live gateway can take the payment.
        """
        document = self._liwan_elevated(document)
        if not document._liwan_payment_recordable():
            raise NotInvoiceable(self.env._("Set up the sales journal in Finance before customers pay online orders."))
        if document._liwan_pay_state() != 'payable':
            if document._name == 'sale.order' and document._liwan_may_be_paid() and document._liwan_confirmation_held():
                raise OrderHeld(self.env._("This order cannot be confirmed now, so no payment of it is taken."))
            raise NotPayable(self.env._("Nothing needs to be paid now."))
        if not self.env['liwan.payments.payer']._liwan_options(document):
            raise NoGateway(self.env._("Switch a payment gateway to live first."))
        return document.get_portal_url()
