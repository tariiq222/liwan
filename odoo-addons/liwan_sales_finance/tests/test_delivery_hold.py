# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""CL1 at delivery (D-I4-4): block mode holds the delivery of an order whose customer is already above the limit without it."""
from odoo.tests import tagged

from .common import SalesFinanceCase
from .test_credit_limit import _set_company_credit_mode
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_finance.models.credit_limit import credit_verdict


@tagged('post_install', '-at_install', 'liwan')
class TestDeliveryHold(SalesFinanceCase):

    def confirmed(self, partner, price):
        """A confirmed staff order of ``partner`` for ``price`` (credit mode off while confirming, as a delivery follows it)."""
        _set_company_credit_mode(self.env, self.fin, 'off')
        order = self.make_order(None, self.fin, lines=[self.line(self.free_item, 1.0, price=price)], partner_id=partner.id)
        order.action_confirm()
        self.assertEqual(order.state, 'sale')
        self.assertGreater(order.amount_to_invoice, 0)
        return order

    def customer_at(self, limit, name='Hold customer'):
        partner = self.party(name)
        partner.with_company(self.fin).write({'credit_limit': limit})
        return partner

    def assertHeld(self, order, user=None):
        with self.assertRaises(LiwanAccessRule) as caught:
            (order.with_user(user) if user else order)._liwan_delivery_hold()
        error = caught.exception
        self.assertEqual((error.code, error.status), ('credit_limit_hold', 422))
        for secret in ('50', '100', '20', order.partner_id.name):
            self.assertNotIn(secret, str(error.message))

    def test_block_mode_holds_the_delivery_when_the_others_already_pass_the_limit(self):
        partner = self.customer_at(50.0)
        self.confirmed(partner, 100.0)
        mine = self.confirmed(partner, 20.0)
        _set_company_credit_mode(self.env, self.fin, 'block', default_limit=0.0)
        self.assertHeld(mine)
        self.assertEqual(credit_verdict(mine, operation='deliver'), 'block')

    def test_the_order_itself_is_left_out_of_its_own_exposure(self):
        partner = self.customer_at(50.0)
        alone = self.confirmed(partner, 100.0)
        _set_company_credit_mode(self.env, self.fin, 'block', default_limit=0.0)
        self.assertIsNone(alone._liwan_delivery_hold())
        self.assertEqual(credit_verdict(alone, operation='deliver'), 'allow')

    def test_equality_after_leaving_the_order_out_is_allowed(self):
        partner = self.customer_at(100.0)
        self.confirmed(partner, 100.0)
        mine = self.confirmed(partner, 500.0)
        _set_company_credit_mode(self.env, self.fin, 'block', default_limit=0.0)
        self.assertIsNone(mine._liwan_delivery_hold())

    def test_under_the_limit_the_delivery_passes(self):
        partner = self.customer_at(1000.0)
        self.confirmed(partner, 100.0)
        mine = self.confirmed(partner, 20.0)
        _set_company_credit_mode(self.env, self.fin, 'block', default_limit=0.0)
        self.assertIsNone(mine._liwan_delivery_hold())

    def test_warn_and_off_modes_never_hold_a_delivery(self):
        partner = self.customer_at(50.0)
        self.confirmed(partner, 100.0)
        mine = self.confirmed(partner, 20.0)
        for mode in ('warn', 'off'):
            with self.subTest(mode=mode):
                _set_company_credit_mode(self.env, self.fin, mode, default_limit=0.0)
                self.assertIsNone(mine._liwan_delivery_hold())
                self.assertEqual(credit_verdict(mine, operation='deliver'), 'allow')

    def test_a_customer_without_a_ceiling_is_never_held(self):
        partner = self.customer_at(0.0)
        self.confirmed(partner, 100000.0)
        mine = self.confirmed(partner, 20.0)
        _set_company_credit_mode(self.env, self.fin, 'block', default_limit=0.0)
        self.assertIsNone(mine._liwan_delivery_hold())

    def test_a_draft_order_is_not_judged_here(self):
        partner = self.customer_at(50.0)
        self.confirmed(partner, 100.0)
        draft = self.make_order(None, self.fin, lines=[self.line(self.free_item, 1.0, price=20.0)], partner_id=partner.id)
        _set_company_credit_mode(self.env, self.fin, 'block', default_limit=0.0)
        self.assertEqual(credit_verdict(draft, operation='deliver'), 'allow')
        self.assertIsNone(draft._liwan_delivery_hold())

    def test_without_the_finance_feature_nothing_holds(self):
        partner = self.customer_at(50.0)
        self.confirmed(partner, 100.0)
        mine = self.confirmed(partner, 20.0)
        _set_company_credit_mode(self.env, self.fin, 'block', default_limit=0.0)
        set_probe_feature(self, 'finance.enabled', False)
        try:
            self.assertIsNone(mine._liwan_delivery_hold())
        finally:
            set_probe_feature(self, 'finance.enabled', True)

    def test_a_keeper_without_sales_or_finance_rights_is_held_with_the_same_refusal(self):
        partner = self.customer_at(50.0)
        self.confirmed(partner, 100.0)
        mine = self.confirmed(partner, 20.0)
        _set_company_credit_mode(self.env, self.fin, 'block', default_limit=0.0)
        keeper = self.custom_user('delivery_keeper', [], company=self.fin)
        self.assertHeld(mine, keeper)

    def test_a_cancelled_exposure_no_longer_holds(self):
        partner = self.customer_at(50.0)
        other = self.confirmed(partner, 100.0)
        mine = self.confirmed(partner, 20.0)
        _set_company_credit_mode(self.env, self.fin, 'block', default_limit=0.0)
        self.assertHeld(mine)
        other._action_cancel()
        self.assertIsNone(mine._liwan_delivery_hold())
