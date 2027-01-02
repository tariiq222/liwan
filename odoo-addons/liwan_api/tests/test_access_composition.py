# Part of Odoo. See LICENSE file for full copyright and licensing details.
import unittest

from odoo.tests import TransactionCase, new_test_user, tagged
from odoo.tools import convert_file

from odoo.addons.liwan_api.serializers.access import dump_role

SYSTEM = frozenset({
    'access.users.read', 'access.users.grant', 'access.users.assign_roles',
    'access.users.disable', 'access.users.reset_password', 'access.roles.read',
    'access.roles.manage', 'access.audit.read', 'settings.branding.manage',
    'settings.company.read', 'settings.company.manage', 'settings.company.vat.manage',
    'settings.subscription.manage',
})
HR = frozenset({
    'hr.employees.read', 'hr.employees.manage', 'hr.employees.archive',
    'hr.employees.access_status.read', 'hr.departments.read',
    'hr.departments.manage',
    'hr.leave.read', 'hr.leave.request', 'hr.leave.approve', 'hr.leave.manage', 'hr.leave.config',
    'hr.recruitment.read', 'hr.recruitment.manage',
    'hr.shifts.read', 'hr.shifts.manage',
    'hr.onboarding.read', 'hr.onboarding.manage',
    'hr.offboarding.read', 'hr.offboarding.manage',
    'hr.assets.read', 'hr.assets.manage',
})
# Warnings and insurance hold employee-private data behind their own keys: the HR manager role and vendor support
# hold them, never the legacy stock HR group.
PRIVATE_HR = frozenset({
    'hr.warnings.read', 'hr.warnings.manage', 'hr.insurance.read', 'hr.insurance.manage',
})
# Payroll is a section of liwan_hr behind its own keys: no HR role or group grants them, vendor support is given each.
PAYROLL = frozenset({
    'hr.payroll.read', 'hr.payroll.manage', 'hr.payroll.approve', 'hr.payroll.config',
    'hr.payroll.audit.read', 'hr.payroll.finance.manage',
})
# Expense claims and custody are a section of liwan_hr behind their own keys: the employee claims, the HR manager
# approves and configures, the expense officer posts and manages custody.
EXPENSES = frozenset({
    'hr.expenses.submit', 'hr.expenses.approve', 'hr.expenses.post', 'hr.expenses.config', 'hr.custody.manage',
})
PMO = frozenset({
    'pmo.projects.read', 'pmo.projects.create', 'pmo.projects.manage',
    'pmo.settings.manage', 'pmo.tasks.read', 'pmo.tasks.create',
    'pmo.tasks.write', 'pmo.tasks.approve', 'pmo.finance.read',
})
MEETINGS = frozenset({'meetings.read', 'meetings.create', 'meetings.manage', 'meetings.settings.manage'})
EMPLOYEE = frozenset({
    'hr.employees.read', 'hr.departments.read',
    'hr.leave.read', 'hr.leave.request', 'hr.expenses.submit',
    'pmo.projects.read', 'pmo.tasks.read', 'pmo.tasks.create', 'pmo.tasks.write',
    'meetings.read',
})
# Vendor support adds no person and changes no account or role: these stay with the customer's own administrators.
ACCOUNT_ADMINISTRATION = frozenset({
    'access.users.grant', 'access.users.assign_roles', 'access.users.disable', 'access.users.reset_password',
    'access.roles.manage',
})
CATALOG = SYSTEM | HR | PRIVATE_HR | PAYROLL | EXPENSES | PMO | MEETINGS
# What each addon grants vendor support: it administers the applications while the tenant keeps support access enabled.
# Whatever is not listed here stays closed, the documents (#729) and an employee's own expense claim among them.
SUPPORT_GRANTS = {
    'liwan_core': SYSTEM - ACCOUNT_ADMINISTRATION - {'settings.company.vat.manage'},
    'liwan_hr': HR | PRIVATE_HR | PAYROLL | (EXPENSES - {'hr.expenses.submit'}) | {'operations.requests.read'},
    'liwan_pmo': PMO,
    'liwan_meetings': MEETINGS,
    'liwan_operations': frozenset({
        'operations.requests.read', 'operations.requests.create', 'operations.monitoring.read',
        'operations.processes.manage',
    }),
    'liwan_appointments': frozenset({
        'appointments.bookings.read', 'appointments.bookings.write', 'appointments.bookings.manage',
        'products.read', 'products.manage', 'products.prices.manage',
    }),
    'liwan_inventory': frozenset({'inventory.stock.read', 'inventory.stock.manage', 'inventory.settings.manage'}),
    'liwan_purchase': frozenset({
        'purchase.orders.read', 'purchase.orders.manage', 'purchase.orders.approve', 'purchase.receipts.manage',
        'purchase.settings.manage',
    }),
    'liwan_queue': frozenset({
        'queue.board.read', 'queue.tickets.issue', 'queue.tickets.call', 'queue.reports.read', 'queue.settings.manage',
    }),
    'liwan_sales': frozenset({
        'sales.read', 'sales.quotations.manage', 'sales.orders.confirm', 'sales.discounts.approve',
        'sales.documents.assign', 'sales.reports.read', 'sales.settings.manage',
    }),
    'liwan_inbox': frozenset({'inbox.channels.manage', 'inbox.settings.manage'}),
    'liwan_helpdesk': frozenset({
        'helpdesk.tickets.read', 'helpdesk.tickets.write', 'helpdesk.tickets.assign', 'helpdesk.tickets.close',
        'helpdesk.tickets.merge', 'helpdesk.requests.read', 'helpdesk.requests.create', 'helpdesk.reports.read',
        'helpdesk.settings.read', 'helpdesk.settings.manage',
    }),
    'liwan_crm': frozenset({
        'crm.leads.read', 'crm.leads.work', 'crm.leads.assign', 'crm.leads.import', 'crm.leads.export',
        'crm.discount.approve', 'crm.settings.read', 'crm.settings.manage', 'crm.audit.read',
        'products.read', 'products.manage', 'products.prices.manage',
    }),
    # Never telephony.recordings.listen (the customer's callers) nor ai.use (the customer's balance).
    'liwan_telephony': frozenset({
        'telephony.use', 'telephony.calls.read_all', 'telephony.supervise', 'telephony.manage',
    }),
    'liwan_ai': frozenset({'ai.settings.manage'}),
    'liwan_chat': frozenset({'chat.settings.manage'}),
}
# These tests pin today's applications. An application added later extends the
# composition with its own keys, roles and groups; those are checked only for
# what every application must satisfy (an installed owner, one domain per key).
RELEASE_OWNERS = frozenset({'liwan_core', 'liwan_hr', 'liwan_pmo', 'liwan_meetings'})
BUILT_IN_ROLES = frozenset({
    'employee', 'hr_manager', 'payroll_manager', 'expense_officer', 'pmo_manager', 'system_admin', 'vendor_support',
})
DEPENDENCIES = {
    'access.users.read': {'access.roles.read'},
    'access.users.grant': {'access.users.read', 'access.roles.read'},
    'access.users.assign_roles': {'access.users.read', 'access.roles.read'},
    'access.users.disable': {'access.users.read'},
    'access.users.reset_password': {'access.users.read'},
    'access.roles.manage': {'access.roles.read'},
    'settings.company.manage': {'settings.company.read'},
    'settings.company.vat.manage': {'settings.company.manage'},
    'hr.employees.manage': {'hr.employees.read'},
    'hr.employees.archive': {'hr.employees.read'},
    'hr.employees.access_status.read': {'hr.employees.read'},
    'hr.departments.manage': {'hr.departments.read'},
    'hr.leave.read': {'hr.employees.read'},
    'hr.leave.request': {'hr.leave.read'},
    'hr.leave.approve': {'hr.leave.read'},
    'hr.leave.manage': {'hr.leave.read'},
    'hr.recruitment.manage': {'hr.recruitment.read'},
    'hr.shifts.read': {'hr.employees.read'},
    'hr.shifts.manage': {'hr.shifts.read', 'hr.employees.manage'},
    'hr.onboarding.read': {'hr.employees.read'},
    'hr.onboarding.manage': {'hr.onboarding.read', 'hr.employees.manage'},
    'hr.offboarding.read': {'hr.employees.read'},
    'hr.offboarding.manage': {'hr.offboarding.read', 'hr.employees.manage'},
    'hr.assets.read': {'hr.employees.read'},
    'hr.assets.manage': {'hr.assets.read'},
    'hr.warnings.read': {'hr.employees.read'},
    'hr.warnings.manage': {'hr.warnings.read'},
    'hr.insurance.read': {'hr.employees.read'},
    'hr.insurance.manage': {'hr.insurance.read'},
    'hr.payroll.read': {'hr.employees.read'},
    'hr.payroll.manage': {'hr.payroll.read'},
    'hr.payroll.approve': {'hr.payroll.read'},
    'hr.payroll.config': {'hr.payroll.read'},
    'hr.payroll.audit.read': {'hr.payroll.read'},
    'hr.payroll.finance.manage': {'hr.payroll.read'},
    'hr.expenses.submit': {'hr.employees.read'},
    'hr.expenses.approve': {'hr.employees.read'},
    'hr.expenses.post': {'hr.employees.read'},
    'hr.expenses.config': {'hr.employees.read'},
    'hr.custody.manage': {'hr.employees.read'},
    'pmo.projects.create': {'pmo.projects.read'},
    'pmo.projects.manage': {'pmo.projects.read', 'pmo.finance.read'},
    'pmo.finance.read': {'pmo.projects.read'},
    'pmo.settings.manage': {'pmo.projects.read'},
    'pmo.tasks.create': {'pmo.tasks.read', 'pmo.projects.read'},
    'pmo.tasks.write': {'pmo.tasks.read'},
    'pmo.tasks.approve': {'pmo.tasks.read'},
    'meetings.create': {'meetings.read'},
    'meetings.manage': {'meetings.read'},
    'meetings.settings.manage': {'meetings.read'},
}


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestAccessComposition(TransactionCase):
    """With every application installed, the composed catalog, built-in roles and
    groups equal the pre-split liwan_core seed (spec 3.2, acceptance 3)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        installed = set(cls.env['ir.module.module'].search([
            ('name', 'in', sorted(SUPPORT_GRANTS)), ('state', '=', 'installed'),
        ]).mapped('name'))
        if not {'liwan_hr', 'liwan_pmo', 'liwan_meetings'} <= installed:
            reason = 'needs liwan_hr, liwan_pmo and liwan_meetings installed'
            raise unittest.SkipTest(reason)
        cls.support_keys = set().union(*(SUPPORT_GRANTS[name] for name in installed))
        cls.service = cls.env['liwan.access.service']
        cls.Permission = cls.env['liwan.access.permission']

    def _release(self, keys):
        """The keys of today's applications among `keys`."""
        catalog = self.service._liwan_capability_map()
        return {key for key in keys if catalog[key]['owner'] in RELEASE_OWNERS}

    def _role_keys(self, key):
        role = self.env['liwan.access.role'].search([('key', '=', key), ('type', '=', 'built_in')])
        self.assertEqual(len(role), 1, key)
        return self._release(role.permission_ids.mapped('key'))

    def _group(self, key):
        return self.env.ref(self.Permission.search([('key', '=', key)]).group_xmlid)

    def test_catalog_has_the_approved_62_keys_each_owned_by_one_addon(self):
        catalog = self.service._liwan_capability_map()
        self.assertEqual(self._release(catalog), CATALOG)
        self.assertEqual(len(self._release(catalog)), 62)
        permissions = self.Permission.search([])
        self.assertEqual(sorted(permissions.mapped('key')), sorted(catalog))
        installed = set(self.env['ir.module.module'].search([('state', '=', 'installed')]).mapped('name'))
        for key, definition in catalog.items():
            self.assertIn(definition['owner'], installed, key)
        xmlids = permissions.get_external_id()
        for permission in permissions:
            owner = catalog[permission.key]['owner']
            self.assertEqual(xmlids[permission.id].split('.')[0], owner, permission.key)
            self.assertEqual(permission.group_xmlid.split('.')[0], owner, permission.key)
            self.assertTrue(self.env.ref(permission.group_xmlid, raise_if_not_found=False), permission.group_xmlid)

    def test_builtin_roles_hold_the_approved_grants(self):
        self.assertEqual(self._role_keys('employee'), EMPLOYEE)
        self.assertEqual(self._role_keys('hr_manager'), HR | PRIVATE_HR | {'hr.expenses.approve', 'hr.expenses.config'})
        self.assertEqual(
            self._role_keys('expense_officer'), {'hr.employees.read', 'hr.expenses.post', 'hr.custody.manage'},
        )
        self.assertEqual(self._role_keys('pmo_manager'), PMO)
        self.assertEqual(self._role_keys('system_admin'), SYSTEM | MEETINGS)
        self.assertEqual(self._role_keys('vendor_support'), self._release(self.support_keys))
        self.assertEqual(self._role_keys('payroll_manager'), PAYROLL)
        self.assertLessEqual(
            BUILT_IN_ROLES,
            set(self.env['liwan.access.role'].search([('type', '=', 'built_in')]).mapped('key')),
        )
        grants = self.service._liwan_builtin_role_grants()
        self.assertLessEqual(BUILT_IN_ROLES, {self.env.ref(role_xmlid).key for role_xmlid in grants})

    def test_a_vendor_support_user_holds_exactly_the_support_allowlist(self):
        catalog = set(self.service._liwan_capability_map())
        support = new_test_user(self.env, login='composition_vendor_support', groups='liwan_core.group_vendor_support')
        keys = self.service._liwan_capability_keys(support, company=self.env.company)
        self.assertEqual(keys, self.support_keys)
        self.assertEqual(CATALOG - keys, ACCOUNT_ADMINISTRATION | {'settings.company.vat.manage', 'hr.expenses.submit'})
        self.assertIn('settings.subscription.manage', keys)
        self.assertNotIn('tenant.export', keys)
        self.assertFalse({key for key in keys if key.startswith('documents.')})
        self.assertFalse(support.has_group('liwan_platform.group_maintenance_manager'))
        self.assertFalse(support.has_group('liwan_core.group_customer_admin'))
        self.assertEqual(self.service._liwan_capability_keys(self.env.ref('base.user_root'), company=self.env.company), catalog)

    def test_the_subscription_permission_is_shown_in_saas_only(self):
        entitlements = self.env['liwan.entitlement.service']
        profile = entitlements._liwan_profile()
        permission = self.env.ref('liwan_core.permission_settings_subscription_manage')
        role = self.env.ref('liwan_core.role_system_admin')
        for mode, source, listed in (('saas', 'control_plane', True), ('non_saas', 'local_policy', False)):
            with self.subTest(mode=mode):
                # Fixture-only conversion; production ORM conversion is deliberately forbidden.
                self.env.cr.execute(
                    'UPDATE liwan_tenant_profile SET commercial_mode=%s, entitlement_source=%s, valid_until=NULL, '
                    'commercial_valid_until=NULL WHERE id=%s', [mode, source, profile.id],
                )
                profile.invalidate_recordset()
                self.assertEqual(permission in entitlements._liwan_listed_permissions(), listed)
                closed = [item['key'] for item in dump_role(role, detail=True)['closed_permissions']]
                self.assertNotIn(permission.key, closed)

    def test_permission_dependencies_are_unchanged(self):
        actual = {
            permission.key: set(permission.dependency_ids.mapped('key'))
            for permission in self.Permission.search([]) if permission.dependency_ids
        }
        release = self._release(actual)
        self.assertEqual({key: actual[key] for key in release}, DEPENDENCIES)
        composed = self.service._liwan_permission_dependencies()
        self.assertEqual({key: composed[key] for key in self._release(composed)}, DEPENDENCIES)

    def test_groups_keep_their_odoo_and_capability_implications(self):
        employee = self.env.ref('liwan_core.group_employee')
        self.assertIn(self.env.ref('project.group_project_user'), employee.all_implied_ids)
        vendor = self.env.ref('liwan_core.group_vendor_support')
        self.assertIn(self.env.ref('base.group_system'), vendor.all_implied_ids)
        implied_keys = {
            permission.key for permission in self.Permission.search([])
            if self.env.ref(permission.group_xmlid) in vendor.all_implied_ids
        }
        self.assertEqual(self._release(implied_keys), self._release(self.support_keys))
        for xmlid in ('liwan_core.group_customer_admin', 'liwan_core.group_access_admin', 'liwan_platform.group_maintenance_manager'):
            self.assertNotIn(self.env.ref(xmlid), vendor.all_implied_ids, xmlid)
        access_admin = self.env.ref('liwan_core.group_access_admin')
        self.assertIn(self._group('meetings.manage'), access_admin.all_implied_ids)
        legacy_admin = self.env.ref('liwan_core.group_customer_admin')
        self.assertIn(self._group('access.users.assign_roles'), legacy_admin.all_implied_ids)
        for xmlid in (
            'liwan_core.group_employee', 'project.group_project_manager', 'hr.group_hr_manager',
            'base.group_erp_manager', 'base.group_system',
        ):
            self.assertNotIn(self.env.ref(xmlid), legacy_admin.all_implied_ids, xmlid)
        rule = self.env.ref('liwan_core.rule_access_users_company')
        self.assertEqual(rule.groups, self._group('access.users.read') | self._group('hr.employees.archive'))
        admin = self.env.ref('base.user_admin')
        self.assertTrue(admin.has_group('liwan_core.group_vendor_support'))
        # The shipped support account is vendor support only: it implies neither the customer admin nor the employee group.
        self.assertFalse(admin.has_group('liwan_core.group_customer_admin'))
        self.assertFalse(admin.has_group('liwan_core.group_employee'))

    def test_system_admin_has_meetings_but_no_hr_or_pmo_management(self):
        admin = new_test_user(self.env, login='composition_system_admin', groups='base.group_user')
        self.service._liwan_replace_assignments(admin, [{
            'role_id': self.env.ref('liwan_core.role_system_admin').id,
            'company_id': self.env.company.id,
        }])
        self.assertEqual(self._release(self.service._liwan_capability_keys(admin)), SYSTEM | MEETINGS)
        self.assertIn(self._group('meetings.manage'), admin.all_group_ids)
        self.assertFalse(admin.has_group('hr.group_hr_manager'))
        self.assertFalse(admin.has_group('project.group_project_manager'))

    def test_legacy_groups_still_map_to_the_same_keys(self):
        cases = (
            ('base.group_user,liwan_core.group_access_admin', SYSTEM | MEETINGS),
            ('base.group_user,hr.group_hr_manager', HR - {'hr.leave.config'}),
            ('base.group_user,project.group_project_manager', PMO),
            ('liwan_core.group_employee', EMPLOYEE),
        )
        for index, (groups, expected) in enumerate(cases):
            user = new_test_user(self.env, login=f'composition_legacy_{index}', groups=groups)
            self.assertEqual(self._release(self.service._liwan_capability_keys(user)), expected, groups)

    def test_actor_keys_and_legacy_admin_roles_are_composed(self):
        self.assertEqual(self._release(self.service._liwan_customer_actor_keys()), {
            'access.users.grant', 'access.users.assign_roles', 'access.users.disable',
            'access.users.reset_password', 'hr.employees.archive',
        })
        self.assertLessEqual(
            {'system_admin', 'hr_manager', 'pmo_manager'}, set(self.service._liwan_legacy_admin_roles()),
        )

    def test_permission_domains_are_unchanged_on_the_wire(self):
        self.assertEqual(
            {permission.key: permission.domain for permission in self.Permission.search([])},
            {key: key.split('.')[0] for key in self.service._liwan_capability_map()},
        )
        self.assertLessEqual(CATALOG, set(self.service._liwan_capability_map()))


