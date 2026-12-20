# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Every Inventory settings route answers the feature gate and the capability gate, in both commercial modes."""
from odoo.tests import tagged

from .common import MODES, LiwanInventoryCase
from odoo.addons.liwan_api.tests.common import set_probe_feature

SETTINGS = '/api/v1/inventory/settings'
PRESETS = f'{SETTINGS}/presets'
ROUTES = (
    ('GET', SETTINGS, None),
    ('PATCH', SETTINGS, {'revision': 1, 'negative_stock': 'allow'}),
    ('GET', PRESETS, None),
)


@tagged('post_install', '-at_install', 'liwan')
class TestInventoryGates(LiwanInventoryCase):

    def assert_refused(self, response, status, code):
        self.assertEqual((response.status_code, response.json()['code']), (status, code), response.text)

    def test_a_closed_feature_refuses_every_route_with_the_feature_code(self):
        set_probe_feature(self, key='inventory.enabled', enabled=False)
        for user in (self.outsider, self.keeper, self.manager):
            for method, path, body in ROUTES:
                with self.subTest(user=user.login, route=f'{method} {path}'):
                    self.assert_refused(self.api_as(user, method, path, body), 403, 'feature_not_included')

    def test_a_user_without_the_capability_gets_403_forbidden(self):
        for method, path, body in ROUTES:
            with self.subTest(route=f'{method} {path}'):
                self.assert_refused(self.api_as(self.outsider, method, path, body), 403, 'forbidden')

    def test_the_settings_write_and_the_presets_need_the_settings_capability(self):
        for user in (self.keeper, self.reader):
            for method, path, body in ROUTES[1:]:
                with self.subTest(user=user.login, route=f'{method} {path}'):
                    self.assert_refused(self.api_as(user, method, path, body), 403, 'forbidden')

    def test_the_settings_are_read_with_the_stock_read_capability(self):
        for user in (self.reader, self.keeper, self.manager):
            with self.subTest(user=user.login):
                self.assertEqual(self.api_as(user, 'GET', SETTINGS).status_code, 200)

    def test_the_gates_hold_in_both_commercial_modes(self):
        for mode in MODES:
            with self.subTest(mode=mode):
                self.set_mode(mode)
                self.assertEqual(self.api_as(self.keeper, 'GET', SETTINGS).status_code, 200)
                for method, path, body in ROUTES:
                    self.assert_refused(self.api_as(self.outsider, method, path, body), 403, 'forbidden')
                set_probe_feature(self, key='inventory.enabled', enabled=False)
                for method, path, body in ROUTES:
                    self.assert_refused(self.api_as(self.manager, method, path, body), 403, 'feature_not_included')
                set_probe_feature(self, key='inventory.enabled', enabled=True)
