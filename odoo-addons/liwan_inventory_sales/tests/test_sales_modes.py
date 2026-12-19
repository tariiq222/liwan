# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The Sales and Sales-finance suites again under each delivery mode, and the goods flows those suites do not have.

The three modes are the pairs the settings allow: (``none``, ``ordered``) where nothing is delivered, (``picking``, ``ordered``)
where an order is delivered and invoiced as ordered, and (``picking``, ``delivered``) where goods are invoiced as delivered.
Every test class of the two suites is generated once per mode, so a Sales behaviour that only holds with the bridge off, or
only with it on, fails here under the mode that breaks it. A generated class keeps the tags of its source.
"""
import inspect
import unittest

from odoo import SUPERUSER_ID, Command, api
from odoo.modules.registry import Registry
from odoo.tests import TransactionCase, tagged
from odoo.tests.common import get_db_name

from odoo.addons.liwan_inventory.tests.stock_support import (
    put_stock,
    storable_product,
    validate,
)
from odoo.addons.liwan_sales_finance.tests.common import SalesFinanceCase
from odoo.addons.liwan_sales_finance.tests.test_gateway_billing import (
    GatewayBillingCase,
)

FEATURE = 'inventory.enabled'
MODES = (('none', 'ordered'), ('picking', 'ordered'), ('picking', 'delivered'))
SUITES = ('liwan_sales', 'liwan_sales_finance')


def _installed(addon):
    with Registry(get_db_name()).cursor() as cr:
        cr.execute("SELECT 1 FROM ir_module_module WHERE name = %s AND state = 'installed'", [addon])
        return bool(cr.fetchone())


class DeliveryMode:
    """Mixin of a generated class: the delivery mode is committed before the source class makes its fixtures.

    The write goes through a cursor of its own and commits, because suites that fix their data through a second cursor
    (the invoice-concurrency race) would otherwise block forever on the row the mode write holds; the committed write
    names no test fixture, so nothing a class rolls back depends on it is lost.
    """

    delivery_mode = 'none'
    goods_policy = 'ordered'
    suite = None

    @classmethod
    def setUpClass(cls):
        if cls.suite and not _installed(cls.suite):
            raise unittest.SkipTest(f'{cls.suite} is not installed')
        with Registry(get_db_name()).cursor() as mode_cursor:
            mode = api.Environment(mode_cursor, SUPERUSER_ID, {})
            mode['liwan.sales.settings']._liwan_current().write({
                'delivery_mode': cls.delivery_mode, 'goods_invoice_policy_default': cls.goods_policy,
            })
        super().setUpClass()
        cls.env.registry.clear_cache()
        if hasattr(cls, 'free_item') and not cls.free_item.exists():
            raise AssertionError(f'{cls.__name__}: the fixture product {cls.free_item.id} is gone right after setUpClass')
        # The mode needs Inventory in the tenant's policy. A source class that does not extend the API fixture (the
        # access-composition, tenant-export, stock entry points and invoice-concurrency classes) never seeds the
        # policy, so the class seeds it the way that fixture does (the write rolls back with the class).
        if cls.delivery_mode == 'picking' and not cls.env['liwan.entitlement.service']._liwan_feature_included(FEATURE):
            cls.env.ref('liwan_platform.tenant_profile')._liwan_initialize_legacy_policy(
                cls.env['liwan.feature.registry']._liwan_installed_module_ids(),
            )
            cls.env.registry.clear_cache()
        effective = cls.env['liwan.sales.settings']._liwan_current()._liwan_effective_delivery_mode()
        assert effective == cls.delivery_mode, f'the delivery mode {cls.delivery_mode} is not in force: {effective}'


def _own_tests(source):
    """The test methods a class defines itself: the ones Odoo collects from it."""
    return {name: member for name, member in vars(source).items() if name.startswith('test') and callable(member)}


def _source_classes(addon):
    """Every test class of the ``tests`` package of ``addon`` that defines a test, as ``(module name, class)``."""
    package = __import__(f'odoo.addons.{addon}.tests', fromlist=['tests'])
    found = []
    for module_name, module in inspect.getmembers(package, inspect.ismodule):
        if not module_name.startswith('test_'):
            continue
        for member in vars(module).values():
            if inspect.isclass(member) and member.__module__ == module.__name__ and issubclass(member, unittest.TestCase) and _own_tests(member):
                found.append((module_name, member))
    return found


def _generate(addon, source, mode, policy):
    name = f'{source.__name__}_{addon.removeprefix("liwan_")}_{mode}_{policy}'
    namespace = {**_own_tests(source), '__module__': __name__, 'delivery_mode': mode, 'goods_policy': policy, 'suite': addon}
    case = type(name, (DeliveryMode, source), namespace)
    # The matrix needs the whole system installed: an at-install source class would run while the tenant's entitlement
    # data is still loading and read inventory.enabled as absent, so every generated class runs post-install.
    return tagged('post_install', '-at_install')(case)


GENERATED = {}
for _addon in SUITES:
    for _module_name, _source in _source_classes(_addon):
        for _mode, _policy in MODES:
            _case = _generate(_addon, _source, _mode, _policy)
            assert _case.__name__ not in GENERATED, f'{_case.__name__} is generated twice'
            GENERATED[_case.__name__] = (_addon, _source, _case)
            globals()[_case.__name__] = _case


@tagged('post_install', '-at_install', 'liwan')
class TestEverySuiteTestRunsUnderEveryMode(TransactionCase):
    """The harness must not skip silently: each source class is generated under each mode and carries its tests."""

    def test_each_suite_has_test_classes_and_each_is_generated_once_per_mode(self):
        for addon in SUITES:
            with self.subTest(addon=addon):
                sources = _source_classes(addon)
                self.assertTrue(sources, f'{addon} has no test class to run under the modes')
                for _module_name, source in sources:
                    for mode, policy in MODES:
                        case = GENERATED[f'{source.__name__}_{addon.removeprefix("liwan_")}_{mode}_{policy}'][2]
                        self.assertEqual((case.delivery_mode, case.goods_policy), (mode, policy))

    def test_each_generated_class_inherits_every_test_of_its_source(self):
        total = 0
        for name, (_addon, source, case) in GENERATED.items():
            with self.subTest(case=name):
                inherited = sorted(_own_tests(source))
                self.assertTrue(inherited, 'a class without a test runs nothing')
                self.assertEqual(sorted(_own_tests(case)), inherited)
                self.assertEqual(sorted(unittest.TestLoader().getTestCaseNames(case)), sorted(set(inherited) | set(unittest.TestLoader().getTestCaseNames(source))))
                total += len(inherited)
        self.assertGreater(total, 0)
        self.assertEqual(total % len(MODES), 0)


class GoodsFlows:
    """The goods flows of a sale, run under each mode: the plain mixin of the generated classes below, so Odoo collects it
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


