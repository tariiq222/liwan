# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""What happens to an invoice reaches its subscription: paid, voided, refunded, and the end of the subscription."""
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import BILLING_CRON, SubscriptionsFinanceCase


@tagged('post_install', '-at_install', 'liwan')
class TestPaymentReports(SubscriptionsFinanceCase):

    def test_a_payment_activates_the_subscription_and_a_repeat_changes_nothing(self):
        subscription, invoice = self.billed()
        self.register_payment(invoice)
        self.assertEqual((subscription.status, subscription.charge_ids.settlement), ('active', 'paid'))
        paid_until = subscription.paid_until
        self.assertEqual(self.env['liwan.subscription']._liwan_report_invoice_paid(invoice.id), 'already')
        self.assertEqual(subscription.paid_until, paid_until)

    def test_a_finance_only_user_registers_a_payment_and_it_is_reported(self):
        subscription, invoice = self.billed()
        self.register_payment(invoice, user=self.accountant)
        self.assertEqual((subscription.status, subscription.charge_ids.settlement), ('active', 'paid'))

    def test_a_partial_payment_reports_nothing_until_the_rest_is_paid(self):
        subscription, invoice = self.billed()
        self.register_payment(invoice, amount=300.0)
        self.assertEqual((invoice.payment_state, subscription.status, subscription.charge_ids.settlement), ('partial', 'founding', False))
        self.register_payment(invoice)
        self.assertEqual((subscription.status, subscription.charge_ids.settlement), ('active', 'paid'))

    def test_a_late_payment_after_the_suspension_restarts_the_subscription_from_today(self):
        subscription, invoice = self.billed()
        subscription._liwan_settle_timers()
        self.assertTrue(subscription.grace_ends_on)
        self.today = self.day(10)
        subscription._liwan_settle_timers()
        self.assertEqual(subscription.status, 'suspended')
        self.register_payment(invoice)
        self.assertEqual((subscription.status, subscription.anchor_date, subscription.charge_ids.settlement), ('active', self.today, 'paid'))
        self.assertGreaterEqual(subscription.paid_until, self.today)

    def test_the_grace_clock_starts_on_the_day_the_invoice_was_made(self):
        subscription = self.make(founding_in=0)
        self.today = self.day(3, subscription.founding_ends_on)
        subscription._liwan_settle_timers()
        self.assertFalse(subscription.grace_ends_on)
        self.run_billing()
        subscription._liwan_settle_timers()
        self.assertEqual(subscription.grace_ends_on, self.day(6))

    def test_a_payment_that_no_hook_told_is_reported_by_the_next_run(self):
        subscription, invoice = self.billed()
        with patch.object(type(self.env['liwan.subscription']), '_liwan_report_invoice_paid', return_value='applied'):
            self.register_payment(invoice)
        self.assertEqual(subscription.status, 'founding')
        self.run_billing()
        self.assertEqual((subscription.status, subscription.charge_ids.settlement), ('active', 'paid'))

    def test_an_invoice_that_became_cancelled_without_a_hook_is_voided_and_made_again(self):
        subscription, invoice = self.billed()
        self.env.cr.execute("UPDATE account_move SET state = 'cancel' WHERE id = %s", [invoice.id])
        self.env.invalidate_all()
        self.run_billing()
        again = self.invoices_of(subscription)
        self.assertEqual((len(again), again != invoice, again.state), (1, True, 'posted'))
        self.assertEqual(subscription.charge_ids.invoice_id, again.id)


@tagged('post_install', '-at_install', 'liwan')
class TestVoidReports(SubscriptionsFinanceCase):

    def test_a_cancelled_unpaid_invoice_is_voided_and_the_next_run_makes_a_new_one(self):
        subscription, invoice = self.billed()
        invoice.button_cancel()
        self.assertFalse(subscription.charge_ids.invoice_id)
        self.assertIn('void', self.log_kinds(subscription))
        self.assertEqual(self.env['liwan.subscription']._liwan_report_invoice_voided(invoice.id), 'already')
        self.run_billing()
        again = self.invoices_of(subscription)
        self.assertEqual((len(again), again.state, subscription.charge_ids.invoice_id), (1, 'posted', again.id))

    def test_a_credit_note_that_cancels_an_unpaid_invoice_voids_it_and_cancelling_the_note_adopts_the_invoice(self):
        subscription, invoice = self.billed()
        note = invoice._reverse_moves([{'date': invoice.date}], cancel=True)
        self.env.invalidate_all()
        self.assertEqual(invoice.payment_state, 'reversed')
        self.assertFalse(invoice._liwan_paid_by_money())
        self.assertFalse(subscription.charge_ids.invoice_id)
        note.button_cancel()
        self.env.invalidate_all()
        self.assertEqual(invoice.payment_state, 'not_paid')
        self.run_billing()
        self.assertEqual(self.invoices_of(subscription), invoice)
        self.assertEqual(subscription.charge_ids.invoice_id, invoice.id)

    def test_a_payment_after_a_void_does_not_move_the_coverage(self):
        subscription, invoice = self.billed()
        invoice.button_draft()
        self.assertFalse(subscription.charge_ids.invoice_id)
        self.assertEqual(self.env['liwan.subscription']._liwan_report_invoice_paid(invoice.id), 'unknown')
        self.assertEqual(subscription.status, 'founding')


