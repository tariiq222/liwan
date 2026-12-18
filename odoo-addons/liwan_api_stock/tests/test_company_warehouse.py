# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Every company, branches and archived ones included, has exactly one warehouse once stock is installed."""
import ast
from pathlib import Path
from unittest.mock import patch

from odoo.fields import Command
from odoo.modules import module as odoo_module
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.liwan_api_stock.hooks import post_init_hook
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

ADDON = Path(__file__).resolve().parents[1]


@tagged('post_install', '-at_install', 'liwan')
class TestCompanyWarehouse(TransactionCase):

    def setUp(self):
        super().setUp()
        # Stock creates a warehouse for every company while a test runs (`modules.module.current_test`), which hides
        # the gap this addon closes. Switch that off so each test sees what a running server does.
        self.running_test = odoo_module.current_test
        self.enterContext(patch('odoo.modules.module.current_test', None))
        self.Warehouse = self.env['stock.warehouse'].with_context(active_test=False)

    def _warehouses(self, company):
        return self.Warehouse.search([('company_id', '=', company.id)])

    def _assert_one_complete_warehouse(self, company):
        warehouse = self._warehouses(company)
        self.assertEqual(len(warehouse), 1)
        self.assertEqual(warehouse.name, company.name)
        self.assertEqual(warehouse.code, company.name[:5])
        self.assertEqual(warehouse.partner_id, company.partner_id)
        # The receipt operation type is what a purchase order in the company needs.
        self.assertTrue(warehouse.in_type_id)
        self.assertEqual(warehouse.in_type_id.company_id, company)
        self.assertEqual(warehouse.in_type_id.code, 'incoming')
        return warehouse

    def test_a_new_root_company_gets_a_warehouse(self):
        company = self.env['res.company'].create({'name': 'Warehouse Root'})
        self._assert_one_complete_warehouse(company)

    def test_a_new_branch_gets_a_warehouse_of_its_own(self):
        root = self.env['res.company'].create({'name': 'Warehouse Parent'})
        branch = self.env['res.company'].create({'name': 'Warehouse Branch', 'parent_id': root.id})
        branch_warehouse = self._assert_one_complete_warehouse(branch)
        self.assertNotEqual(branch_warehouse, self._assert_one_complete_warehouse(root))

    def test_companies_created_together_each_get_one(self):
        companies = self.env['res.company'].create([{'name': 'Batch One'}, {'name': 'Batch Two'}])
        for company in companies:
            self._assert_one_complete_warehouse(company)

    def test_a_branch_created_through_the_administrator_path_gets_a_warehouse(self):
        profile = self.env.ref('liwan_platform.tenant_profile')
        profile._liwan_initialize_legacy_policy(self.env['liwan.feature.registry']._liwan_installed_module_ids())
        # Fixture-only conversion; production ORM conversion is deliberately forbidden.
        self.env.cr.execute(
            "UPDATE liwan_tenant_profile SET commercial_mode='non_saas', entitlement_source='local_policy', "
            'valid_until=NULL WHERE id=%s', [profile.id],
        )
        profile.invalidate_recordset()
        profile.with_context(**{OPERATOR_CONTEXT: True}).write(
            {'features': {**profile.features, 'branches.extra_limit': 2}},
        )
        root = profile.root_company_id
        admin = new_test_user(
            self.env, login='warehouse_branch_admin', groups='base.group_user',
            company_id=root.id, company_ids=[Command.set(root.ids)],
        )
        self.env['liwan.access.assignment'].create({
            'user_id': admin.id, 'role_id': self.env.ref('liwan_core.role_system_admin').id, 'company_id': root.id,
        })
        service = self.env['liwan.entitlement.service'].with_user(admin).with_company(root)
        branch = service._liwan_create_branch('Warehouse admin branch')
        self._assert_one_complete_warehouse(branch)

    def test_stock_s_own_test_mode_warehouse_is_not_duplicated(self):
        with patch('odoo.modules.module.current_test', self.running_test):
            company = self.env['res.company'].create({'name': 'Stock Made It'})
        self.assertEqual(len(self._warehouses(company)), 1)

    def test_the_first_company_keeps_its_one_warehouse(self):
        first = self.env['res.company'].with_context(active_test=False).search([], order='id', limit=1)
        before = self._warehouses(first)
        self.assertEqual(len(before), 1)
        post_init_hook(self.env)
        self.assertEqual(self._warehouses(first), before)

    def _create_companies_without_warehouse(self):
        """A root, an active branch and an archived branch, as they stood before this addon was installed."""
        with patch.object(self.env.registry['res.company'], '_liwan_ensure_warehouse', lambda companies: None):
            root = self.env['res.company'].create({'name': 'Legacy Root'})
            branch = self.env['res.company'].create({'name': 'Legacy Branch', 'parent_id': root.id})
            archived = self.env['res.company'].create({'name': 'Legacy Archived', 'parent_id': root.id})
        archived.active = False
        for company in (root, branch, archived):
            self.assertFalse(self._warehouses(company))
        return root, branch, archived

    def test_the_install_hook_covers_every_company_archived_ones_too(self):
        root, branch, archived = self._create_companies_without_warehouse()
        post_init_hook(self.env)
        for company in (root, branch, archived):
            self._assert_one_complete_warehouse(company)

    def test_the_install_hook_is_idempotent(self):
        companies = self._create_companies_without_warehouse()
        post_init_hook(self.env)
        created = [self._warehouses(company) for company in companies]
        post_init_hook(self.env)
        self.assertEqual([self._warehouses(company) for company in companies], created)
        self.assertEqual(
            self.Warehouse.search_count([]), self.env['res.company'].with_context(active_test=False).search_count([]),
        )

    def test_an_archived_warehouse_counts_as_one(self):
        company = self.env['res.company'].create({'name': 'Archived Warehouse'})
        warehouse = self._warehouses(company)
        warehouse.active = False
        post_init_hook(self.env)
        self.assertEqual(self._warehouses(company), warehouse)

    def test_the_bridge_defines_no_model(self):
        for path in (ADDON / 'models').glob('*.py'):
            for node in ast.walk(ast.parse(path.read_text())):
                if isinstance(node, ast.ClassDef):
                    names = {
                        target.id for statement in node.body if isinstance(statement, ast.Assign)
                        for target in statement.targets if isinstance(target, ast.Name)
                    }
                    self.assertNotIn('_name', names, f'{path.name}:{node.name} defines a model of its own')

    def test_the_admin_account_is_not_a_stock_manager(self):
        admin = self.env.ref('base.user_admin')
        self.assertNotIn(admin, self.env.ref('stock.group_stock_manager').user_ids)
