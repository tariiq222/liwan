# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import TransactionCase, tagged

KEYS = {
    'queue.board.read', 'queue.tickets.issue', 'queue.tickets.call', 'queue.reports.read', 'queue.settings.manage',
}


@tagged('post_install', '-at_install', 'liwan')
class TestQueueAccessComposition(TransactionCase):
    """liwan_queue owns its capabilities, groups and roles (spec R2)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.service = cls.env['liwan.access.service']
        cls.Permission = cls.env['liwan.access.permission']

    def _keys(self, role_xmlid):
        return set(self.env.ref(role_xmlid).permission_ids.mapped('key'))

    def test_capability_catalog_is_the_five_queue_keys(self):
        catalog = self.service._liwan_capability_map()
        self.assertEqual({key for key, item in catalog.items() if item['owner'] == 'liwan_queue'}, KEYS)
        permissions = self.Permission.search([('key', 'in', sorted(KEYS))])
        self.assertEqual(len(permissions), len(KEYS))
        for permission in permissions:
            self.assertEqual(permission.group_xmlid, f"liwan_queue.group_cap_{permission.key.replace('.', '_')}")
            self.assertTrue(self.env.ref(permission.group_xmlid, raise_if_not_found=False), permission.key)

    def test_agent_role_grants_board_issue_call_only(self):
        self.assertEqual(
            self._keys('liwan_queue.role_queue_agent'), KEYS - {'queue.reports.read', 'queue.settings.manage'},
        )

    def test_manager_and_vendor_support_hold_all_five(self):
        self.assertEqual(self._keys('liwan_queue.role_queue_manager'), KEYS)
        self.assertTrue(self._keys('liwan_core.role_vendor_support') >= KEYS)
        groups = self.env.ref('liwan_core.group_vendor_support').implied_ids.get_external_id().values()
        self.assertEqual(
            {xmlid for xmlid in groups if xmlid.startswith('liwan_queue.')},
            set(self.Permission.search([('key', 'in', sorted(KEYS))]).mapped('group_xmlid')),
        )

    def test_no_legacy_administrator_becomes_queue_manager(self):
        self.assertNotIn('queue_manager', self.service._liwan_legacy_admin_roles())

    def test_employee_role_grants_no_queue_capability(self):
        self.assertEqual(self._keys('liwan_core.role_employee') & KEYS, set())

    def test_issue_and_call_require_board_read(self):
        for key in ('queue.tickets.issue', 'queue.tickets.call'):
            permission = self.Permission.search([('key', '=', key)])
            self.assertEqual(set(permission.dependency_ids.mapped('key')), {'queue.board.read'}, key)
