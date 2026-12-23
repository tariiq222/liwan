# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The automatic charge of a renewal through the bridge: the payment, recorded on the payment service's own cursor, settles
the charge and moves the coverage exactly once."""
from odoo import fields
from odoo.tests import tagged

from .common import SubscriptionsFinanceCase
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_payments.tests.test_saved_cards import SavedCardCase, payment_for


@tagged('post_install', '-at_install', 'liwan')
class TestAutomaticRenewal(SavedCardCase, SubscriptionsFinanceCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        set_probe_feature(cls, key='payments.enabled', enabled=True)

    def setUp(self):
        super().setUp()
        self.moment = fields.Datetime.now()  # An attempt is stamped by the database clock.

    def renewal(self):
        """An active subscription of a customer with a saved card, whose renewal the run has just invoiced."""
        subscription, first = self.billed()
        self.register_payment(first)
        self.assertEqual((subscription.status, subscription.charge_ids.autocharge_state), ('active', False))
        self.save_card(partner=subscription.partner_id)
        self.today = subscription.renewal_date
        self.run_billing()
        charge = subscription.charge_ids[-1]
        self.assertEqual((charge.settlement, charge.autocharge_state), (False, 'due'))
        return subscription, charge

    def run_autocharges(self):
        self.env.flush_all()
        self.env['liwan.subscription.charge']._liwan_run_autocharges()
        self.env.invalidate_all()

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
        self.assertEqual(subscription._liwan_refund_allowed(), {'allowed': True, 'reason': 'payment_on_ended'})
