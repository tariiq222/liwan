# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The 19.0.1.14.0 migration gives every existing company its finance settings, a branch a copy of its parent's."""
import importlib.util
from pathlib import Path

from odoo.tests import tagged

from .common import LiwanFinanceCase

MIGRATION = Path(__file__).parents[1] / 'migrations' / '19.0.1.14.0' / 'post-finance-settings.py'
PREVIOUS_VERSION = '19.0.1.13.0'


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceSettingsMigration(LiwanFinanceCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.settings = cls.env['liwan.finance.settings']
        cls.parent = cls.env['res.company'].create({'name': 'Settings Migration Parent'})
        cls.branch = cls.env['res.company'].create({'name': 'Settings Migration Branch', 'parent_id': cls.parent.id})

    def row(self, company):
        return self.settings.search([('company_id', '=', company.id)])

    def migrate(self, version=PREVIOUS_VERSION):
        spec = importlib.util.spec_from_file_location('post_finance_settings', MIGRATION)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        migration.migrate(self.env.cr, version)
        self.env.invalidate_all()

    def test_creates_records_for_parent_and_branch_with_defaults(self):
        (self.row(self.parent) | self.row(self.branch)).unlink()
        self.migrate()
        self.assertEqual(len(self.row(self.parent)), 1)
        self.assertEqual(len(self.row(self.branch)), 1)
        self.assertTrue(self.row(self.parent).module_assets)
        self.assertFalse(self.row(self.parent).module_cheques)
        self.assertEqual(self.row(self.parent).statement_locked_lines, 'refuse_file')
        self.assertEqual(self.row(self.branch).statement_locked_lines, 'refuse_file')

    def test_branch_copies_the_parent_values(self):
        self.row(self.parent).write({'module_assets': False, 'module_cheques': True})
        self.row(self.branch).unlink()
        self.migrate()
        branch = self.row(self.branch)
        self.assertFalse(branch.module_assets)
        self.assertTrue(branch.module_cheques)

    def test_is_idempotent(self):
        self.row(self.branch).unlink()
        self.migrate()
        branch = self.row(self.branch)
        branch.write({'module_budgets': False})
        before = self.settings.search_count([])
        self.migrate()
        self.assertEqual(self.settings.search_count([]), before)
        self.assertFalse(self.row(self.branch).module_budgets)

    def test_fresh_install_does_nothing(self):
        self.row(self.branch).unlink()
        self.migrate(version=None)
        self.assertFalse(self.row(self.branch))
