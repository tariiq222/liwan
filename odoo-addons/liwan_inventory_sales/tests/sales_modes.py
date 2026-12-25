# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The Sales and Sales-finance suites again under each delivery mode, and the goods flows those suites do not have.

``generate`` makes the test classes of one mode; each mode has a test file of its own (``test_sales_modes_<mode>_<policy>.py``)
that calls it, so the CI shards can run the modes apart. ``test_sales_modes.py`` checks that no mode is left out.

The three modes are the pairs the settings allow: (``none``, ``ordered``) where nothing is delivered, (``picking``, ``ordered``)
where an order is delivered and invoiced as ordered, and (``picking``, ``delivered``) where goods are invoiced as delivered.
Every test class of the two suites that defines a test of its own, but the ones ``EXCLUDED`` names, is generated once per mode.
A class which only inherits its tests from a mixin stays in its own suite. Those suites sell services almost everywhere, so the
rerun proves one thing: the three settings leave the quotation, the confirmation, the payment and the invoicing of a service
sale as they are. It proves nothing about goods. The delivery of goods, how they are billed under each mode and the credit limit
at their delivery are proved by the flows at the end of this file and in the mode files. A generated class keeps the tags of its
source.
"""
import inspect
import unittest
from typing import NamedTuple

from odoo import Command
from odoo.tests import TransactionCase, tagged

from odoo.addons.liwan_api.tests.common import LiwanApiCase
from odoo.addons.liwan_inventory.tests.stock_support import (
    put_stock,
    storable_product,
    validate,
)
from odoo.addons.liwan_sales_finance.tests.common import SalesFinanceCase

MODES = (('none', 'ordered'), ('picking', 'ordered'), ('picking', 'delivered'))
SUITES = ('liwan_sales', 'liwan_sales_finance')
# The source classes the matrix leaves to their own suite, with the reason.
EXCLUDED = {
    'TestInvoiceConcurrency': (
        'It races committed transactions on the billing guard row of an order of one service, which no delivery mode touches; '
        'its own cursors write the settings row this class transaction would hold locked under the mode.'
    ),
    'TestDeliveryHoldRaces': (
        'It races committed transactions on the credit hold of one customer; its own cursors never see the mode, which is written '
        'in this class transaction and not committed, so three reruns would repeat one test.'
    ),
}


class DeliveryMode:
    """Mixin of the generated classes: the tenant's delivery mode, written in the class transaction and rolled back with it.

    It sits under the source class and above the base fixture (``ApiDeliveryMode``, ``PlainDeliveryMode``), so the mode is in
    force before the source class makes its own fixtures.
    """

    delivery_mode = 'none'
    goods_policy = 'ordered'
    suite = None

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if cls.env['ir.module.module']._get(cls.suite).state != 'installed':
            raise unittest.SkipTest(f'{cls.suite} is not installed')
        # Deliveries need Inventory in the tenant's policy. The API fixture has seeded the policy already (this is then a
        # no-op); a source class on the plain fixture has none yet.
        if cls.delivery_mode == 'picking':
            cls.env.ref('liwan_platform.tenant_profile')._liwan_initialize_legacy_policy(
                cls.env['liwan.feature.registry']._liwan_installed_module_ids(),
            )
        settings = cls.env['liwan.sales.settings']._liwan_current()
        settings.write({'delivery_mode': cls.delivery_mode, 'goods_invoice_policy_default': cls.goods_policy})
        cls.env.registry.clear_cache()
        effective = settings._liwan_effective_delivery_mode()
        assert effective == cls.delivery_mode, f'the delivery mode {cls.delivery_mode} is not in force: {effective}'


class ApiDeliveryMode(DeliveryMode, LiwanApiCase):
    """The base of a generated class whose source extends the API fixture."""


class PlainDeliveryMode(DeliveryMode, TransactionCase):
    """The base of a generated class whose source extends stock's test case directly."""


class Generated(NamedTuple):
    addon: str
    source: type
    case: type


def own_tests(source):
    """The test methods a class defines itself: the ones Odoo collects from it."""
    return {name: member for name, member in vars(source).items() if name.startswith('test') and callable(member)}


def source_classes(addon):
    """Every test class of the ``tests`` package of ``addon`` that defines a test."""
    package = __import__(f'odoo.addons.{addon}.tests', fromlist=['tests'])
    return [
        member
        for module_name, module in inspect.getmembers(package, inspect.ismodule) if module_name.startswith('test_')
        for member in vars(module).values()
        if inspect.isclass(member) and member.__module__ == module.__name__
        and issubclass(member, unittest.TestCase) and own_tests(member)
    ]


def case_name(addon, source, mode, policy):
    return f'{source.__name__}_{addon.removeprefix("liwan_")}_{mode}_{policy}'


def make_case(module, name, bases, tests, mode, policy, suite, *tags):
    """A test class of ``tests`` under one mode, for the test file ``module``. Odoo collects from a file only the classes that
    name it as their module, and only the tests a class defines itself, so they are copied in.

    The matrix needs the whole system installed: an at-install class would run while the tenant's entitlement data is still
    loading and read inventory.enabled as absent, so every generated class runs post-install.
    """
    namespace = {**tests, '__module__': module, 'delivery_mode': mode, 'goods_policy': policy, 'suite': suite}
    return tagged('post_install', '-at_install', *tags)(type(name, bases, namespace))