@tagged('post_install', '-at_install', 'liwan')
class TestRefundReports(SubscriptionsFinanceCase):

    def paid_invoice(self):
        subscription, invoice = self.billed()
        self.register_payment(invoice)
        return subscription, invoice

    def test_a_credit_note_alone_is_a_correction_and_refunds_nothing(self):
        subscription, invoice = self.paid_invoice()
        self.credit_note(invoice)
        self.assertEqual((subscription.status, subscription.charge_ids.refunded_on), ('active', False))

    def test_a_credit_note_paid_back_in_money_refunds_the_period_and_ends_the_subscription(self):
        subscription, invoice = self.paid_invoice()
        note = self.credit_note(invoice)
        self.register_payment(note)
        self.assertEqual(note.payment_state in ('paid', 'in_payment'), True)
        self.assertEqual((subscription.status, subscription.charge_ids.refunded_on), ('ended', self.today))

    def test_a_partial_credit_note_paid_back_is_not_a_full_refund(self):
        subscription, invoice = self.paid_invoice()
        note = self.credit_note(invoice)
        self.register_payment(note, amount=200.0)
        self.assertEqual((subscription.status, subscription.charge_ids.refunded_on), ('active', False))


@tagged('post_install', '-at_install', 'liwan')
class TestEndedSubscriptions(SubscriptionsFinanceCase):

    def audited(self, move, action):
        return self.env['liwan.finance.audit.event'].search_count(
            [('res_model', '=', 'account.move'), ('res_id', '=', move.id), ('action', '=', action)],
        )

    def test_a_seller_without_finance_ends_a_subscription_and_the_cancel_waits_for_the_run(self):
        subscription, invoice = self.billed()
        cron = self.env.ref(BILLING_CRON)
        triggers = self.env['ir.cron.trigger'].search_count([('cron_id', '=', cron.id)])
        subscription.with_user(self.manager)._liwan_end('the customer left')
        self.assertEqual(subscription.status, 'ended')
        self.assertEqual((invoice.state, subscription.charge_ids.invoice_id), ('posted', invoice.id))
        self.assertEqual(self.env['ir.cron.trigger'].search_count([('cron_id', '=', cron.id)]), triggers + 1)
        self.run_billing()
        self.assertEqual((invoice.state, subscription.charge_ids.invoice_id), ('cancel', False))
        self.assertEqual(self.audited(invoice, 'invoice_cancelled'), 1)

    def test_a_settled_period_whose_money_came_back_keeps_its_receivable_after_the_end(self):
        subscription, invoice = self.billed()
        self.register_payment(invoice)
        subscription._liwan_end('the customer left')
        invoice.line_ids.filtered(lambda line: line.account_id.account_type == 'asset_receivable').remove_move_reconcile()
        self.env.invalidate_all()
        self.assertEqual(invoice.payment_state, 'not_paid')
        self.run_billing()
        self.assertEqual((invoice.state, subscription.charge_ids.invoice_id), ('posted', invoice.id))

    def test_an_invoice_paid_after_the_end_is_kept_and_stamped_for_a_refund(self):
        subscription, invoice = self.billed()
        subscription._liwan_end('the customer left')
        self.register_payment(invoice)
        charge = subscription.charge_ids
        self.assertEqual((charge.settlement, charge.paid_on_ended, subscription.status), ('paid', True, 'ended'))
        self.run_billing()
        self.assertEqual(invoice.state, 'posted')
        self.assertTrue(subscription._liwan_refund_allowed()['allowed'])

    def test_an_ended_subscription_is_not_invoiced_and_its_draft_goes(self):
        subscription = self.make(founding_in=0)
        self.today = subscription.founding_ends_on
        with patch.object(type(self.env['account.move']), 'action_post', side_effect=UserError('refused')):
            self.run_billing()
        draft = self.invoices_of(subscription)
        subscription._liwan_end('the customer left')
        self.run_billing()
        self.assertFalse(self.invoices_of(subscription))
        self.assertFalse(draft.exists())
        self.assertEqual(self.audited(draft, 'invoice_deleted'), 1)
