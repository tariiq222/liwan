# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from .common import LiwanTelephonyCase


@tagged('post_install', '-at_install', 'liwan')
class TestTelephonyAccessComposition(LiwanTelephonyCase):

    def test_the_capabilities_exist(self):
        service = self.env['liwan.access.service']
        keys = {entry['key'] for entry in service._liwan_capability_definitions()}
        for key in (
            'telephony.use', 'telephony.calls.read_all',
            'telephony.recordings.listen', 'telephony.supervise', 'telephony.manage',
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

    def test_the_manager_holds_every_capability(self):
        service = self.env['liwan.access.service']
        for key in (
            'telephony.use', 'telephony.calls.read_all',
            'telephony.recordings.listen', 'telephony.supervise', 'telephony.manage',
        ):
            self.assertTrue(service._liwan_has_capability(self.manager, key), key)

    def test_an_outsider_holds_none(self):
        service = self.env['liwan.access.service']
        self.assertFalse(service._liwan_has_capability(self.outsider, 'telephony.use'))
