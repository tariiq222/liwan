# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The valuation keys need two capabilities (one of Inventory, one of Finance), in the working and in the root company."""
from odoo.tests import tagged

from .common import EXTRA_KEYS, MODES, SETTINGS, InventoryFinanceCase
from odoo.addons.liwan_api.tests.common import set_probe_feature


@tagged('post_install', '-at_install', 'liwan')
class TestValuationAccess(InventoryFinanceCase):

    def assert_refused(self, response, status, code):
        self.assertEqual((response.status_code, response.json()['code']), (status, code), response.text)

    def write(self, user, **payload):
        return self.api_as(user, 'PATCH', SETTINGS, {'revision': self.read(user)['revision'], **payload})

    def test_each_capability_alone_is_refused_on_both_keys(self):
        for user in (self.inventory_only, self.finance_only, self.accountant, self.keeper):
            for key, value in (('valuation', 'real_time'), ('cost_method', 'fifo')):
                with self.subTest(user=user.login, key=key):
                    response = self.api_as(user, 'PATCH', SETTINGS, {'revision': 1, key: value})
                    self.assert_refused(response, 403, 'forbidden')
        self.assertEqual((self.company.inventory_valuation, self.company.cost_method), ('periodic', 'standard'))

    def test_both_capabilities_in_both_companies_may_write(self):
        for mode in MODES:
            with self.subTest(mode=mode):
                self.set_mode(mode)
                self.assertEqual(self.write(self.owner, cost_method='average').status_code, 200)
                self.assertEqual(self.write(self.owner, cost_method='standard').status_code, 200)

    def test_a_branch_session_holding_both_only_in_the_branch_may_not_write_the_tenant(self):
        self.assert_refused(self.write(self.branch_owner, valuation='real_time'), 403, 'forbidden')
        self.assert_refused(self.write(self.branch_owner, cost_method='fifo'), 403, 'forbidden')
        self.assertEqual(self.fresh().company.cost_method, 'standard')
        body = self.read(self.branch_owner)
        self.assertEqual((body['valuation'], body['cost_method'], body['can_manage_valuation']), ('periodic', 'standard', False))

    def test_a_reader_sees_the_keys_and_cannot_write(self):
        for user in (self.reader, self.keeper):
            with self.subTest(user=user.login):
                body = self.read(user)
                self.assertEqual(set(body), {'negative_stock', 'can_manage', 'revision', *EXTRA_KEYS})
                self.assertFalse(body['can_manage_valuation'])
                self.assert_refused(self.write(user, valuation='real_time'), 403, 'forbidden')

    def test_inventorys_own_key_still_needs_only_inventorys_capability(self):
        self.assertEqual(self.write(self.inventory_only, negative_stock='allow').status_code, 200)
        self.assertFalse(self.read(self.inventory_only)['can_manage_valuation'])

    def test_a_tenant_without_finance_neither_shows_nor_takes_the_keys(self):
        set_probe_feature(self, key='finance.enabled', enabled=False)
        self.assertFalse(EXTRA_KEYS & set(self.read(self.owner)))
        for key, value in (('valuation', 'real_time'), ('cost_method', 'fifo')):
            with self.subTest(key=key):
                self.assert_refused(self.write(self.owner, **{key: value}), 403, 'feature_not_included')
        self.assertEqual(self.write(self.owner, negative_stock='allow').status_code, 200)

    def test_a_tenant_without_inventory_refuses_everything(self):
        set_probe_feature(self, key='inventory.enabled', enabled=False)
        self.assert_refused(self.api_as(self.owner, 'GET', SETTINGS), 403, 'feature_not_included')
        self.assert_refused(self.api_as(self.owner, 'PATCH', SETTINGS, {'revision': 1, 'valuation': 'real_time'}), 403, 'feature_not_included')
