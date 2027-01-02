# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import new_test_user, tagged

from .common import OPERATOR_CONTEXT, LiwanTelephonyCase


@tagged('post_install', '-at_install', 'liwan')
class TestTelephonyAccessComposition(LiwanTelephonyCase):

    def test_the_capabilities_exist(self):
        service = self.env['liwan.access.service']
        keys = {entry['key'] for entry in service._liwan_capability_definitions()}
        for key in (
            'telephony.use', 'telephony.calls.read_all',
            'telephony.recordings.listen', 'telephony.supervise', 'telephony.manage', 'telephony.calls.monitor',
        ):
            self.assertIn(key, keys)

    def test_supervising_needs_the_phone_and_has_its_own_group(self):
        dependencies = self.env['liwan.access.service']._liwan_permission_dependencies()
        self.assertEqual(dependencies['telephony.supervise'], {'telephony.use'})
        permission = self.env.ref('liwan_telephony.permission_telephony_supervise')
        self.assertEqual(permission.group_xmlid, 'liwan_telephony.group_cap_telephony_supervise')
        self.assertIn(permission, self.env.ref('liwan_telephony.role_telephony_manager').permission_ids)
        self.assertFalse(self.env['liwan.access.service']._liwan_has_capability(self.phone_user, 'telephony.supervise'))

    def test_listening_is_not_implied_by_reading(self):
        dependencies = self.env['liwan.access.service']._liwan_permission_dependencies()
        self.assertNotIn('telephony.recordings.listen', dependencies.get('telephony.calls.read_all', set()))

    def test_live_monitoring_needs_supervision_and_only_the_manager_role_carries_it(self):
        service = self.env['liwan.access.service']
        dependencies = service._liwan_permission_dependencies()
        self.assertEqual(dependencies['telephony.calls.monitor'], {'telephony.supervise'})
        self.assertFalse([key for key, required in dependencies.items() if 'telephony.calls.monitor' in required])
        permission = self.env.ref('liwan_telephony.permission_telephony_calls_monitor')
        self.assertEqual(permission.group_xmlid, 'liwan_telephony.group_cap_telephony_calls_monitor')
        manager_role = self.env.ref('liwan_telephony.role_telephony_manager')
        self.assertEqual(self.env['liwan.access.role'].search([('permission_ids', 'in', permission.ids)]), manager_role)
        grants = service._liwan_builtin_role_grants()
        self.assertEqual(
            [role for role, keys in grants.items() if 'telephony.calls.monitor' in keys],
            ['liwan_telephony.role_telephony_manager'],
        )
        self.assertFalse(service._liwan_has_capability(self.phone_user, 'telephony.calls.monitor'))

    def test_vendor_support_never_monitors_a_call(self):
        self.env['liwan.entitlement.service']._liwan_profile().with_context(
            **{OPERATOR_CONTEXT: True},
        ).write({'support_access_enabled': True})
        support = new_test_user(
            self.env, login='telephony_support_monitor', password='telephony_support_pass_123',
            groups='liwan_core.group_vendor_support', company_id=self.company.id,
        )
        service = self.env['liwan.access.service']
        self.assertTrue(service._liwan_has_capability(support, 'telephony.supervise'))
        self.assertFalse(service._liwan_has_capability(support, 'telephony.calls.monitor'))
        self.assertFalse(support.has_group('liwan_telephony.group_cap_telephony_calls_monitor'))

    def test_the_manager_holds_every_capability(self):
        service = self.env['liwan.access.service']
        for key in (
            'telephony.use', 'telephony.calls.read_all',
            'telephony.recordings.listen', 'telephony.supervise', 'telephony.manage', 'telephony.calls.monitor',
        ):
            self.assertTrue(service._liwan_has_capability(self.manager, key), key)

    def test_an_outsider_holds_none(self):
        service = self.env['liwan.access.service']
        self.assertFalse(service._liwan_has_capability(self.outsider, 'telephony.use'))
