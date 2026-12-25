# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The 19.0.1.31.0 migration: a tenant that holds HR keeps leave when it becomes the ``hr.leave`` module."""
import importlib.util
from pathlib import Path

from psycopg2.extras import Json

from odoo.tests import TransactionCase, tagged

SCRIPT = Path(__file__).parents[1] / 'migrations' / '19.0.1.31.0' / 'post-leave-feature.py'
PREVIOUS = '19.0.1.30.0'
OTHERS = {'hr.payroll': False, 'users.limit': None}


@tagged('post_install', '-at_install', 'liwan')
class TestLeaveFeatureMigration(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        spec = importlib.util.spec_from_file_location('post_leave_feature', SCRIPT)
        cls.migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.migration)
        cls.tenant_profile = cls.env['liwan.tenant.profile'].search([], limit=1)

    def migrated(self, features, post_trial_features=None, retained=(), version=PREVIOUS):
        """The three feature lists after the script ran twice over a tenant that stored these."""
        # The policy write guard admits trusted operators only; the migration itself runs on the raw table.
        self.env.cr.execute(
            'UPDATE liwan_tenant_profile SET features = %s, post_trial_features = %s, retained_read_features = %s WHERE id = %s',
            [Json(features), None if post_trial_features is None else Json(post_trial_features), Json(list(retained)), self.tenant_profile.id],
        )
        self.migration.migrate(self.env.cr, version)
        self.migration.migrate(self.env.cr, version)
        self.tenant_profile.invalidate_recordset()
        profile = self.tenant_profile
        return profile.features, profile.post_trial_features, profile.retained_read_features

    def assert_no_trial_policy_stored(self):
        """The ORM reads SQL NULL and an empty JSON value alike as ``False``; a tenant without a trial stores SQL NULL."""
        self.env.cr.execute('SELECT post_trial_features IS NULL FROM liwan_tenant_profile WHERE id = %s', [self.tenant_profile.id])
        self.assertEqual(self.env.cr.fetchone(), (True,))

    def test_a_tenant_with_hr_keeps_leave_over_a_closed_value(self):
        # The registry load may have closed the unknown key before the script ran.
        stored = {**OTHERS, 'hr.enabled': True, 'hr.leave': False}
        self.assertEqual(
            self.migrated(stored, stored, ['tasks.enabled', 'hr.enabled']),
            ({**stored, 'hr.leave': True}, {**stored, 'hr.leave': True}, ['tasks.enabled', 'hr.enabled', 'hr.leave']),
        )

    def test_a_tenant_whose_trial_alone_holds_hr_keeps_leave_for_the_trial(self):
        features, post_trial, retained = self.migrated({**OTHERS, 'hr.enabled': True}, {**OTHERS, 'hr.enabled': False})
        self.assertEqual((features['hr.leave'], post_trial['hr.leave'], retained), (True, False, []))

    def test_a_retained_hr_keeps_leave_for_reading_only(self):
        features, post_trial, retained = self.migrated({**OTHERS, 'hr.enabled': False}, retained=['hr.enabled'])
        self.assertEqual((features['hr.leave'], post_trial, retained), (False, False, ['hr.enabled', 'hr.leave']))
        self.assert_no_trial_policy_stored()

    def test_a_tenant_without_hr_and_a_fresh_install_are_unchanged(self):
        self.assertEqual(self.migrated(OTHERS, None, ['tasks.enabled']), (OTHERS, False, ['tasks.enabled']))
        self.assert_no_trial_policy_stored()
        self.assertEqual(self.migrated({'hr.enabled': True}, None, version=False)[0], {'hr.enabled': True})
