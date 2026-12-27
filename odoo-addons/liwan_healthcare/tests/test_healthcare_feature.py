# Part of Odoo. See LICENSE file for full copyright and licensing details.
import re

from odoo.tests import tagged

from .common import STRICTNESS_PATHS
from odoo.addons.liwan_api.tests.common import (
    LiwanApiCase,
    route_owner_module,
    set_probe_feature,
)

FEATURE = 'healthcare.enabled'
ROUTE_PREFIX = '/api/v1/healthcare'
CONVERTER = re.compile(r'<[^>]+>')


@tagged('post_install', '-at_install', 'liwan')
class TestHealthcareFeature(LiwanApiCase):

    def _routes(self):
        """``(method, path)`` of every route the addon serves, and of every route under its namespace."""
        return sorted(
            (method, CONVERTER.sub('1', rule.rule))
            for rule in self.env['ir.http'].routing_map().iter_rules()
            if route_owner_module(rule).startswith('odoo.addons.liwan_healthcare.') or rule.rule.startswith(ROUTE_PREFIX)
            for method in (rule.methods or ()) if method not in ('HEAD', 'OPTIONS')
        )

    def test_the_application_registers_one_feature(self):
        features = self.env['liwan.feature.registry']._liwan_feature_map()
        self.assertEqual({key for key, item in features.items() if item['owner'] == 'liwan_healthcare'}, {FEATURE})
        self.assertEqual({key for key in features if key.startswith('healthcare.')}, {FEATURE})

    def test_the_feature_follows_the_tenant_package(self):
        entitlement = self.env['liwan.entitlement.service']
        for enabled in (True, False):
            set_probe_feature(self, key=FEATURE, enabled=enabled)
            self.assertEqual(entitlement._liwan_feature_read(FEATURE), enabled)

    def test_a_closed_feature_refuses_every_route(self):
        set_probe_feature(self, key=FEATURE, enabled=False)
        self.authenticate('api_emp', 'api_emp_pass_123')
        routes = self._routes()
        self.assertGreaterEqual(len(routes), 4)
        for path in STRICTNESS_PATHS:
            self.assertLessEqual({('GET', path), ('PATCH', path)}, set(routes))
        for method, path in routes:
            with self.subTest(method=method, path=path):
                response = self.api(method, path, json=None if method == 'GET' else {})
                self.assertEqual((response.status_code, response.json().get('code')), (403, 'feature_not_included'))