def _flows_class(mode, policy):
    name = f'TestGoodsFlows_{mode}_{policy}'
    namespace = {**_own_tests(GoodsFlows), '__module__': __name__, 'delivery_mode': mode, 'goods_policy': policy, 'suite': 'liwan_sales_finance'}
    return tagged('post_install', '-at_install', 'liwan')(type(name, (DeliveryMode, GoodsFlows, SalesFinanceCase), namespace))


for _mode, _policy in MODES:
    _flows = _flows_class(_mode, _policy)
    globals()[_flows.__name__] = _flows


class PrepaidTradingOrder:
    """A trading order paid in full at the gateway before anything is delivered, under (``picking``, ``delivered``)."""

    def test_the_payment_waits_for_the_delivery_and_settles_the_invoice_staff_make_after_it(self):
        order = self.make_order(self.biller, self.fin, lines=[self.line(self.goods, 1)])
        order.partner_id.email = 'prepaid_buyer@example.test'
        order.write({'require_payment': True, 'prepayment_percent': 1.0})
        self.set_answer('none', False)
        self.assertEqual(self.send_via_api(self.biller, order.id)['state'], 'sent')
        order.invalidate_recordset()
        transaction = self.start_checkout(order)
        self.confirm(order)
        self.assertEqual(len(order.picking_ids), 1)
        transaction = self.settle(order.amount_total, transaction.reference)
        self.assertEqual(transaction.state, 'done')
        # Nothing is delivered, so nothing is billable yet: the money is a payment that no invoice holds.
        waiting = self.shape(self.biller, order)['invoicing']
        self.assertEqual((waiting['invoices'], waiting['amount_invoiced'], waiting['amount_paid']), ([], 0.0, 0.0))
        payment = self.env['account.payment'].search([('payment_transaction_id', '=', transaction.id)])
        self.assertEqual((payment.amount, payment.reconciled_invoice_ids.ids), (order.amount_total, []))
        self.deliver(order)
        invoice = self.invoice_order(self.biller, order)['invoicing']['invoices'][0]
        self.assertEqual((invoice['kind'], invoice['amount_total']), ('invoice', order.amount_total))
        self.post_invoice(invoice['id'])
        done = self.shape(self.biller, order)['invoicing']
        self.assertEqual((done['status'], done['amount_invoiced'], done['amount_to_invoice']), ('invoiced', order.amount_total, 0.0))


def _prepaid_class():
    name = 'TestPrepaidTradingOrder_picking_delivered'
    namespace = {
        **_own_tests(PrepaidTradingOrder), '__module__': __name__,
        'delivery_mode': 'picking', 'goods_policy': 'delivered', 'suite': 'liwan_sales_finance',
    }
    bases = (DeliveryMode, PrepaidTradingOrder, GoodsFlows, GatewayBillingCase)
    return tagged('post_install', '-at_install', 'liwan')(type(name, bases, namespace))


_prepaid = _prepaid_class()
globals()[_prepaid.__name__] = _prepaid
