# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The automatic charge of a renewal through the bridge: the payment, recorded on the payment service's own cursor, settles
the charge and moves the coverage exactly once."""
from datetime import timedelta

from odoo import fields
from odoo.tests import tagged

from .common import SubscriptionsFinanceCase
from .test_cheque_pause import PauseCase
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_payments.models.payment_token import CardRefused
from odoo.addons.liwan_payments.models.payments_charge_service import (
    CRON_RESOLVE_AFTER,
)
from odoo.addons.liwan_payments.tests.test_saved_cards import SavedCardCase, payment_for


class RenewalCase(SavedCardCase, SubscriptionsFinanceCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        set_probe_feature(cls, key='payments.enabled', enabled=True)

    def setUp(self):
        super().setUp()
        self.moment = fields.Datetime.now()  # An attempt is stamped by the database clock.

    def renewal(self, close_outward=False):
        """An active subscription of a customer with a saved card, whose renewal the run has just invoiced."""
        subscription, first = self.billed()
        self.register_payment(first)
        self.assertEqual((subscription.status, subscription.charge_ids.autocharge_state), ('active', False))
        self.save_card(partner=subscription.partner_id)
        if close_outward:
            self.outward = False
        self.today = subscription.renewal_date
        self.run_billing()
        charge = subscription.charge_ids[-1]
        self.assertEqual((charge.settlement, charge.autocharge_state), (False, 'due'))
        return subscription, charge

    def run_autocharges(self):
        self.env.flush_all()
        self.env['liwan.subscription.charge']._liwan_run_autocharges()
        self.env.invalidate_all()

    def seller_notices(self, subscription, kind):
        return self.env['liwan.subscription.notice'].search_count([
            ('subscription_id', '=', subscription.id), ('kind', '=', kind), ('audience', '=', 'seller'),
        ])


@tagged('post_install', '-at_install', 'liwan')
class TestAutomaticRenewal(RenewalCase):

    def pending(self):
        """A renewal whose charge got no answer from the gateway."""
        subscription, charge = self.renewal()
        self.gateway.on('POST', '/payments', self.timeout_on_post)
        self.run_autocharges()
        self.assertEqual(charge.autocharge_state, 'pending')
        return subscription, charge

    def capture(self, charge):
        """The payments cron finds the payment of the open attempt captured."""
        self.holds_payment_as('paid')
        self.age(charge.autocharge_tx_id, CRON_RESOLVE_AFTER + timedelta(minutes=1))
        self.service._liwan_cron_resolve_card_charges()
        self.env.invalidate_all()

    def team_notices(self, subscription, kind):
        return self.env['liwan.subscription.notice'].search_count([
            ('subscription_id', '=', subscription.id), ('kind', '=', kind), ('audience', '=', 'team'),
        ])

    def test_the_charge_of_the_rest_of_a_partly_paid_invoice_is_no_double_payment(self):
        subscription, charge = self.renewal()
        invoice = self.env['account.move'].browse(charge.invoice_id)
        self.register_payment(invoice, amount=300.0)
        self.assertEqual(invoice.payment_state, 'partial')
        rest = invoice.amount_residual
        self.run_autocharges()
        self.run_billing()
        self.assertEqual((charge.autocharge_state, charge.autocharge_tx_id.amount), ('paid', rest))
        self.assertEqual((charge.settlement, subscription.paid_until), ('paid', charge.period_end))
        self.assertEqual(self.seller_notices(subscription, 'double_payment'), 0)

    def test_an_invoice_paid_by_bank_and_then_captured_is_one_double_payment(self):
        subscription, charge = self.pending()
        self.register_payment(self.env['account.move'].browse(charge.invoice_id))
        covered = subscription.paid_until
        self.assertEqual((charge.settlement, covered), ('paid', charge.period_end))
        self.capture(charge)
        for _run in range(2):
            self.run_autocharges()
            self.run_billing()
        self.assertEqual((charge.autocharge_state, subscription.paid_until), ('paid', covered))
        self.assertEqual(self.seller_notices(subscription, 'double_payment'), 1)

    def test_a_capture_after_a_cover_by_hand_is_told_once_whichever_side_finds_it(self):
        subscription, charge = self.pending()
        subscription._liwan_manual_settle('paid in cash', 'cover', charge.period_start, charge.period_end)
        self.capture(charge)
        self.assertEqual(self.seller_notices(subscription, 'double_payment'), 1, 'the bridge told it as the payment was recorded')
        self.today = self.day(1)
        for _run in range(2):
            self.run_autocharges()
            self.run_billing()
        self.assertEqual((charge.autocharge_state, self.seller_notices(subscription, 'double_payment')), ('paid', 1))

    def test_a_capture_on_a_cancelled_invoice_is_recorded_and_told_and_nothing_is_charged_again(self):
        """The money is recorded on the customer, open; the invoice that replaced the cancelled one is not charged, and the
        seller is told once."""
        subscription, charge = self.pending()
        first = self.env['account.move'].browse(charge.invoice_id)
        first.button_cancel()
        self.run_billing()
        self.assertNotIn(charge.invoice_id, (0, first.id))
        self.capture(charge)
        attempt = charge.autocharge_tx_id
        self.assertEqual((attempt.state, attempt.is_post_processed, attempt.invoice_ids), ('done', True, first))
        self.assertEqual((attempt.payment_id.partner_id, first.state), (first.commercial_partner_id, 'cancel'))
        self.moment += timedelta(hours=2)
        for _run in range(2):
            self.run_autocharges()
        self.assertEqual((charge.autocharge_state, charge.settlement, len(self.gateway.posts())), ('paid', False, 1))
        self.assertEqual(self.seller_notices(subscription, 'unknown_payment'), 1)

    def test_the_charge_pays_the_renewal_and_the_coverage_moves_once(self):
        subscription, charge = self.renewal()
        payments = self.log_kinds(subscription).count('payment')
        for _run in range(2):
            self.run_autocharges()
            self.run_billing()
        self.assertEqual((charge.autocharge_state, charge.settlement, len(self.gateway.posts())), ('paid', 'paid', 1))
        self.assertEqual((subscription.status, subscription.paid_until), ('active', charge.period_end))
        self.assertEqual(self.log_kinds(subscription).count('payment'), payments + 1)
        self.assertEqual(self.env['account.move'].browse(charge.invoice_id).payment_state, 'paid')

    def test_a_declined_charge_leaves_the_coverage_and_the_status(self):
        subscription, charge = self.renewal()
        covered = subscription.paid_until
        self.gateway.on('POST', '/payments', lambda _path, body: (201, payment_for(body, 'failed')))
        for _run in range(2):
            self.run_autocharges()
            self.run_billing()
        self.assertEqual((charge.autocharge_state, charge.settlement, len(self.gateway.posts())), ('failed', False, 1))
        self.assertEqual((subscription.status, subscription.paid_until, subscription.grace_ends_on), ('active', covered, False))
        self.assertEqual(self.env['account.move'].browse(charge.invoice_id).payment_state, 'not_paid')

    def test_a_subscription_that_ends_while_the_gateway_is_asked_keeps_the_payment_for_a_refund(self):
        subscription, charge = self.renewal()
        covered = subscription.paid_until

        def end_then_pay(_path, body):
            subscription._liwan_end('over')
            self.env.flush_all()
            return 201, payment_for(body)
        self.gateway.on('POST', '/payments', end_then_pay)
        self.run_autocharges()
        self.assertEqual((charge.autocharge_state, charge.settlement, charge.paid_on_ended), ('paid', 'paid', True))
        self.assertEqual((subscription.status, subscription.paid_until), ('ended', covered))
        self.assert_late_money_told(subscription)

    def assert_late_money_told(self, subscription):
        self.assertTrue(subscription.ended_refund_due)
        self.assertEqual(self.team_notices(subscription, 'payment_on_ended'), 1)
        self.assertEqual(subscription._liwan_refund_allowed(), {'allowed': True, 'reason': 'payment_on_ended'})

    def test_a_charge_captured_after_the_end_is_due_and_told_once(self):
        subscription, charge = self.pending()
        subscription._liwan_end('over')
        self.capture(charge)
        for _run in range(2):
            self.run_autocharges()
            self.run_billing()
        self.assertEqual((charge.autocharge_state, charge.settlement, charge.paid_on_ended), ('paid', 'paid', True))
        self.assert_late_money_told(subscription)

    def test_a_charge_captured_after_the_run_cancelled_the_invoice_of_the_end_is_recorded_and_told(self):
        subscription, charge = self.pending()
        invoice = self.env['account.move'].browse(charge.invoice_id)
        subscription._liwan_end('over')
        self.run_billing()
        self.assertEqual((invoice.state, charge.invoice_id), ('cancel', 0))
        self.capture(charge)
        attempt = charge.autocharge_tx_id
        self.assertEqual((attempt.state, attempt.is_post_processed, attempt.payment_id.partner_id), ('done', True, invoice.commercial_partner_id))
        for _run in range(2):
            self.run_autocharges()
        self.assertEqual((charge.autocharge_state, invoice.state), ('paid', 'cancel'))
        self.assertFalse(charge.settlement or subscription.refund_due_at)
        self.assertEqual(self.team_notices(subscription, 'charge_unknown'), 1)
        self.assertEqual(self.seller_notices(subscription, 'unknown_payment'), 1)


@tagged('post_install', '-at_install', 'liwan')
class TestAutomaticRenewalWithACheque(RenewalCase, PauseCase):
    """The card is not charged for a renewal a cheque was given for, neither while it is collected nor after it bounced."""

    def renewal_with_cheque(self, close_outward=False):
        """A renewal invoiced on day 31 whose cheque of day 45 arrives that day, before the card was tried."""
        subscription, charge = self.renewal(close_outward=close_outward)
        cheque = self.cheque_of(self.env['account.move'].browse(charge.invoice_id), dated=45)
        self.assertEqual((self.today, charge.liwan_clock_resumes_on), (self.on_day(31), self.on_day(46)))
        return subscription, charge, cheque

    def assert_card_untouched(self, charge):
        self.assertEqual((charge.autocharge_state, charge.autocharge_reason, self.gateway.posts()), ('skipped', 'already_paid', []))

    def test_a_paused_period_is_not_charged_and_its_collection_pays_it_once(self):
        subscription, charge, cheque = self.renewal_with_cheque()
        for offset in (31, 40):
            self.go_to(offset)
            self.run_autocharges()
            self.assert_card_untouched(charge)
        self.collect(cheque)
        self.go_to(40)
        self.run_autocharges()
        self.assert_card_untouched(charge)
        self.assertEqual((charge.settlement, subscription.paid_until), ('paid', charge.period_end))
        self.assertEqual(self.seller_notices(subscription, 'double_payment'), 0)

    def assert_bounce_leaves_the_card(self, close_outward=False):
        subscription, charge, cheque = self.renewal_with_cheque(close_outward=close_outward)
        if close_outward:
            self.assertFalse(self.outward)
            cards = self.env['payment.token'].search_count([('partner_id', '=', subscription.partner_id.id)])
            with self.assertRaises(CardRefused) as refusal:
                self.save_card(partner=subscription.partner_id, token_id='token_closed_cheque_fixture')
            self.assertEqual(refusal.exception.reason, 'provider_disabled')
            self.assertEqual(self.env['payment.token'].search_count([('partner_id', '=', subscription.partner_id.id)]), cards)
        self.run_autocharges()
        self.assertEqual(self.gateway.posts(), [])
        self.go_to(40)
        cheque._liwan_bounce_cheque(self.today, 'Returned')
        self.env.invalidate_all()
        if close_outward:
            self.assertFalse(self.outward)
            self.assertEqual(self.gateway.posts(), [])
        self.outward = True
        for offset in (40, 41):
            self.go_to(offset)
            self.run_autocharges()
        self.assert_card_untouched(charge)
        self.assertEqual((charge.settlement, subscription.status), (False, 'active'))
        self.assertEqual(subscription.grace_ends_on, self.on_day(46))

    def test_a_bounced_cheque_leaves_the_card_skipped(self):
        self.assert_bounce_leaves_the_card()

    def test_a_cheque_that_bounced_while_the_outward_door_was_closed_leaves_the_card_skipped(self):
        """The charge only waited all that time: it is not made when the door opens."""
        self.assert_bounce_leaves_the_card(close_outward=True)

    def test_a_cheque_beside_an_attempt_that_waits_does_not_end_the_attempt(self):
        _subscription, charge = self.renewal()
        self.gateway.on('POST', '/payments', self.timeout_on_post)
        self.run_autocharges()
        self.cheque_of(self.env['account.move'].browse(charge.invoice_id), dated=45)
        self.go_to(32)
        self.run_autocharges()
        self.assertEqual((charge.autocharge_state, len(self.gateway.posts())), ('pending', 1))
        self.assertEqual(charge.liwan_clock_resumes_on, self.on_day(46))