# Stock and OCA security files that add base.user_admin to a group (a noupdate block never re-adds, so those groups are
# covered by the seeded-account test only), then the liwan file that takes it out again.
STOCK_THEN_LIWAN_FILES = (
    ('hr', 'security/hr_security.xml', 'hr.group_hr_manager', 'liwan_hr', 'security/hr_capability_groups.xml'),
    ('hr_holidays', 'security/hr_holidays_security.xml', 'hr_holidays.group_hr_holidays_manager', 'liwan_hr', 'security/hr_capability_groups.xml'),
    ('maintenance', 'security/maintenance.xml', 'maintenance.group_equipment_manager', 'liwan_hr', 'security/hr_capability_groups.xml'),
    ('spreadsheet_dashboard', 'security/security.xml', 'spreadsheet_dashboard.group_dashboard_manager', 'liwan_finance', 'security/finance_capability_groups.xml'),
    ('account', 'security/account_security.xml', 'account.group_account_manager', 'liwan_api_account', 'security/account_capability_groups.xml'),
    ('project', 'security/project_security.xml', 'project.group_project_manager', 'liwan_pmo', 'security/pmo_capability_groups.xml'),
    ('project', 'security/project_security.xml', 'project.group_project_manager', 'liwan_tasks', 'security/tasks_capability_groups.xml'),
    ('sales_team', 'security/sales_team_security.xml', 'sales_team.group_sale_manager', 'liwan_crm', 'security/crm_capability_groups.xml'),
    ('sales_team', 'security/sales_team_security.xml', 'sales_team.group_sale_manager', 'liwan_sales', 'security/sales_capability_groups.xml'),
    ('product', 'security/product_security.xml', 'product.group_product_manager', 'liwan_products', 'security/products_capability_groups.xml'),
    ('dms', 'security/security.xml', 'dms.group_dms_manager', 'liwan_document_service', 'security/documents_capability_groups.xml'),
    ('mis_builder', 'security/res_groups.xml', 'mis_builder.group_edit_annotation', 'liwan_finance', 'security/finance_capability_groups.xml'),
    ('helpdesk_mgmt', 'security/helpdesk_security.xml', 'helpdesk_mgmt.group_helpdesk_manager', 'liwan_helpdesk', 'security/helpdesk_capability_groups.xml'),
)
# The one stock group of that list a capability implies: managing assets needs the equipment engine's own records.
ASSETS_ENGINE_GROUP = 'maintenance.group_equipment_manager'


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestVendorSupportStockGroups(TransactionCase):
    """The seeded support account holds exactly what the support group gives, and an upgrade never gives it more."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        needed = {
            'liwan_hr', 'liwan_pmo', 'liwan_tasks', 'liwan_api_account', 'liwan_products', 'liwan_finance',
            'liwan_crm', 'liwan_sales', 'liwan_document_service', 'liwan_helpdesk',
        }
        installed = set(cls.env['ir.module.module'].search([('name', 'in', sorted(needed)), ('state', '=', 'installed')]).mapped('name'))
        if installed != needed:
            reason = f'needs {sorted(needed - installed)} installed'
            raise unittest.SkipTest(reason)

    def test_seeded_support_account_equals_a_fresh_support_user(self):
        fresh = new_test_user(self.env, login='stock_groups_fresh_support', groups='liwan_core.group_vendor_support')
        seeded = self.env.ref('base.user_admin')
        extra = (seeded.all_group_ids - fresh.all_group_ids).mapped('full_name')
        missing = (fresh.all_group_ids - seeded.all_group_ids).mapped('full_name')
        self.assertEqual((extra, missing), ([], []))
        self.assertFalse(seeded.has_group('hr.group_hr_manager'))

    def test_an_upgrade_does_not_give_the_support_account_a_manager_group_back(self):
        admin = self.env.ref('base.user_admin')

        def holds(group_xmlid):
            # Support keeps the assets engine group through its capability, so only direct membership tells there.
            if group_xmlid == ASSETS_ENGINE_GROUP:
                return admin in self.env.ref(group_xmlid).user_ids
            return admin.has_group(group_xmlid)

        for stock_module, stock_file, group_xmlid, liwan_module, liwan_file in STOCK_THEN_LIWAN_FILES:
            convert_file(self.env, stock_module, stock_file, {}, mode='update')
            self.env.invalidate_all()
            self.assertTrue(holds(group_xmlid), f'{stock_file} no longer adds the support account: the check proves nothing')
            convert_file(self.env, liwan_module, liwan_file, {}, mode='update')
            self.env.invalidate_all()
            self.assertFalse(holds(group_xmlid), liwan_file)
        self.assertFalse(admin.has_group('product.group_product_manager'))
        self.assertNotIn(
            self.env.ref('product.group_product_manager'), self.env.ref('base.group_system').implied_ids,
        )

    def test_a_customer_admin_keeps_working_access_without_the_manager_groups(self):
        admin = self.env.ref('base.user_admin')
        support = self.env.ref('liwan_core.group_vendor_support')
        admin._liwan_access_write({'group_ids': [(3, support.id, 0)]}, 'access.users.assign_roles')
        roles = self.env['liwan.access.role'].search([('key', 'in', ['hr_manager', 'finance_manager', 'pmo_manager']), ('type', '=', 'built_in')])
        self.assertEqual(len(roles), 3)
        self.env['liwan.access.service']._liwan_replace_assignments(admin, [
            {'role_id': role.id, 'company_id': self.env.company.id} for role in roles
        ])
        admin._liwan_sync_capability_groups()
        self.env.invalidate_all()
        for xmlid in ('hr.group_hr_user', 'account.group_account_invoice', 'project.group_project_user'):
            self.assertTrue(admin.has_group(xmlid), xmlid)
        self.assertFalse(admin.has_group('hr.group_hr_manager'))
        self.assertFalse(admin.has_group('account.group_account_manager'))
        self.assertFalse(admin.has_group('project.group_project_manager'))
        self.env['hr.employee'].with_user(admin).search([], limit=1)
