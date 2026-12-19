# Part of Odoo. See LICENSE file for full copyright and licensing details.
from unittest import SkipTest

from odoo import Command
from odoo.modules.registry import Registry
from odoo.tests.common import get_db_name

from .common import InventorySalesCase
from odoo.addons.liwan_inventory.tests.stock_support import put_stock
from odoo.addons.liwan_sales_finance.tests.common import SalesFinanceCase


class FinanceDeliveryCase(InventorySalesCase, SalesFinanceCase):
    """Deliveries of real orders billed through the Sales invoice route: untaxed goods at 10 each, sold by ``self.biller``.

    The bridge depends on no accounting addon, so the class is skipped where one of ``needs`` is not installed.
    """

    needs = ('liwan_sales_finance',)

    @classmethod
    def setUpClass(cls):
        missing = [addon for addon in cls.needs if addon not in Registry(get_db_name())._init_modules]
        if missing:
            reason = f'{", ".join(missing)} is not installed: the bridge alone has no books to post to'
            raise SkipTest(reason)
        super().setUpClass()
        cls.goods.taxes_id = [Command.clear()]

    def sale(self, quantity=10.0, **values):
        """A confirmed order of ``quantity`` goods at 10 each."""
        return self.confirmed(lines=[self.line(self.goods, quantity, price=10.0)], **values)

    def deliver_quantity(self, order, quantity, close=False):
        """Validate ``quantity`` of the open delivery of ``order``; the rest waits in a backorder, or is dropped with ``close``."""
        [picking] = order.picking_ids.filtered(lambda found: found.state not in ('done', 'cancel'))
        [move] = picking.move_ids
        put_stock(self.env, move.product_id, picking.location_id, quantity)
        picking.action_assign()
        move.quantity = quantity
        move.picked = True
        closing = {'picking_ids_not_to_backorder': picking.ids} if close else {}
        picking.with_context(skip_backorder=True, **closing).button_validate()
        self.assertEqual(picking.state, 'done')
        order.invalidate_recordset()
        return picking

    def bill(self, order):
        """The draft invoice of the whole order, made by its seller."""
        block = self.invoice_order(self.biller, order)['invoicing']
        order.invalidate_recordset()
        return self.env['account.move'].browse(block['invoices'][0]['id'])
