# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command
from odoo.exceptions import AccessDenied
from odoo.tests import new_test_user, tagged

from odoo.addons.liwan_api.tests.common import LiwanApiCase
from odoo.addons.liwan_approval_service.models.access_service import (
    MANAGER_PERMISSIONS,
)
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

SUPPORT_PASSWORD = 'operations_support_pass_123'
SUPPORT_GROUPS = {
    'liwan_approval_service.group_cap_operations_requests_read',
    'liwan_approval_service.group_cap_operations_requests_create',
    'liwan_approval_service.group_cap_operations_monitoring_read',
    'liwan_approval_service.group_cap_operations_processes_manage',
}


@tagged('post_install', '-at_install', 'liwan')
class TestOperationsVendorSupport(LiwanApiCase):
    """Vendor support administers Operations while the tenant keeps support access enabled."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.set_support_access(True)
        cls.support = new_test_user(
            cls.env, login='operations_support_live', password=SUPPORT_PASSWORD,
            groups='liwan_core.group_vendor_support', company_id=cls.env.company.id,
            company_ids=[Command.set(cls.env.company.ids)],
        )

    @classmethod
    def set_support_access(cls, enabled):
        cls.env['liwan.entitlement.service']._liwan_profile().with_context(
            **{OPERATOR_CONTEXT: True},
        ).write({'support_access_enabled': enabled})

    def test_the_role_holds_exactly_the_manager_keys(self):
        service = self.env['liwan.access.service']
        owned = {key for key, item in service._liwan_capability_map().items() if item['owner'] == 'liwan_approval_service'}
        self.assertEqual(service._liwan_capability_keys(self.support) & owned, set(MANAGER_PERMISSIONS))

    def test_the_group_implies_exactly_the_matching_capability_groups(self):
        implied = self.env.ref('liwan_core.group_vendor_support').implied_ids.get_external_id().values()
        self.assertEqual({xmlid for xmlid in implied if xmlid.startswith('liwan_approval_service.group_cap_operations_')}, SUPPORT_GROUPS)

    def test_support_manages_the_processes(self):
        process = self.env['liwan.operation.process'].with_user(self.support).create({'name': 'Support process'})
        self.assertEqual(process.name, 'Support process')

    def test_without_support_access_the_login_is_refused(self):
        self.set_support_access(False)
        with self.assertRaises(AccessDenied):
            self.authenticate(self.support.login, SUPPORT_PASSWORD)
