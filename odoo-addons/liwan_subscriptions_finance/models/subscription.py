# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The billing bridge's side of a subscription: the invoicing link, the end of a subscription and the hourly run.

The run first tells Subscriptions what happened to its invoices without a hook (a payment cancelled in a way that fires
none, an invoice deleted), then invoices what is due. Each subscription is taken with ``_liwan_try_lock`` (one another
transaction holds is skipped), works in a savepoint of its own, and its progress is committed before the next.
"""
import logging

from odoo import api, models

_logger = logging.getLogger(__name__)

FINANCE_FEATURE = 'finance.enabled'
SUBSCRIPTIONS_FEATURE = 'subscriptions.enabled'
BILLING_CRON = 'liwan_subscriptions_finance.ir_cron_liwan_subscriptions_billing'


class LiwanSubscription(models.Model):
    _inherit = 'liwan.subscription'

    def _liwan_invoicing_linked(self):
        """Linked while Finance can still be read (included or retained): the grace clock then waits for the invoice. The
        run itself needs Finance writable."""
        return super()._liwan_invoicing_linked() or self.env['liwan.entitlement.service']._liwan_feature_read(FINANCE_FEATURE)

    def _liwan_on_ended(self):
        """The subscription ended: the next run, which this asks for, cancels the open invoices that are not kept
        (``_liwan_invoice_due``). Nothing is voided in the seller's own session."""
        super()._liwan_on_ended()
        self.env.ref(BILLING_CRON)._trigger()

    @api.model
    def _liwan_run_locked(self, subscriptions, action):
        """Run ``action(subscription)`` for each of ``subscriptions`` that no other transaction holds, in its own savepoint,
        committing after each. False when the cron has run out of time."""
        cron = self.env['ir.cron']
        cron._commit_progress(remaining=len(subscriptions))
        for subscription in subscriptions:
            try:
                with self.env.cr.savepoint():
                    if subscription._liwan_try_lock():
                        action(subscription.with_company(subscription.company_id))
            except Exception:
                _logger.exception('subscription %s billing failed', subscription.id)
            if cron._commit_progress(1) <= 0:
                return False
        return True

    @api.model
    def _liwan_run_billing(self):
        """The hourly run: the catch-up of reports first, then one invoicing pass per subscription that is live or still
        has an open invoice. Nothing runs while Subscriptions or Finance is not writable for the tenant."""
        service = self.env['liwan.entitlement.service']
        if not (service._liwan_feature_write(SUBSCRIPTIONS_FEATURE) and service._liwan_feature_write(FINANCE_FEATURE)):
            return
        unsettled = self.env['liwan.subscription.charge'].search([('settlement', '=', False), ('invoice_id', '!=', False)])
        if not self._liwan_run_locked(unsettled.subscription_id, lambda subscription: subscription._liwan_catch_up()):
            return
        open_invoices = self.env['account.move'].search([
            ('liwan_subscription_id.status', '=', 'ended'), ('move_type', '=', 'out_invoice'),
            ('state', 'in', ('draft', 'posted')), ('payment_state', '=', 'not_paid'),
        ])
        subscriptions = self.search([('status', '!=', 'ended')], order='id') | open_invoices.liwan_subscription_id
        self._liwan_run_locked(subscriptions, lambda subscription: subscription._liwan_invoice_due())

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
