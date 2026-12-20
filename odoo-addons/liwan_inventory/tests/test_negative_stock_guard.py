# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The negative-stock guard: ``stock.move._action_done`` refuses a move that leaves a storable product below zero."""
from odoo.tests import tagged

from .common import LiwanInventoryCase
from .stock_support import (
    make_delivery,
    make_picking,
    make_receipt,
    on_hand,
    put_stock,
    storable_product,
    validate,
)
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule


@tagged('post_install', '-at_install', 'liwan')
class TestNegativeStockGuard(LiwanInventoryCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.stock = cls.warehouse.lot_stock_id

    def setUp(self):
        super().setUp()
        self.product = storable_product(self.env, 'Guarded bolt')

    def assert_refused(self, action, product=None, location=None, after=None):
        """``action()`` is refused with ``negative_stock``; returns the refusal. With ``after``, it lists that quant."""
        with self.assertRaises(LiwanAccessRule) as refusal:
            action()
        error = refusal.exception
        self.assertEqual((error.code, error.status), ('negative_stock', 422))
        if after is not None:
            self.assertIn({
                'product': {'id': product.id, 'name': product.display_name},
                'location': {'id': location.id, 'name': location.display_name},
                'quantity_after': after,
            }, error.details['items'])
        return error

    def test_a_delivery_beyond_the_stock_is_refused_under_block(self):
        put_stock(self.env, self.product, self.stock, 5)
        delivery = make_delivery(self.env, self.warehouse, [(self.product, 8)])
        self.assert_refused(lambda: validate(delivery), self.product, self.stock, after=-3)

    def test_a_delivery_beyond_the_stock_is_allowed_under_allow_and_leaves_a_negative_quant(self):
        self.settings().negative_stock = 'allow'
        put_stock(self.env, self.product, self.stock, 5)
        delivery = validate(make_delivery(self.env, self.warehouse, [(self.product, 8)]))
        self.assertEqual(delivery.state, 'done')
        self.assertEqual(on_hand(self.env, self.product, self.stock), -3)

    def test_a_delivery_of_exactly_the_stock_passes(self):
        for quantity in (5, 2.5, 0.01):
            with self.subTest(quantity=quantity):
                product = storable_product(self.env, f'Exact {quantity}')
                put_stock(self.env, product, self.stock, quantity)
                delivery = validate(make_delivery(self.env, self.warehouse, [(product, quantity)]))
                self.assertEqual(delivery.state, 'done')
                self.assertEqual(on_hand(self.env, product, self.stock), 0)

    def test_a_residue_below_the_unit_precision_passes_and_one_above_it_does_not(self):
        put_stock(self.env, self.product, self.stock, 5)
        delivery = validate(make_delivery(self.env, self.warehouse, [(self.product, 5)]))
        for residue, refused in ((-0.004, False), (-0.02, True)):
            with self.subTest(residue=residue):
                self.env.cr.execute(
                    'UPDATE stock_quant SET quantity = %s WHERE product_id = %s AND location_id = %s',
                    [residue, self.product.id, self.stock.id],
                )
                self.env.invalidate_all()
                if refused:
                    self.assert_refused(delivery.move_ids._liwan_refuse_negative_stock, self.product, self.stock, after=residue)
                else:
                    delivery.move_ids._liwan_refuse_negative_stock()

    def test_a_scrap_beyond_the_stock_is_refused(self):
        put_stock(self.env, self.product, self.stock, 2)
        scrap = self.env['stock.scrap'].create({'product_id': self.product.id, 'scrap_qty': 3, 'location_id': self.stock.id})
        self.assert_refused(scrap.do_scrap, self.product, self.stock, after=-1)

    def test_a_scrap_within_the_stock_passes(self):
        put_stock(self.env, self.product, self.stock, 2)
        scrap = self.env['stock.scrap'].create({'product_id': self.product.id, 'scrap_qty': 2, 'location_id': self.stock.id})
        scrap.do_scrap()
        self.assertEqual((scrap.state, on_hand(self.env, self.product, self.stock)), ('done', 0))

    def test_an_internal_transfer_beyond_the_stock_is_refused(self):
        shelf = self.env['stock.location'].create({
            'name': 'Shelf', 'usage': 'internal', 'location_id': self.stock.id, 'company_id': self.company.id,
        })
        put_stock(self.env, self.product, self.stock, 1)
        transfer = make_picking(self.env, self.warehouse.int_type_id, self.stock, shelf, [(self.product, 4)])
        self.assert_refused(lambda: validate(transfer), self.product, self.stock, after=-3)

    def test_an_internal_transfer_within_the_stock_passes(self):
        shelf = self.env['stock.location'].create({
            'name': 'Shelf', 'usage': 'internal', 'location_id': self.stock.id, 'company_id': self.company.id,
        })
        put_stock(self.env, self.product, self.stock, 4)
        validate(make_picking(self.env, self.warehouse.int_type_id, self.stock, shelf, [(self.product, 4)]))
        self.assertEqual((on_hand(self.env, self.product, self.stock), on_hand(self.env, self.product, shelf)), (0, 4))

    def test_a_receipt_is_never_refused_even_into_a_negative_quant(self):
        self.settings().negative_stock = 'allow'
        validate(make_delivery(self.env, self.warehouse, [(self.product, 3)]))
        self.assertEqual(on_hand(self.env, self.product, self.stock), -3)
        self.settings().negative_stock = 'block'
        receipt = validate(make_receipt(self.env, self.warehouse, [(self.product, 1)]))
        self.assertEqual((receipt.state, on_hand(self.env, self.product, self.stock)), ('done', -2))

    def test_an_adjustment_passes_whatever_the_direction(self):
        Quant = self.env['stock.quant'].with_context(inventory_mode=True)
        put_stock(self.env, self.product, self.stock, 10)
        Quant.create({'product_id': self.product.id, 'location_id': self.stock.id, 'inventory_quantity': 4}).action_apply_inventory()
        self.assertEqual(on_hand(self.env, self.product, self.stock), 4)
        Quant.create({'product_id': self.product.id, 'location_id': self.stock.id, 'inventory_quantity': 9}).action_apply_inventory()
        self.assertEqual(on_hand(self.env, self.product, self.stock), 9)

    def test_an_adjustment_lifts_a_negative_quant_to_its_count(self):
        self.settings().negative_stock = 'allow'
        validate(make_delivery(self.env, self.warehouse, [(self.product, 3)]))
        self.settings().negative_stock = 'block'
        quant = self.env['stock.quant'].with_context(inventory_mode=True).create({
            'product_id': self.product.id, 'location_id': self.stock.id, 'inventory_quantity': 0,
        })
        quant.action_apply_inventory()
        self.assertEqual(on_hand(self.env, self.product, self.stock), 0)

    def test_an_inflow_and_an_outflow_of_one_batch_that_cancel_out_pass(self):
        receipt = make_receipt(self.env, self.warehouse, [(self.product, 5)])
        delivery = make_delivery(self.env, self.warehouse, [(self.product, 5)])
        (delivery.move_ids | receipt.move_ids)._action_done()
        self.assertEqual((receipt.move_ids.state, delivery.move_ids.state), ('done', 'done'))
        self.assertEqual(on_hand(self.env, self.product, self.stock), 0)

    def test_the_same_outflow_without_the_inflow_is_refused(self):
        delivery = make_delivery(self.env, self.warehouse, [(self.product, 5)])
        self.assert_refused(delivery.move_ids._action_done, self.product, self.stock, after=-5)

    def test_a_refusal_rolls_the_whole_move_back(self):
        put_stock(self.env, self.product, self.stock, 5)
        delivery = make_delivery(self.env, self.warehouse, [(self.product, 8)])
        self.assert_refused(lambda: validate(delivery))
        self.env.invalidate_all()
        self.assertNotEqual(delivery.state, 'done')
        self.assertNotEqual(delivery.move_ids.state, 'done')
        self.assertEqual(on_hand(self.env, self.product, self.stock), 5)

    def test_a_product_that_does_not_track_inventory_is_unaffected(self):
        loose = self.env['product.product'].create({'name': 'Loose bolt', 'type': 'consu'})
        delivery = validate(make_delivery(self.env, self.warehouse, [(loose, 7)]))
        self.assertEqual(delivery.state, 'done')

    def test_a_refusal_names_every_quant_it_took_below_zero(self):
        other = storable_product(self.env, 'Guarded nut')
        put_stock(self.env, self.product, self.stock, 1)
        put_stock(self.env, other, self.stock, 9)
        delivery = make_delivery(self.env, self.warehouse, [(self.product, 3), (other, 2)])
        error = self.assert_refused(lambda: validate(delivery), self.product, self.stock, after=-2)
        self.assertEqual(len(error.details['items']), 1)

    def test_the_guard_is_per_location(self):
        shelves = [self.env['stock.location'].create({
            'name': name, 'usage': 'internal', 'location_id': self.stock.id, 'company_id': self.company.id,
        }) for name in ('Shelf A', 'Shelf B')]
        put_stock(self.env, self.product, shelves[0], 10)
        delivery = make_picking(
            self.env, self.warehouse.out_type_id, shelves[1], self.env.ref('stock.stock_location_customers'), [(self.product, 1)],
        )
        self.assert_refused(lambda: validate(delivery), self.product, shelves[1], after=-1)

    def test_stock_taken_from_a_parent_location_is_drawn_from_its_children(self):
        shelf = self.env['stock.location'].create({
            'name': 'Shelf', 'usage': 'internal', 'location_id': self.stock.id, 'company_id': self.company.id,
        })
        put_stock(self.env, self.product, shelf, 10)
        validate(make_delivery(self.env, self.warehouse, [(self.product, 4)]))
        self.assertEqual(on_hand(self.env, self.product, shelf), 6)

    def test_a_keeper_validates_within_the_stock_and_is_refused_beyond_it(self):
        put_stock(self.env, self.product, self.stock, 5)
        within = make_delivery(self.env, self.warehouse, [(self.product, 5)])
        self.assertEqual(validate(within.with_user(self.keeper)).state, 'done')
        beyond = make_delivery(self.env, self.warehouse, [(self.product, 1)])
        self.assert_refused(lambda: validate(beyond.with_user(self.keeper)), self.product, self.stock, after=-1)

    def test_the_policy_binds_a_branch_too(self):
        branch_env = self.env(context={**self.env.context, 'allowed_company_ids': [self.branch.id]})
        warehouse = self.in_branch.warehouse
        product = storable_product(branch_env, 'Branch bolt')
        put_stock(branch_env, product, warehouse.lot_stock_id, 2)
        refused = make_delivery(branch_env, warehouse, [(product, 3)])
        self.assert_refused(lambda: validate(refused), product, warehouse.lot_stock_id, after=-1)
        self.settings().negative_stock = 'allow'
        allowed = validate(make_delivery(branch_env, warehouse, [(product, 3)]))
        self.assertEqual((allowed.state, on_hand(branch_env, product, warehouse.lot_stock_id)), ('done', -1))
