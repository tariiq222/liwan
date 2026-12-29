# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from .common import (
    ADMIN_ROLE_XMLID,
    CAPABILITIES_PATH,
    HOLDER_PASSWORD,
    PLATFORM_API_CAPABILITIES,
    PlatformCenterCase,
    switch_center_feature,
)


@tagged('post_install', '-at_install', 'liwan')
class TestPlatformCenterRoute(PlatformCenterCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.center_admin = cls.make_person('pc_route_admin', role_xmlids=[ADMIN_ROLE_XMLID])
        cls.partial_holder = cls.make_person(
            'pc_route_partial', extra_keys=['platform_center.releases.read', 'platform_center.audit.read'],
        )
        cls.no_grant = cls.make_person('pc_route_none', role_xmlids=['liwan_core.role_employee'])

    def assert_refused(self, response, code):
        self.assertEqual(response.status_code, 403, response.text)
        self.assertEqual(response.json()['code'], code)

    def test_the_feature_is_closed_until_a_policy_turns_it_on(self):
        self.assert_refused(self.read_as(self.center_admin), 'feature_not_included')

    def test_a_feature_switched_off_again_refuses_the_holder(self):
        switch_center_feature(self, True)
        self.assertEqual(self.read_as(self.center_admin).status_code, 200)
        switch_center_feature(self, False)
        self.assert_refused(self.read_as(self.center_admin), 'feature_not_included')

    def test_turning_the_feature_on_never_adds_it_to_the_retained_reads(self):
        switch_center_feature(self, True)
        profile = self.env.ref('liwan_platform.tenant_profile')
        self.assertNotIn('platform_center.enabled', profile.retained_read_features or [])
        merged = self.env['liwan.entitlement.service']._liwan_merge_retained(
            ['hr.enabled'], {'platform_center.enabled': True},
        )
        self.assertEqual(merged, ['hr.enabled'])

    def test_the_administrator_gets_its_capabilities_without_support_entry(self):
        switch_center_feature(self, True)
        response = self.read_as(self.center_admin)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {
            'capabilities': [name for name in PLATFORM_API_CAPABILITIES if name != 'workspaces.support.enter'],
            'actor_subject': self.center_admin.liwan_platform_actor_subject,
            'actor_user_id': self.center_admin.id,
        })

    def test_an_explicit_support_holder_gets_support_entry_and_its_read_dependency(self):
        switch_center_feature(self, True)
        holder = self.make_person('pc_route_support', extra_keys=[
            'platform_center.workspaces.read', 'platform_center.workspaces.support.enter',
        ])
        response = self.read_as(holder)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['capabilities'], ['workspaces.read', 'workspaces.support.enter'])
        self.service._liwan_replace_assignments(holder, [])
        self.assert_refused(self.read_as(holder), 'forbidden')

    def test_a_partial_holder_gets_exactly_what_it_holds(self):
        switch_center_feature(self, True)
        response = self.read_as(self.partial_holder)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {
            'capabilities': ['releases.read', 'audit.read'],
            'actor_subject': self.partial_holder.liwan_platform_actor_subject,
            'actor_user_id': self.partial_holder.id,
        })

    def test_identity_query_parameters_never_choose_another_account(self):
        switch_center_feature(self, True)
        self.authenticate(self.partial_holder.login, HOLDER_PASSWORD)
        response = self.api('GET', f'{CAPABILITIES_PATH}?actor_user_id={self.center_admin.id}&actor_subject=other')
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['actor_subject'], self.partial_holder.liwan_platform_actor_subject)
        self.assertEqual(response.json()['actor_user_id'], self.partial_holder.id)

    def test_capability_identity_and_refusals_are_never_cached(self):
        switch_center_feature(self, True)
        for person in (self.center_admin, self.no_grant):
            response = self.read_as(person)
            self.assertIn('no-store', response.headers.get('Cache-Control', ''))
        switch_center_feature(self, False)
        response = self.read_as(self.center_admin)
        self.assertEqual(response.status_code, 403, response.text)
        self.assertIn('no-store', response.headers.get('Cache-Control', ''))

    def test_a_user_with_no_grant_is_refused(self):
        switch_center_feature(self, True)
        response = self.read_as(self.no_grant)
        self.assert_refused(response, 'forbidden')
        self.assertNotIn('actor_subject', response.text)

    def test_a_user_with_no_session_is_refused(self):
        switch_center_feature(self, True)
        self.authenticate(None, None)
        response = self.api('GET', CAPABILITIES_PATH)
        self.assertIn(response.status_code, (401, 403))
        self.assertNotIn('capabilities', response.text)
