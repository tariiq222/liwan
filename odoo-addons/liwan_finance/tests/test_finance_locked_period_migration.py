# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The 19.0.1.15.0 migration ensures settings records exist and sets liwan_opening_date on existing assets with
non-zero init_entry depreciation lines."""
import importlib.util
from pathlib import Path

from odoo.tests import tagged

from .oca_common import LiwanFinanceOcaCase

MIGRATION = Path(__file__).parents[1] / 'migrations' / '19.0.1.15.0' / 'post-locked-period-settings.py'
PREVIOUS_VERSION = '19.0.1.14.0'


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceLockedPeriodMigration(LiwanFinanceOcaCase):

    def migrate(self, version=PREVIOUS_VERSION):
        spec = importlib.util.spec_from_file_location('post_locked_period_settings', MIGRATION)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        migration.migrate(self.env.cr, version)
        self.env.invalidate_all()

    def test_sets_opening_date_on_nonzero_init_entry_assets_and_leaves_zero_and_ordinary_empty(self):
        profile = self.asset_profile(self.company)
        # Create an opening-balance asset, then clear the column in SQL to simulate a pre-1.15.0 row whose
        # non-zero init_entry lines predate liwan_opening_date (the model invariant refuses clearing it via ORM).
        legacy = self.env['account.asset'].with_company(self.company).create({
            'profile_id': profile.id, 'name': 'Legacy Opening', 'purchase_value': 12000,
            'date_start': '2024-01-01', 'liwan_opening_date': '2025-12-31',
        })
        legacy.validate()
        self.env.cr.execute('UPDATE account_asset SET liwan_opening_date = NULL WHERE id = %s', (legacy.id,))
        self.env['account.asset'].invalidate_model()

        # Carry-forward asset has only zero-amount init_entry lines: must stay ordinary (no opening_date).
        self.company.fiscalyear_lock_date = '2025-12-31'
        carried = self.env['account.asset'].with_company(self.company).create({
            'profile_id': profile.id, 'name': 'Carried Forward', 'purchase_value': 12000, 'date_start': '2024-01-01',
        })
        carried.validate()

        # Ordinary open asset with no init_entry lines: must stay ordinary.
        ordinary = self.env['account.asset'].with_company(self.company).create({
            'profile_id': profile.id, 'name': 'Ordinary Open', 'purchase_value': 12000, 'date_start': '2026-01-01',
        })
        ordinary.validate()

        self.migrate()
        self.assertEqual(legacy.liwan_opening_date.isoformat(), '2025-12-31')
        self.assertFalse(carried.liwan_opening_date)
        self.assertFalse(ordinary.liwan_opening_date)

        # Idempotent: re-running does not overwrite an existing opening_date.
        legacy.write({'liwan_opening_date': '2026-06-30'})
        self.migrate()
        self.assertEqual(legacy.liwan_opening_date.isoformat(), '2026-06-30')

    def test_ensures_missing_settings_records_and_skips_fresh_install(self):
        parent = self.env['res.company'].create({'name': 'AS0 Migration Parent'})
        branch = self.env['res.company'].create({'name': 'AS0 Migration Branch', 'parent_id': parent.id})
        settings = self.env['liwan.finance.settings']
        settings.search([('company_id', 'in', (parent | branch).ids)]).unlink()

        self.migrate(version=None)
        self.assertFalse(settings.search([('company_id', 'in', (parent | branch).ids)]))

        self.migrate()
        parent_row = settings.search([('company_id', '=', parent.id)])
        branch_row = settings.search([('company_id', '=', branch.id)])
        self.assertEqual((parent_row.locked_depreciation, parent_row.locked_bill_date), ('carry_forward', 'first_open_period'))
        self.assertEqual((branch_row.locked_depreciation, branch_row.locked_bill_date), ('carry_forward', 'first_open_period'))
