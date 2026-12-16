# Part of Odoo. See LICENSE file for full copyright and licensing details.
import importlib.util
from pathlib import Path

from odoo.tests import tagged

from .test_finance_recurring_cron import RecurringCase

MIGRATION = Path(__file__).parents[1] / 'migrations' / '19.0.1.17.0' / 'end-recurring.py'


def migrate(cr, version):
    spec = importlib.util.spec_from_file_location('end_recurring', MIGRATION)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    migration.migrate(cr, version)


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceRecurringMigration(RecurringCase):
    def test_existing_schedules_are_preserved_on_upgrade_only(self):
        periodic = self.draft_entry(auto_post='yearly')
        once = self.draft_entry(auto_post='at_date')
        unchanged = self.draft_entry()
        unchanged.with_user(self.manager).auto_post = 'monthly'
        (periodic | once)._liwan_schedule_write({'liwan_recurring_author_id': False})
        settings = self.env['liwan.finance.settings']._liwan_row(self.company)
        settings.write({'module_recurring': False})
        migrate(self.env.cr, False)
        self.assertFalse(settings.module_recurring)
        self.assertFalse(periodic.liwan_recurring_author_id)
        for _ in range(2):
            migrate(self.env.cr, '19.0.1.16.0')
            self.env.invalidate_all()
            self.assertTrue(settings.module_recurring)
            self.assertEqual(once.liwan_recurring_author_id, once.create_uid)
            self.assertEqual(periodic.liwan_recurring_author_id, periodic.create_uid)
            self.assertEqual(unchanged.liwan_recurring_author_id, self.manager)
