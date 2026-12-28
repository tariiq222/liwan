# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The two delivery settings the bridge adds to the Sales settings: who writes them, what they accept, how they pair."""
from odoo.tests import tagged

from .common import DELIVERY_KEYS, PRESETS, InventorySalesCase


@tagged('post_install', '-at_install', 'liwan')
class TestDeliverySettings(InventorySalesCase):

    def refused(self, user, status, code, field=None, **payload):
        response = self.api_as(user, 'PATCH', '/api/v1/sales/settings', {'revision': self.settings().revision, **payload})
        self.assertEqual((response.status_code, response.json()['code'], response.json().get('field')), (status, code, field), response.text)
        return response.json()

    def test_the_defaults_are_no_delivery_and_invoicing_what_was_ordered(self):
        for user in (self.owner, self.agent):
            with self.subTest(user=user.login):
                body = self.read(user)
                self.assertEqual((body['delivery_mode'], body['goods_invoice_policy_default']), ('none', 'ordered'))

    def test_the_owner_writes_both_and_the_revision_advances(self):
        revision = self.settings().revision
        body = self.patch_settings(self.owner, delivery_mode='picking', goods_invoice_policy_default='delivered')
        self.assertEqual((body['delivery_mode'], body['goods_invoice_policy_default'], body['revision']), ('picking', 'delivered', revision + 1))
        self.assertEqual(self.settings().delivery_mode, 'picking')
        body = self.patch_settings(self.owner, goods_invoice_policy_default='ordered')
        self.assertEqual((body['delivery_mode'], body['goods_invoice_policy_default']), ('picking', 'ordered'))

    def test_an_unlisted_value_is_a_422_on_its_field(self):
        cases = [('delivery_mode', value) for value in ('ship', None, True, [], {})]
        cases += [('goods_invoice_policy_default', value) for value in ('order', [], {})]
        for field, value in cases:
            with self.subTest(field=field, value=value):
                self.refused(self.owner, 422, 'invalid', field, **{field: value})
        self.assertEqual(self.settings().delivery_mode, 'none')

    def test_the_sales_right_alone_is_refused_and_so_is_the_inventory_right_alone(self):
        self.refused(self.manager, 403, 'forbidden', None, delivery_mode='picking')
        self.refused(self.manager, 403, 'forbidden', None, goods_invoice_policy_default='delivered')
        self.refused(self.stock_manager, 403, 'forbidden', None, delivery_mode='picking')
        self.assertEqual(self.settings().delivery_mode, 'none')
        # Other keys stay with the Sales manager.
        self.assertEqual(self.patch_settings(self.manager, validity_days=31)['validity_days'], 31)

    def test_the_branch_holder_of_both_rights_only_reads_them(self):
        self.assertFalse(self.read(self.branch_owner)['can_manage'])
        self.refused(self.branch_owner, 403, 'forbidden', None, delivery_mode='picking')
        self.assertTrue(self.read(self.owner)['can_manage'])
        self.assertFalse(self.read(self.branch_owner)['can_manage_delivery'])
        self.assertTrue(self.read(self.owner)['can_manage_delivery'])
        self.assertFalse(self.read(self.manager)['can_manage_delivery'])

    def test_a_stale_revision_is_a_409_and_changes_nothing(self):
        response = self.api_as(self.owner, 'PATCH', '/api/v1/sales/settings', {'revision': 99, 'delivery_mode': 'picking', 'goods_invoice_policy_default': 'delivered'})
        self.assertEqual((response.status_code, response.json()['code']), (409, 'conflict'), response.text)
        self.assertEqual(self.settings().delivery_mode, 'none')
        # A refusal of the pair does not hide the 409 either.
        stale = self.api_as(self.owner, 'PATCH', '/api/v1/sales/settings', {'revision': 99, 'goods_invoice_policy_default': 'delivered'})
        self.assertEqual((stale.status_code, stale.json()['code']), (409, 'conflict'), stale.text)

    def test_deliveries_off_with_invoicing_on_delivery_is_a_422_and_writes_nothing(self):
        revision = self.settings().revision
        body = self.refused(self.owner, 422, 'invalid', 'goods_invoice_policy_default', goods_invoice_policy_default='delivered')
        self.assertEqual(body['details'], {'delivery_mode': 'none', 'goods_invoice_policy_default': 'delivered'})
        self.refused(self.owner, 422, 'invalid', 'goods_invoice_policy_default', delivery_mode='none', goods_invoice_policy_default='delivered')
        self.set_delivery('picking')
        self.refused(self.owner, 422, 'invalid', 'goods_invoice_policy_default', delivery_mode='none')
        self.assertEqual((self.settings().delivery_mode, self.settings().goods_invoice_policy_default), ('picking', 'delivered'))
        self.assertEqual(self.settings().revision, revision)

    def test_a_pair_in_one_write_is_judged_together(self):
        self.patch_settings(self.owner, delivery_mode='picking', goods_invoice_policy_default='delivered')
        body = self.patch_settings(self.owner, delivery_mode='none', goods_invoice_policy_default='ordered')
        self.assertEqual((body['delivery_mode'], body['goods_invoice_policy_default']), ('none', 'ordered'))
        body = self.patch_settings(self.owner, delivery_mode='picking', goods_invoice_policy_default='delivered')
        self.assertEqual((body['delivery_mode'], body['goods_invoice_policy_default']), ('picking', 'delivered'))

    def test_without_inventory_the_keys_are_hidden_and_refused_and_the_effective_mode_is_none(self):
        self.set_delivery('picking')
        self.feature('inventory.enabled', False)
        self.assertFalse(DELIVERY_KEYS & set(self.read(self.owner)))
        self.refused(self.owner, 403, 'feature_not_included', None, goods_invoice_policy_default='ordered')
        self.assertEqual(self.settings()._liwan_effective_delivery_mode(), 'none')
        self.assertEqual(self.settings().delivery_mode, 'picking')
        self.feature('inventory.enabled', True)
        self.assertEqual(self.settings()._liwan_effective_delivery_mode(), 'picking')
        self.assertLessEqual(DELIVERY_KEYS, set(self.read(self.owner)))

    def test_a_retained_feature_keeps_the_keys_readable_and_still_refuses_the_write(self):
        self.feature('inventory.enabled', False, retained=True)
        body = self.read(self.owner)
        self.assertLessEqual(DELIVERY_KEYS, set(body))
        self.assertFalse(body['can_manage_delivery'])
        self.refused(self.owner, 403, 'feature_not_included', None, delivery_mode='picking')
        self.assertEqual(self.settings()._liwan_effective_delivery_mode(), 'none')

    def test_the_sector_presets_carry_the_delivery_choice_of_their_selling(self):
        items = {item['key']: item for item in self.api_as(self.owner, 'GET', PRESETS).json()['items']}
        expected = {
            'services': ('none', 'ordered'), 'trading': ('picking', 'delivered'),
            'contracting': ('none', 'ordered'), 'import_distribution': ('picking', 'delivered'),
        }
        self.assertEqual(list(items), list(expected))
        for sector, pair in expected.items():
            with self.subTest(sector=sector):
                values = items[sector]['values']
                self.assertEqual((values['delivery_mode'], values['goods_invoice_policy_default']), pair)

    def test_a_preset_switches_the_pair_atomically(self):
        def apply(sector):
            items = self.api_as(self.owner, 'GET', PRESETS).json()['items']
            values = next(item['values'] for item in items if item['key'] == sector)
            return self.patch_settings(self.owner, **values)
        body = apply('trading')
        self.assertEqual((body['delivery_mode'], body['goods_invoice_policy_default']), ('picking', 'delivered'))
        body = apply('services')
        self.assertEqual((body['delivery_mode'], body['goods_invoice_policy_default']), ('none', 'ordered'))
        body = apply('import_distribution')
        self.assertEqual((body['delivery_mode'], body['goods_invoice_policy_default']), ('picking', 'delivered'))
        matching = [item['key'] for item in self.api_as(self.owner, 'GET', PRESETS).json()['items'] if item['matches']]
        self.assertEqual(matching, ['trading', 'import_distribution'])

    def test_a_tenant_without_inventory_sees_no_delivery_key_in_any_preset(self):
        self.feature('inventory.enabled', False)
        for item in self.api_as(self.owner, 'GET', PRESETS).json()['items']:
            self.assertFalse(DELIVERY_KEYS & set(item['values']), item['key'])