def generate(namespace, mode, policy):
    """Add the test classes of one mode to the ``namespace`` of its test file: each source class under the mode, and the goods
    flows. Returns the former by name."""
    module = namespace['__name__']
    generated = {}
    for addon in SUITES:
        for source in source_classes(addon):
            if source.__name__ in EXCLUDED:
                continue
            base = ApiDeliveryMode if issubclass(source, LiwanApiCase) else PlainDeliveryMode
            name = case_name(addon, source, mode, policy)
            assert name not in generated, f'{name} is generated twice'
            case = make_case(module, name, (source, base), own_tests(source), mode, policy, addon)
            generated[name] = Generated(addon, source, case)
    namespace.update({name: entry.case for name, entry in generated.items()})
    goods = f'TestGoodsFlows_{mode}_{policy}'
    namespace[goods] = make_case(
        module, goods, (GoodsFlows, SalesFinanceCase, ApiDeliveryMode), own_tests(GoodsFlows), mode, policy, 'liwan_sales_finance', 'liwan',
    )
    return generated


class GoodsFlows:
    """The goods flows of a sale, run under each mode: the plain mixin of classes made by ``make_case``, so Odoo collects it
    only through them. ``self.goods`` is invoiced as ordered, or as delivered under the ``delivered`` policy."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.warehouse = cls.env['stock.warehouse'].search([('company_id', '=', cls.fin.id)], limit=1)
        cls.goods = storable_product(cls.env, 'Matrix goods', list_price=100.0, taxes_id=[Command.set(cls.vat.ids)])
        cls.goods.invoice_policy = 'delivery' if cls.goods_policy == 'delivered' else 'order'

    @property
    def delivering(self):
        return self.delivery_mode == 'picking'

    def goods_order(self, quantity=2):
        return self.confirmed(lines=[self.line(self.goods, quantity)])

    def deliver(self, order):
        """Validate every open delivery of ``order`` whole, with the stock it needs put in its source."""
        pickings = order.picking_ids.filtered(lambda picking: picking.state not in ('done', 'cancel'))
        for picking in pickings:
            for move in picking.move_ids:
                put_stock(self.env, move.product_id, picking.location_id, move.product_uom_qty)
            picking.action_assign()
            for move in picking.move_ids:
                move.quantity = move.product_uom_qty
                move.picked = True
            validate(picking)
        order.invalidate_recordset()
        return pickings

    def credit(self, invoice_id):
        response = self.api_as(self.finance_manager, 'POST', f'/api/v1/finance/invoices/{invoice_id}/credit-note', {})
        self.assertIn(response.status_code, (200, 201), response.text)
        return response.json()['id']

    def test_confirming_makes_the_delivery_only_when_deliveries_are_on(self):
        order = self.goods_order()
        self.assertEqual(len(order.picking_ids), 1 if self.delivering else 0)
        self.assertEqual(order.order_line.qty_delivered, 0)
        self.deliver(order)
        self.assertEqual(order.order_line.qty_delivered, 2 if self.delivering else 0)

    def test_the_whole_order_is_invoiced_as_ordered_or_after_its_delivery(self):
        order = self.goods_order()
        if self.goods_policy == 'delivered':
            refused = self.invoice_order(self.biller, order, expect=422)
            self.assertEqual(refused['code'], 'nothing_to_invoice')
            self.deliver(order)
        block = self.invoice_order(self.biller, order)['invoicing']
        invoice = block['invoices'][0]
        self.assertEqual((invoice['kind'], invoice['amount_total'], invoice['state']), ('invoice', order.amount_total, 'draft'))
        self.post_invoice(invoice['id'])
        done = self.shape(self.biller, order)['invoicing']
        self.assertEqual((done['status'], done['amount_invoiced'], done['amount_to_invoice']), ('invoiced', order.amount_total, 0.0))
        self.assertEqual(self.invoice_order(self.biller, order, expect=422)['code'], 'nothing_to_invoice')

    def test_a_down_payment_is_made_before_the_delivery_and_the_final_deducts_it(self):
        order = self.goods_order()
        share = round(order.amount_total * 0.3, 2)
        deposit = self.invoice_order(self.biller, order, {'method': 'percent', 'percent': 30})['invoicing']['invoices'][0]
        self.assertEqual((deposit['kind'], deposit['amount_total']), ('down_payment', share))
        self.post_invoice(deposit['id'])
        if self.goods_policy == 'delivered':
            self.assertEqual(self.invoice_order(self.biller, order, expect=422)['code'], 'nothing_to_invoice')
            self.deliver(order)
        final = self.invoice_order(self.biller, order)['invoicing']['invoices'][0]
        self.assertEqual((final['kind'], final['amount_total']), ('invoice', round(order.amount_total - share, 2)))
        invoice = self.env['account.move'].browse(final['id'])
        self.assertEqual(len(invoice.invoice_line_ids.filtered('is_downpayment')), 1)
        self.post_invoice(final['id'])
        done = self.shape(self.biller, order)['invoicing']
        self.assertEqual((done['amount_invoiced'], done['amount_to_invoice'], done['status']), (order.amount_total, 0.0, 'invoiced'))

    def test_a_credit_note_of_a_goods_invoice_is_credited_and_does_not_open_the_amount_again(self):
        order = self.goods_order()
        if self.goods_policy == 'delivered':
            self.deliver(order)
        invoice = self.invoice_order(self.biller, order)['invoicing']['invoices'][0]
        self.post_invoice(invoice['id'])
        self.post_invoice(self.credit(invoice['id']))
        block = self.shape(self.biller, order)['invoicing']
        self.assertEqual((block['amount_invoiced'], block['amount_credited'], block['amount_to_invoice']), (order.amount_total, order.amount_total, 0.0))
        self.assertEqual([item['kind'] for item in block['invoices']], ['credit_note', 'invoice'])
        self.assertEqual(block['invoices'][1]['amount_residual'], 0.0)
