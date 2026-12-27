# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""An order with subscription terms is billed by Subscriptions: what Sales has left to invoice follows the terms, and no other
bridge of the lines bills it again."""
from unittest import SkipTest

from odoo.modules.registry import Registry
from odoo.tests import tagged
from odoo.tests.common import get_db_name

from .common import DealCase

INVENTORY_BRIDGE = 'liwan_inventory_sales'


class FiguresCase(DealCase):

    def ordinary(self, template):
        """A confirmed order of three of ``template`` at 100, without terms, as the superuser."""
        order = self.quotation(lines=[self.deal_line(template)], pricelist_id=self.sar_pricelist.id)
        order.action_confirm()
        return order

    def left_to_invoice(self, order):
        """The stored quantity, untaxed amount and invoice status of the one line, its amount, and the order's own figures."""
        self.env.flush_all()
        self.env.invalidate_all()
        line = order.order_line
        return (
            line.qty_to_invoice, line.untaxed_amount_to_invoice, line.amount_to_invoice, order.amount_to_invoice,
            order._liwan_invoice_figures()['to_invoice'], order.invoice_status,
        )


NOTHING = (0.0, 0.0, 0.0, 0.0, 0.0, 'no')
ALL = (3.0, 300.0, 300.0, 300.0, 300.0, 'to invoice')


@tagged('post_install', '-at_install', 'liwan')
class TestBilledElsewhere(FiguresCase):

    def test_setting_and_clearing_the_terms_recomputes_what_is_left_to_invoice(self):
        """On a confirmed order, where stock has something to invoice; no user can change the terms there."""
        order = self.ordinary(self.seats)
        self.assertEqual((self.left_to_invoice(order), order.liwan_billed_elsewhere), (ALL, False))
        order.liwan_subscription_cycle = 'monthly'
        self.assertEqual((self.left_to_invoice(order), order.liwan_billed_elsewhere), (NOTHING, True))
        order.liwan_subscription_cycle = False
        self.assertEqual((self.left_to_invoice(order), order.liwan_billed_elsewhere), (ALL, False))


@tagged('post_install', '-at_install', 'liwan')
class TestGoodsBilledElsewhere(FiguresCase):
    """Goods invoiced on delivery, with deliveries off: ``liwan_inventory_sales`` then bills the ordered quantity, over what
    Sales computed. Neither bridge depends on the other, so the class is skipped where that one is not installed."""

    @classmethod
    def setUpClass(cls):
        if INVENTORY_BRIDGE not in Registry(get_db_name())._init_modules:
            reason = f'{INVENTORY_BRIDGE} is not installed: nothing else computes what is left to invoice'
            raise SkipTest(reason)
        super().setUpClass()
        cls.kit = cls.plan('Kit', 'DEAL-KIT')
        cls.kit.type = 'consu'
        cls.kit.invoice_policy = 'delivery'
        Warehouse = cls.env['stock.warehouse']
        if not Warehouse.search_count([('company_id', '=', cls.company.id)]):
            Warehouse.create({'name': 'Deals', 'code': 'DEAL', 'company_id': cls.company.id})

    def recompute(self, line):
        line._compute_qty_to_invoice()
        line._compute_untaxed_amount_to_invoice()
        line._compute_amount_to_invoice()

    def test_goods_with_terms_have_nothing_left_to_invoice_with_the_inventory_bridge_installed(self):
        self.env['liwan.sales.settings']._liwan_current().delivery_mode = 'none'
        self.assertFalse(self.env['liwan.inventory.settings']._liwan_delivery_pickings_enabled(self.company))
        ordinary = self.ordinary(self.kit)
        deal = self.accepted(self.deal(lines=[self.deal_line(self.kit)]))
        self.opened(deal)
        for order, expected in ((ordinary, ALL), (deal, NOTHING)):
            with self.subTest(terms=order.liwan_subscription_cycle):
                line = order.order_line
                self.assertEqual((line.product_id.type, line.product_id.invoice_policy), ('consu', 'delivery'))
                self.assertEqual((line.state, line.qty_delivered, len(line.move_ids)), ('sale', 0.0, 0))
                self.assertEqual(self.left_to_invoice(order), expected)
                self.recompute(line)
                self.assertEqual(self.left_to_invoice(order), expected)
