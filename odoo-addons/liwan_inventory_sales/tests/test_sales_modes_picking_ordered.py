# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The Sales suites and the goods flows when goods are delivered and invoiced as ordered (see ``sales_modes.py``)."""
from .sales_modes import ApiDeliveryMode, GoodsFlows, generate, make_case, own_tests
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_sales_finance.tests.common import SalesFinanceCase
from odoo.addons.liwan_sales_finance.tests.test_credit_limit import (
    _set_company_credit_mode,
)

GENERATED = generate(globals(), 'picking', 'ordered')


class CreditHeldDelivery:
    """The customer's real credit limit at the validation of a real delivery, under (``picking``, ``ordered``)."""

    def test_the_delivery_waits_while_the_customer_is_above_the_limit_without_it(self):
        _set_company_credit_mode(self.env, self.fin, 'off')
        partner = self.party('Held buyer')
        partner.with_company(self.fin).credit_limit = 150.0
        other, order = (self.confirmed(lines=[self.line(self.goods, quantity)], partner_id=partner.id) for quantity in (2, 1))
        self.assertGreater(other.amount_total, 150.0)
        _set_company_credit_mode(self.env, self.fin, 'block')
        picking = order.picking_ids
        with self.assertRaises(LiwanAccessRule) as caught, self.env.cr.savepoint():
            self.deliver(order)
        self.assertEqual((caught.exception.code, caught.exception.status), ('credit_limit_hold', 422))
        self.env.invalidate_all()
        self.assertNotEqual(picking.state, 'done')
        self.assertEqual(order.order_line.qty_delivered, 0)
        partner.with_company(self.fin).credit_limit = 1000.0
        self.deliver(order)
        self.assertEqual((picking.state, order.order_line.qty_delivered), ('done', 1))


TestCreditHeldDelivery_picking_ordered = make_case(
    __name__, 'TestCreditHeldDelivery_picking_ordered', (CreditHeldDelivery, GoodsFlows, SalesFinanceCase, ApiDeliveryMode),
    own_tests(CreditHeldDelivery), 'picking', 'ordered', 'liwan_sales_finance', 'liwan',
)
