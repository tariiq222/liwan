# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""What happens to a subscription's invoice, told to the subscription.

The invoice carries the subscription it bills (``liwan_subscription_id``). Posting it reports the invoice created, money
that settles it in full reports it paid (a cheque only once the bank collected it), resetting it to draft (or a credit
note that cancels it) reports it voided, and a credit note paid out in money reports it refunded. Subscriptions decides
what each fact means; nothing here judges a period, a grace day or a state of the subscription. Every report is idempotent
on the Subscriptions side.
"""
from odoo import Command, fields, models
from odoo.exceptions import AccessError, UserError

from .subscription import BILLING_CRON
from odoo.addons.liwan_subscriptions.models.subscription_billing import APPLIED

SUBSCRIPTION_MOVE = 'out_invoice'
SETTLED_STATES = ('paid', 'in_payment')
# A line of the invoice is compared to a billed line at this many digits.
DIGITS = 6


def period_label(due):
    """What ties an invoice to the one period it bills (``invoice_origin``)."""
    return f"{due['subscription'].reference} {due['period_start']}/{due['period_end']}"


def awaited_until(cheque):
    """The last day ``cheque`` is waited for: its maturity date, or its payment date when it has none."""
    return cheque.liwan_cheque_maturity_date or cheque.date


class AccountMove(models.Model):
    _inherit = 'account.move'

    liwan_subscription_id = fields.Many2one(
        'liwan.subscription', string='Subscription', check_company=True, copy=False, readonly=True,
        index='btree_not_null', ondelete='restrict',
    )

    # ---- what the invoice bills ----

    def _liwan_invoice_lines(self):
        return self.invoice_line_ids.filtered(lambda line: line.display_type == 'product')

    def _liwan_bills(self, due):
        """Whether this invoice bills exactly ``due`` (a description from ``_liwan_due_charge``): the same period,
        customer, company, currency, products, quantities and prices, no discount, and an untaxed total equal to the
        charge."""
        self.ensure_one()
        subscription = due['subscription']
        billed = sorted(
            (item['product'].id, round(item['quantity'], DIGITS), round(item['unit_price'], DIGITS), 0.0) for item in due['lines']
        )
        invoiced = sorted(
            (line.product_id.id, round(line.quantity, DIGITS), round(line.price_unit, DIGITS), round(line.discount, DIGITS))
            for line in self._liwan_invoice_lines()
        )
        return (
            self.invoice_origin == period_label(due)
            and (self.partner_id, self.company_id, self.currency_id) == (subscription.partner_id, subscription.company_id, due['currency'])
            and self.currency_id.compare_amounts(self.amount_untaxed, due['amount']) == 0
            and billed == invoiced
        )

    def _liwan_subscription_values(self, due, journal):
        """The values of the draft invoice of ``due``: the taxes are left to Finance, the day it is due is the day it is issued."""
        subscription = due['subscription']
        today = subscription._liwan_today(subscription.company_id)
        period = f"{due['period_start']} - {due['period_end']}"
        return {
            'move_type': SUBSCRIPTION_MOVE, 'company_id': subscription.company_id.id, 'partner_id': subscription.partner_id.id,
            'journal_id': journal.id, 'currency_id': due['currency'].id, 'liwan_subscription_id': subscription.id,
            'invoice_date': today, 'invoice_date_due': today, 'invoice_payment_term_id': False,
            'invoice_origin': period_label(due),
            'invoice_line_ids': [
                Command.create({
                    'product_id': item['product'].id, 'quantity': item['quantity'], 'price_unit': item['unit_price'],
                    'name': f"{item['product'].name} | {period}",
                })
                for item in due['lines']
            ],
        }

    # ---- the taxes ----

    def _prepare_product_base_line_for_taxes_computation(self, product_line):
        """A subscription's price is tax exclusive whatever the price mode of the company or its tax: on its invoice and
        the credit notes of that invoice, stock's own ``total_excluded`` mode adds a price-included tax on top instead of
        taking it out of the price. The document decides, so a line typed again keeps the mode."""
        base_line = super()._prepare_product_base_line_for_taxes_computation(product_line)
        if self.liwan_subscription_id or self._liwan_credited_invoice().liwan_subscription_id:
            base_line['special_mode'] = 'total_excluded'
        return base_line

    # ---- what money did ----

    def _liwan_paid_by_money(self):
        """Whether the invoice is settled and a real payment or bank line did it: a write-off or a credit note alone is not
        a payment, nor is a cheque the bank has not collected yet (Finance's ``_liwan_uncollected_cheques`` decides)."""
        self.ensure_one()
        return self.payment_state in SETTLED_STATES and any(self._liwan_settled_money()) and not self._liwan_uncollected_cheques()

    def _liwan_paid_beyond(self):
        """Whether a payment that settled this invoice keeps money that settled nothing: part of it is open on the customer's
        account."""
        lines = self._liwan_settled_money()[0].move_id.line_ids.filtered(
            lambda line: line.account_id.account_type == 'asset_receivable' and line.parent_state == 'posted',
        )
        return any(line.amount_residual < 0 for line in lines)

    def _liwan_covering_cheques(self):
        """The uncollected cheques, past their date or not, that settled this invoice in full (a short cheque leaves it partly
        paid and covers nothing), or None when the user may not read everything that settled it."""
        try:
            if self and not self._liwan_settlement_readable():
                return None
            covered = self.state == 'posted' and self.payment_state in SETTLED_STATES
            return self._liwan_uncollected_cheques() if covered else self.env['account.payment']
        except AccessError:
            return None

    def _liwan_money_returned(self):
        """Whether this credit note was paid back to the customer by an outbound payment."""
        self.ensure_one()
        return self.payment_state in SETTLED_STATES and bool(
            self._liwan_settled_money()[0].filtered(lambda payment: payment.payment_type == 'outbound'),
        )

    def _liwan_refunded_invoice(self):
        """The subscription invoice this credit note has just given back in money, or empty: every posted credit note of
        the invoice that was paid back in money adds up to its whole total. A credit that only corrects the books (reconciled
        against the invoice, no money out) is not a refund."""
        self.ensure_one()
        invoice = self._liwan_credited_invoice()
        if not (invoice.liwan_subscription_id and self._liwan_money_returned()):
            return self.browse()
        notes = self.search([('reversed_entry_id', '=', invoice.id), ('move_type', '=', 'out_refund'), ('state', '=', 'posted')])
        returned = sum(note.amount_total for note in notes if note._liwan_money_returned())
        return invoice if invoice.currency_id.compare_amounts(returned, invoice.amount_total) >= 0 else self.browse()

    # ---- the facts, reported ----

    def _liwan_subscription_invoices(self, state):
        return self.filtered(lambda move: move.liwan_subscription_id and move.move_type == SUBSCRIPTION_MOVE and move.state == state)

    def _post(self, soft=True):
        """A draft invoice of a subscription posts only while it bills the charge due now, and reports itself created.

        The subscription is locked before Finance posts, and the check runs under that lock; an invoice a charge already
        carries (a settled one posted again) is neither checked nor reported created. Only the moves Finance returned as
        posted are reported, and a refusal of Subscriptions (409) undoes the post. Money that arrived while an invoice was a
        draft is reported here, for a carried one too: no hook tells it, and the run repairs unsettled charges only.
        """
        pending = self._liwan_subscription_invoices('draft')
        if not pending:
            return super()._post(soft)
        pending.liwan_subscription_id._liwan_lock()
        carried = set(self.env['liwan.subscription.charge'].search([('invoice_id', 'in', pending.ids)]).mapped('invoice_id'))
        dues = {}
        pending = pending.filtered(lambda move: move.id not in carried)
        for move in pending:
            subscription = move.liwan_subscription_id
            due = subscription._liwan_due_charge(subscription._liwan_today(subscription.company_id))
            if not due or not move._liwan_bills(due):
                raise UserError(self.env._('This invoice no longer bills what its subscription has due. Cancel it.'))
            dues[move.id] = due
        posted = super()._post(soft)
        for move in posted.filtered(lambda item: item.id in dues):
            move.liwan_subscription_id._liwan_report_invoice_created(dues[move.id], move.id)
        posted._liwan_report_paid()
        return posted

    def _liwan_announce_paid(self):
        """Finance calls this for the invoices Odoo just reported paid and for those of a cheque the bank just collected:
        the subscription invoices among them are reported, announced before or not.

        After a payment this runs as the user who registered it. After a collection ``self`` is already elevated by
        Finance (its documented case): whoever matches the bank line may read neither the invoice nor its company. The
        report runs inside that elevation and writes only the subscription, its charge, its log and its notices.
        """
        super()._liwan_announce_paid()
        self._liwan_report_paid()

    def _liwan_report_paid(self):
        """Report the settled subscription invoices of ``self`` that money paid.

        The subscriptions are locked before anything is judged, also for an invoice that is a draft, partly paid or waiting
        for a cheque. Under REPEATABLE READ a cheque that clears at the same time as another cheque, the last payment, the
        posting of the invoice or the run does not see what the other does, and each would leave the report to the other:
        the lock is a real update, so one of them fails to serialize and its retry sees both.

        An invoice that waits for its cheque pauses the clock of its subscription instead, under the same lock.
        """
        self.filtered(lambda move: move.move_type == SUBSCRIPTION_MOVE).liwan_subscription_id._liwan_lock()
        for move in self._liwan_subscription_invoices('posted').sorted('id'):
            if move.payment_state not in SETTLED_STATES:
                continue
            if not move._liwan_settlement_readable():
                move.liwan_subscription_id._liwan_ask_timers()
            elif move._liwan_paid_by_money():
                move._liwan_report_settled()
            else:
                move._liwan_pause_clock()

    def _liwan_pause_clock(self):
        """Refresh the clock that runs for this invoice, which waits for its cheque and whose settlement the user may read. The
        clock of another period's invoice is left alone. A user who may not write the subscription is not refused: the
        timers are asked to run now instead."""
        self.ensure_one()
        subscription = self.liwan_subscription_id._filtered_access('write')
        if not subscription:
            self.liwan_subscription_id._liwan_ask_timers()
        elif subscription._liwan_unsettled_charge().invoice_id == self.id:
            subscription._liwan_refresh_clock()

    def _liwan_settlement_readable(self):
        """Whether the user may read every entry that settled this invoice or one of its credit notes. A payer scoped to a
        branch may not read a payment of the parent company: the payment is not refused for it, the next run reports."""
        self.ensure_one()
        documents = self | self.reversal_move_ids
        return all(
            records._filtered_access('read') == records
            for records in (documents._get_reconciled_amls(), documents.matched_payment_ids)
        )

    def _liwan_report_settled(self):
        """Report this invoice paid, then refunded when its credit notes were paid back in money before the payment
        counted: Subscriptions ignores the refund of a charge that is not paid. The first report asks for the hourly run,
        which mails the invoice to the customer: no PDF is made here, under the subscription's lock."""
        self.ensure_one()
        self.reversal_move_ids._liwan_report_founding_refunds()
        Subscription = self.env['liwan.subscription']
        if Subscription._liwan_report_invoice_paid(self.id) == APPLIED:
            self.env.ref(BILLING_CRON)._trigger()
        if any(note._liwan_refunded_invoice() for note in self.reversal_move_ids):
            Subscription._liwan_report_invoice_refunded(self.id)

    def _invoice_paid_hook(self):
        """A credit note paid back in money that completes the refund of a subscription invoice reports it refunded. The
        paid invoices arrive through ``_liwan_announce_paid``."""
        result = super()._invoice_paid_hook()
        self._liwan_report_founding_refunds()
        for note in self.filtered(lambda move: move.move_type == 'out_refund' and move.state == 'posted'):
            invoice = note._liwan_refunded_invoice()
            if invoice:
                self.env['liwan.subscription']._liwan_report_invoice_refunded(invoice.id)
        return result

    def _liwan_report_founding_refunds(self):
        for note in self.filtered(lambda move: move.move_type == 'out_refund' and move.state == 'posted'):
            subscription = note._liwan_credited_invoice().liwan_subscription_id
            if subscription and note._liwan_has_outbound_money():
                subscription._liwan_lock()._liwan_payment_given_back(refunded=True)

    def button_draft(self):
        """A posted subscription invoice reset to draft (``button_cancel`` goes through here) is reported voided, after
        its subscription was locked."""
        posted = self._liwan_subscription_invoices('posted')
        posted.liwan_subscription_id._liwan_lock()
        result = super().button_draft()
        for move in posted:
            self.env['liwan.subscription']._liwan_report_invoice_voided(move.id)
        return result


class AccountMoveLine(models.Model):
    _inherit = 'account.move.line'

    def _reconcile_post_hook(self, data):
        """An invoice settled in full by a credit note becomes ``reversed``, which stock does not pass to
        ``_invoice_paid_hook``: its subscription is told it was voided."""
        super()._reconcile_post_hook(data)
        data['not_paid_invoices']._liwan_report_founding_refunds()
        for invoice in data['not_paid_invoices']._liwan_subscription_invoices('posted').filtered(
            lambda move: move.payment_state == 'reversed',
        ):
            self.env['liwan.subscription']._liwan_report_invoice_voided(invoice.id)
