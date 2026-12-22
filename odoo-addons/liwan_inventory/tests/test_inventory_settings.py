# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from .common import BRIDGE_KEYS, LiwanInventoryCase
from .stock_support import put_stock, storable_product
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_inventory.models.inventory_settings import LISTED_NEGATIVES

SETTINGS = '/api/v1/inventory/settings'
KEYS = {'negative_stock', 'can_manage', 'revision'}


@tagged('post_install', '-at_install', 'liwan')
class TestInventorySettings(LiwanInventoryCase):

    def patch_settings(self, user, **payload):
        return self.api_as(user, 'PATCH', SETTINGS, payload)

    def assert_invalid(self, response, field):
        self.assertEqual((response.status_code, response.json()['code']), (422, 'invalid'), response.text)
        self.assertEqual(response.json().get('field'), field)

    def go_negative(self, count=1, location=None):
        """``count`` storable products below zero in ``location`` (default: the stock location of the root warehouse)."""
        location = location or self.warehouse.lot_stock_id
        products = [storable_product(self.env, f'Negative {index}') for index in range(count)]
        for product in products:
            put_stock(self.env, product, location, -3)
        return products

    def test_a_reader_and_a_manager_read_the_defaults(self):
        reader = self.api_as(self.reader, 'GET', SETTINGS)
        self.assertEqual(reader.status_code, 200, reader.text)
        own = {key: value for key, value in reader.json().items() if key not in BRIDGE_KEYS}
        self.assertEqual(own, {'negative_stock': 'block', 'can_manage': False, 'revision': 1})
        self.assertEqual(set(reader.json()) - BRIDGE_KEYS, KEYS)
        self.assertTrue(self.api_as(self.manager, 'GET', SETTINGS).json()['can_manage'])

    def test_the_value_is_written_and_the_revision_advances(self):
        revision = 1
        for value in ('allow', 'block', 'allow'):
            with self.subTest(value=value):
                response = self.patch_settings(self.manager, revision=revision, negative_stock=value)
                self.assertEqual(response.status_code, 200, response.text)
                revision += 1
                own = {key: item for key, item in response.json().items() if key not in BRIDGE_KEYS}
                self.assertEqual(own, {'negative_stock': value, 'can_manage': True, 'revision': revision})
                self.assertEqual(self.settings().negative_stock, value)

    def test_invalid_values_are_a_422_on_their_field(self):
        for field, value in (
            ('negative_stock', 'warn'), ('negative_stock', None), ('negative_stock', True), ('negative_stock', 1),
            ('revision', 0), ('revision', '1'), ('revision', True),
        ):
            with self.subTest(field=field, value=value):
                payload = {'revision': 1, 'negative_stock': 'allow'}
                payload[field] = value
                self.assert_invalid(self.patch_settings(self.manager, **payload), field)

    def test_an_unknown_field_is_a_422(self):
        self.assert_invalid(self.patch_settings(self.manager, revision=1, currency='SAR'), 'currency')

    def test_a_missing_revision_or_nothing_to_change_is_a_422(self):
        self.assert_invalid(self.patch_settings(self.manager, negative_stock='allow'), 'revision')
        response = self.patch_settings(self.manager, revision=1)
        self.assertEqual((response.status_code, response.json()['code']), (422, 'invalid'))

    def test_a_stale_revision_is_a_409_and_changes_nothing(self):
        self.assertEqual(self.patch_settings(self.manager, revision=1, negative_stock='allow').status_code, 200)
        stale = self.patch_settings(self.manager, revision=1, negative_stock='block')
        self.assertEqual((stale.status_code, stale.json()['code']), (409, 'conflict'))
        self.assertEqual(self.settings().negative_stock, 'allow')

    def test_a_branch_manager_reads_but_cannot_write(self):
        manager = self.in_branch.manager
        read = self.api_as(manager, 'GET', SETTINGS)
        self.assertEqual(read.status_code, 200, read.text)
        self.assertFalse(read.json()['can_manage'])
        refused = self.patch_settings(manager, revision=1, negative_stock='allow')
        self.assertEqual((refused.status_code, refused.json()['code']), (403, 'forbidden'))
        self.assertEqual(self.settings().negative_stock, 'block')

    def test_the_model_refuses_a_write_of_a_caller_who_may_not_manage(self):
        with self.assertRaises(LiwanAccessRule) as refused:
            self.settings().with_user(self.keeper)._liwan_apply({'negative_stock': 'allow'}, 1)
        self.assertEqual((refused.exception.code, refused.exception.status), ('forbidden', 403))

    def test_block_is_refused_while_a_storable_product_is_negative_and_lists_it(self):
        self.settings().negative_stock = 'allow'
        product, = self.go_negative()
        response = self.patch_settings(self.manager, revision=1, negative_stock='block')
        self.assertEqual((response.status_code, response.json()['code']), (422, 'negative_stock_exists'), response.text)
        self.assertEqual(response.json()['field'], 'negative_stock')
        item, = response.json()['details']['items']
        self.assertEqual(
            item, {
                'product': {'id': product.id, 'name': product.display_name},
                'location': {'id': self.warehouse.lot_stock_id.id, 'name': self.warehouse.lot_stock_id.display_name},
                'quantity': -3,
            },
        )
        self.assertEqual((self.settings().negative_stock, self.settings().revision), ('allow', 1))

    def test_the_refusal_lists_the_first_fifty(self):
        self.settings().negative_stock = 'allow'
        self.go_negative(LISTED_NEGATIVES + 1)
        response = self.patch_settings(self.manager, revision=1, negative_stock='block')
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(len(response.json()['details']['items']), LISTED_NEGATIVES)

    def test_a_negative_that_is_not_storable_or_not_internal_does_not_refuse_block(self):
        self.settings().negative_stock = 'allow'
        untracked, = self.go_negative()
        untracked.is_storable = False
        shipped = storable_product(self.env, 'Shipped goods')
        put_stock(self.env, shipped, self.env.ref('stock.stock_location_customers'), -2)
        response = self.patch_settings(self.manager, revision=1, negative_stock='block')
        self.assertEqual(response.status_code, 200, response.text)

    def test_a_branch_negative_refuses_block_for_a_manager_who_holds_the_settings_capability_there(self):
        self.settings().negative_stock = 'allow'
        self.go_negative(location=self.in_branch.warehouse.lot_stock_id)
        self.join_branch(self.manager, ['inventory.stock.read', 'inventory.settings.manage'], self.branch)
        response = self.patch_settings(self.manager, revision=1, negative_stock='block')
        self.assertEqual((response.status_code, response.json()['code']), (422, 'negative_stock_exists'), response.text)

    def test_a_branch_negative_the_manager_has_no_capability_in_refuses_block_and_is_counted_not_named(self):
        self.settings().negative_stock = 'allow'
        self.go_negative(location=self.in_branch.warehouse.lot_stock_id)
        self.join_branch(self.manager, ['inventory.stock.read'], self.branch)
        response = self.patch_settings(self.manager, revision=1, negative_stock='block')
        self.assertEqual((response.status_code, response.json()['code']), (422, 'negative_stock_exists'), response.text)
        self.assertEqual(response.json()['details'], {'items': [], 'hidden': 1})
        self.assertEqual((self.settings().negative_stock, self.settings().revision), ('allow', 1))

    def test_visible_negatives_are_listed_and_the_hidden_ones_only_counted(self):
        self.settings().negative_stock = 'allow'
        self.go_negative()
        self.go_negative(2, location=self.in_branch.warehouse.lot_stock_id)
        response = self.patch_settings(self.manager, revision=1, negative_stock='block')
        details = response.json()['details']
        self.assertEqual((response.status_code, len(details['items']), details['hidden']), (422, 1, 2), response.text)

    def test_allow_is_free_and_block_over_block_never_looks_at_the_stock(self):
        self.settings().negative_stock = 'allow'
        self.go_negative()
        self.assertEqual(self.patch_settings(self.manager, revision=1, negative_stock='allow').status_code, 200)
        self.settings().negative_stock = 'block'
        self.assertEqual(self.patch_settings(self.manager, revision=2, negative_stock='block').status_code, 200)

    def test_the_hooks_add_only_what_a_bridge_installed_here_adds_and_deliveries_are_off(self):
        settings = self.env['liwan.inventory.settings']
        self.assertLessEqual(set(settings._liwan_patch_parsers()), BRIDGE_KEYS)
        self.assertLessEqual(set(self.settings()._liwan_wire_extras()), BRIDGE_KEYS)
        for values in self.settings()._liwan_preset_extras().values():
            self.assertLessEqual(set(values), BRIDGE_KEYS)
        self.assertFalse(settings._liwan_delivery_pickings_enabled(self.company))

    def test_one_record_serves_the_tenant(self):
        self.assertEqual(self.env['liwan.inventory.settings'].search_count([]), 1)
