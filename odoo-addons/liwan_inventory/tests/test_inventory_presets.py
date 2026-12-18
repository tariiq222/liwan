# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Sector presets: structured values, readable through the API, applied through the ordinary settings write."""
from odoo.tests import tagged

from .common import LiwanInventoryCase
from .stock_support import put_stock, storable_product
from odoo.addons.liwan_inventory.models.inventory_presets import SECTOR_PRESETS

PRESETS = '/api/v1/inventory/settings/presets'
SETTINGS = '/api/v1/inventory/settings'
SECTORS = ['services', 'trading', 'contracting', 'import_distribution']
VALUES = {'services': 'block', 'trading': 'block', 'contracting': 'allow', 'import_distribution': 'block'}


@tagged('post_install', '-at_install', 'liwan')
class TestInventoryPresets(LiwanInventoryCase):

    def presets(self, user=None, expect=200):
        response = self.api_as(user or self.manager, 'GET', PRESETS)
        self.assertEqual(response.status_code, expect, response.text)
        return response.json()

    def preset(self, key):
        return next(item for item in self.presets()['items'] if item['key'] == key)

    def apply(self, key, expect=200):
        """Apply a preset the way the page does: its values with the revision of the settings just read."""
        settings = self.api_as(self.manager, 'GET', SETTINGS).json()
        body = {**self.preset(key)['values'], 'revision': settings['revision']}
        response = self.api_as(self.manager, 'PATCH', SETTINGS, body)
        self.assertEqual(response.status_code, expect, response.text)
        return response.json()

    def test_the_presets_are_the_four_sectors_with_structured_values(self):
        body = self.presets()
        self.assertEqual((body['total'], [item['key'] for item in body['items']]), (4, SECTORS))
        for item in body['items']:
            with self.subTest(preset=item['key']):
                self.assertEqual(set(item), {'key', 'values', 'matches'})
                self.assertEqual(item['values'], {'negative_stock': VALUES[item['key']]})
        self.assertEqual(set(SECTOR_PRESETS), set(SECTORS))

    def test_matches_follows_the_settings(self):
        self.assertEqual({item['key']: item['matches'] for item in self.presets()['items']}, {
            'services': True, 'trading': True, 'contracting': False, 'import_distribution': True,
        })
        self.apply('contracting')
        self.assertEqual({item['key']: item['matches'] for item in self.presets()['items']}, {
            'services': False, 'trading': False, 'contracting': True, 'import_distribution': False,
        })

    def test_each_preset_applies_through_the_ordinary_settings_write(self):
        for key in ('contracting', 'trading', 'contracting', 'services'):
            with self.subTest(preset=key):
                before = self.api_as(self.manager, 'GET', SETTINGS).json()
                applied = self.apply(key)
                self.assertEqual(applied['revision'], before['revision'] + 1)
                self.assertEqual(applied['negative_stock'], VALUES[key])
                self.assertTrue(self.preset(key)['matches'])

    def test_a_preset_that_blocks_is_refused_while_a_negative_exists(self):
        self.apply('contracting')
        product = storable_product(self.env, 'Negative by preset')
        put_stock(self.env, product, self.warehouse.lot_stock_id, -1)
        response = self.apply('trading', expect=422)
        self.assertEqual(response['code'], 'negative_stock_exists')
        self.assertEqual(self.settings().negative_stock, 'allow')

    def test_a_keeper_does_not_read_the_presets(self):
        response = self.api_as(self.keeper, 'GET', PRESETS)
        self.assertEqual((response.status_code, response.json()['code']), (403, 'forbidden'))
