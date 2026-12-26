# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The billing bridge's side of a subscription: the invoicing link, the end of a subscription and the hourly run.

The run takes the subscriptions in turn (``_liwan_visit_in_turn`` of Subscriptions). For each it first tells Subscriptions what
happened to its invoices without a hook (a payment cancelled in a way that fires none, an invoice deleted), then invoices what
is due. Each is taken with ``_liwan_try_lock`` (one another transaction holds is skipped), works in a savepoint of its own, and
is committed before the next.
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
        with an invoice or still has an open invoice, both in its one turn (``_liwan_visit_in_turn``). Nothing runs while
        Subscriptions or Finance is not writable for the tenant."""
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
