# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Who reads the feature registry behind the module card: whoever may change the modules of a subscription."""
from odoo.tests import tagged

from .common import ADMIN_ROLE_XMLID, HOLDER_PASSWORD, PlatformCenterCase

FEATURES_PATH = '/api/v1/platform/features'
COMPANY_READ = 'settings.company.read'
SUBSCRIPTIONS_ROLE_XMLID = 'liwan_subscriptions.role_subscriptions_manager'


@tagged('post_install', '-at_install', 'liwan')
class TestPlatformFeaturesReader(PlatformCenterCase):

    def read_features_as(self, user):
        self.authenticate(user.login, HOLDER_PASSWORD)
        return self.api('GET', FEATURES_PATH)

    def assert_reads_the_registry(self, user):
        response = self.read_features_as(user)
        self.assertEqual(response.status_code, 200, response.text)
        keys = [item['key'] for item in response.json()['items']]
        self.assertEqual(keys, list(self.env['liwan.feature.registry']._liwan_feature_map()))

    def assert_refused(self, user):
        response = self.read_features_as(user)
        self.assertEqual(response.status_code, 403, response.text)
        self.assertEqual(response.json()['code'], 'forbidden')

    def test_the_built_in_roles_of_the_module_card_read_it_without_the_company_settings(self):
        seller = self.make_person('pc_features_seller', role_xmlids=[SUBSCRIPTIONS_ROLE_XMLID, ADMIN_ROLE_XMLID])
        self.assert_reads_the_registry(seller)
        self.assertNotIn(COMPANY_READ, self.service._liwan_capability_keys(seller, company=self.company))

    def test_managing_subscriptions_is_enough(self):
        self.assert_reads_the_registry(
            self.make_person('pc_features_manage', extra_keys=['subscriptions.read', 'subscriptions.manage']),
        )

    def test_the_company_settings_reader_still_reads_it(self):
        self.assert_reads_the_registry(self.make_person('pc_features_company', extra_keys=[COMPANY_READ]))

    def test_reading_subscriptions_or_holding_the_center_role_is_refused(self):
        self.assert_refused(self.make_person('pc_features_reader', extra_keys=['subscriptions.read']))
        self.assert_refused(self.make_person('pc_features_center', role_xmlids=[ADMIN_ROLE_XMLID]))
        self.assert_refused(self.make_person('pc_features_none', role_xmlids=['liwan_core.role_employee']))
