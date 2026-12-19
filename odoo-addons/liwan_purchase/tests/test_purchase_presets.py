# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Sector presets: structured values, readable through the API, applied through the ordinary settings write."""
import os
from unittest.mock import patch

from odoo.tests import tagged

from .common import LiwanPurchaseCase
from odoo.addons.liwan_api.tests.common import FIXTURE_DIR_ENV
from odoo.addons.liwan_purchase.models.purchase_presets import SECTOR_PRESETS
from odoo.addons.liwan_purchase.serializers import settings as serializers

PRESETS = '/api/v1/purchase/settings/presets'
SETTINGS = '/api/v1/purchase/settings'
SECTORS = ['services', 'trading', 'contracting', 'import_distribution']


@tagged('post_install', '-at_install', 'liwan')
class TestPurchasePresets(LiwanPurchaseCase):

    def presets(self, user=None):
        response = self.api_as(user or self.manager, 'GET', PRESETS)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_the_four_sectors_exist_as_data_and_never_set_the_approval_policy(self):
        self.assertEqual(list(SECTOR_PRESETS), SECTORS)
        for key, values in SECTOR_PRESETS.items():
            with self.subTest(preset=key):
                self.assertFalse({'order_approval', 'order_threshold'} & set(values))

    def test_the_list_is_empty_while_the_receipt_mode_is_not_a_choice(self):
        self.assertEqual(self.presets(), {'items': [], 'total': 0})

    def test_a_receipt_mode_with_a_second_value_lists_the_presets_that_name_it(self):
        self.patch(
            serializers, '_choices', lambda settings, key: ['manual', 'stock'] if key == 'receipt_mode' else None,
        )
        body = serializers.dump_presets(self.settings())
        self.assertEqual({item['key']: item['values'] for item in body['items']}, {
            'services': {'receipt_mode': 'manual'}, 'trading': {'receipt_mode': 'stock'},
            'contracting': {'receipt_mode': 'manual'}, 'import_distribution': {'receipt_mode': 'stock'},
        })
        self.assertEqual({item['key']: item['matches'] for item in body['items']}, {
            'services': True, 'trading': False, 'contracting': True, 'import_distribution': False,
        })

    def test_an_extra_key_of_a_bridge_makes_the_presets_that_name_it_appear(self):
        settings_model = type(self.env['liwan.purchase.settings'])
        self.patch(settings_model, '_liwan_wire_extras', lambda settings: {'match_policy': 'off'})
        self.patch(settings_model, '_liwan_preset_extras', lambda settings: {'trading': {'match_policy': 'three_way'}})
        # A bridge's keys are a test double here and not part of the P1 wire: keep this staged response out of the
        # recorded contract fixtures, whose shape must stay the real one.
        with patch.dict(os.environ, {FIXTURE_DIR_ENV: ''}):
            body = self.presets()
        item, = body['items']
        self.assertEqual((body['total'], item['key'], item['values'], item['matches']), (1, 'trading', {'match_policy': 'three_way'}, False))

    def test_a_reader_and_a_buyer_do_not_read_the_presets(self):
        for user in (self.reader, self.buyer, self.receiver, self.approver):
            with self.subTest(user=user.login):
                response = self.api_as(user, 'GET', PRESETS)
                self.assertEqual((response.status_code, response.json()['code']), (403, 'forbidden'))
