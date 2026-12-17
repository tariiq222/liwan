# Part of Odoo. See LICENSE file for full copyright and licensing details.
import importlib.util
from pathlib import Path
from unittest.mock import patch

from odoo.tests import tagged

from .test_finance_recurring_cron import RecurringCase

MIGRATION = Path(__file__).parents[1] / 'migrations' / '19.0.1.21.0' / 'end-recurring.py'


def migrate(cr, version):
    spec = importlib.util.spec_from_file_location('end_recurring', MIGRATION)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    migration.migrate(cr, version)


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceRecurringMigration(RecurringCase):
    def test_existing_schedules_are_preserved_on_upgrade_only(self):
        self.user_with('r1_mig_checker', ['finance.approvals.review', 'finance.entries.read'])
        revision = self.configure(modules={'approvals': True})['revision']
        self.assertEqual(self.api('POST', '/api/v1/finance/approval-processes/entry/default', json={'revision': revision}).status_code, 201)
        self.configure(policy={'entry': {'approval': 'always', 'segregation': 'off'}})
        periodic = self.draft_entry(auto_post='yearly')
        once = self.draft_entry(auto_post='at_date')
        unchanged = self.draft_entry()
        unchanged.with_user(self.manager).auto_post = 'monthly'
        frozen = self.draft_entry(auto_post='monthly')
        frozen_detail = self.api('GET', f'/api/v1/finance/entries/{frozen.id}').json()
        self.assertEqual(self.api('POST', f'/api/v1/finance/entries/{frozen.id}/approval/submit', json={
            'document_revision': frozen_detail['approval']['document_revision'],
        }).status_code, 201)
        frozen_rev = frozen.liwan_control_revision
        system = self.draft_entry().with_user(self.manager).copy({'date': self.today, 'ref': 'SYSTEM-SCHEDULED'})
        system.with_user(self.manager).auto_post = 'at_date'
        (periodic | once | system)._liwan_schedule_write({'liwan_recurring_author_id': False})
        self.env.cr.execute('UPDATE account_move SET liwan_recurring_author_id = NULL WHERE id = %s', (frozen.id,))
        self.env.invalidate_all()
        settings = self.env['liwan.finance.settings']._liwan_row(self.company)
        settings.write({'module_recurring': False})
        migrate(self.env.cr, False)
        self.assertFalse(settings.module_recurring)
        self.assertFalse(periodic.liwan_recurring_author_id)
        move_type = type(self.env['account.move'])
        original = move_type._liwan_system_scheduled

        def system_scheduled(move):
            return move.ref == 'SYSTEM-SCHEDULED' or original(move)

        for _ in range(2):
            with patch.object(move_type, '_liwan_system_scheduled', system_scheduled):
                migrate(self.env.cr, '19.0.1.20.0')
            self.env.invalidate_all()
            self.assertTrue(settings.module_recurring)
            self.assertEqual(once.liwan_recurring_author_id, once.create_uid)
            self.assertEqual(periodic.liwan_recurring_author_id, periodic.create_uid)
            self.assertEqual(frozen.liwan_recurring_author_id, frozen.create_uid)
            self.assertEqual(frozen.liwan_control_revision, frozen_rev)
            self.assertEqual(unchanged.liwan_recurring_author_id, self.manager)
            self.assertEqual((system.create_uid, system.liwan_recurring_author_id), (self.manager, self.env.ref('base.user_root')))
