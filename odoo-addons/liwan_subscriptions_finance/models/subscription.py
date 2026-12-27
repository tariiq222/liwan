# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The billing bridge's side of a subscription: the invoicing link, the end of a subscription and the hourly run.

The run takes the subscriptions in turn (``_liwan_visit_in_turn`` of Subscriptions). For each it first tells Subscriptions what
happened to its invoices without a hook (a payment cancelled in a way that fires none, an invoice deleted), then invoices what
is due. Each is taken with ``_liwan_try_lock`` (one another transaction holds is skipped), works in a savepoint of its own, and
is committed before the next. Once every subscription had its turn the run mails the invoices that money paid to their customers.
"""
import logging

from odoo import api, fields, models

_logger = logging.getLogger(__name__)

FINANCE_FEATURE = 'finance.enabled'
SUBSCRIPTIONS_FEATURE = 'subscriptions.enabled'
BILLING_CRON = 'liwan_subscriptions_finance.ir_cron_liwan_subscriptions_billing'


class LiwanSubscription(models.Model):
    _inherit = 'liwan.subscription'

    # The last turn in the hourly run of the invoices, as ``timers_visited_at`` is for the timers.
    billing_visited_at = fields.Datetime(readonly=True, copy=False, groups=fields.NO_ACCESS)

    _live_billing_visited_at = models.Index("(billing_visited_at NULLS FIRST, id) WHERE status <> 'ended'")

    def _liwan_invoicing_linked(self):
        """Linked while Finance can still be read (included or retained): the grace clock then waits for the invoice. The
        run itself needs Finance writable."""
        return super()._liwan_invoicing_linked() or self.env['liwan.entitlement.service']._liwan_feature_read(FINANCE_FEATURE)

    def _liwan_on_ended(self):
        """The subscription ended: the next run, which this asks for, cancels the open invoices that are not kept
        (``_liwan_invoice_due``). Nothing is voided in the seller's own session."""
        super()._liwan_on_ended()
        self._liwan_visit_first('billing_visited_at')
        self.env.ref(BILLING_CRON)._trigger()

    def _liwan_run_row_billing(self):
        """Lock this subscription, catch its reports up, then invoice what is due; a step that fails does not stop the other.
        False when another transaction holds it."""
        if not self._liwan_try_lock():
            return False
        subscription = self.with_company(self.company_id)
        for step in (subscription._liwan_catch_up, subscription._liwan_invoice_due):
            try:
                with self.env.cr.savepoint():
                    step()
            except Exception:
                _logger.exception('subscription %s billing failed', self.id)
        return True

    @api.model
    def _liwan_run_billing(self):
        """The hourly run: the catch-up of reports and the invoicing of every subscription that is live, has an unsettled charge
        with an invoice or still has an open invoice, both in its one turn (``_liwan_visit_in_turn``), then the mail of the paid
        invoices. Nothing runs while Subscriptions or Finance is not writable for the tenant."""
        service = self.env['liwan.entitlement.service']
        if not (service._liwan_feature_write(SUBSCRIPTIONS_FEATURE) and service._liwan_feature_write(FINANCE_FEATURE)):
            return
        unsettled = self.env['liwan.subscription.charge'].search([
            ('subscription_id.status', '=', 'ended'), ('settlement', '=', False), ('invoice_id', '!=', False),
        ])
        open_invoices = self.env['account.move'].search([
            ('liwan_subscription_id.status', '=', 'ended'), ('move_type', '=', 'out_invoice'),
            ('state', 'in', ('draft', 'posted')), ('payment_state', '=', 'not_paid'),
        ])
        ended = unsettled.subscription_id | open_invoices.liwan_subscription_id
        self._liwan_visit_in_turn('billing_visited_at', [
            ([('status', '=', 'ended'), ('id', 'in', ended.ids)], lambda subscription: subscription._liwan_run_row_billing()),
            ([('status', '!=', 'ended')], lambda subscription: subscription._liwan_run_row_billing()),
        ])
        try:
            # No time left: keep the mail tail in this pass, so billing cannot start a new pass before the mail gets its turn.
            if not self._liwan_tail_has_time(lambda: self._liwan_mail_paid_invoices(pending_only=True)):
                return
            with self.env.cr.savepoint():
                self._liwan_mail_paid_invoices()
        except Exception:
            _logger.exception('paid subscription invoices not mailed')

    def _liwan_catch_up(self):
        """Report what became of the invoices of the unsettled charges that no hook told: an invoice that is gone, back in
        draft, cancelled or reversed is voided; one settled by a real payment (a cheque once collected) is paid."""
        self.ensure_one()
        Move = self.env['account.move']
        for charge in self.charge_ids.filtered(lambda row: not row.settlement and row.invoice_id):
            move = Move.browse(charge.invoice_id).exists()
            if not move or move.state != 'posted' or move.payment_state == 'reversed':
                self._liwan_report_invoice_voided(charge.invoice_id)
            elif move._liwan_paid_by_money():
                move._liwan_report_settled()

    @api.model
    def _liwan_mail_paid_invoices(self, *, pending_only=False):
        """Mail every subscription invoice that money paid to its customer, once. One that was sent before, by staff too, is not
        mailed again, and one that cannot be mailed yet is tried by the next run. That run is asked for now when this call
        reached its limit, only after it queued something: each such run leaves fewer. The seller hears of a customer without
        an address and of a mail that failed for good. ``pending_only`` only reads whether an unsent candidate needs this
        evaluation, without checking money, rendering a PDF or queuing mail."""
        charges = {charge.invoice_id: charge for charge in self._liwan_charges_to_mail()}
        invoices = self.env['account.move'].browse(list(charges)).exists()._liwan_subscription_invoices('posted')
        sent = invoices.filtered('is_move_sent')
        if pending_only:
            return bool(invoices - sent)
        # The money check is costly: a mailed invoice gets it only when its mail failed, before the seller hears of it.
        unsent = (invoices - sent).filtered(lambda move: move._liwan_paid_by_money())
        outcomes = unsent._liwan_mail_to_customer()
        delivery = sent._liwan_mail_delivery()
        failed = sent.filtered(lambda move: delivery[move.id]['status'] == 'failed' and move._liwan_paid_by_money())
        for invoice in unsent.filtered(lambda move: outcomes[move.id].code == 'no_address') | failed:
            invoice.liwan_subscription_id._liwan_tell_not_mailed(charges[invoice.id])
        if {'queued', 'busy'} <= {outcome.code for outcome in outcomes.values()}:
            self.env.ref(BILLING_CRON)._trigger()
        return None
