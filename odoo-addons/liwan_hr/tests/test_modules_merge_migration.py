# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Both upgrade paths validate before the frozen leave migration and remove its keys before registry hooks."""
import importlib.util
from pathlib import Path

from psycopg2.extras import Json

from odoo.tests import TransactionCase, tagged

MIGRATIONS = Path(__file__).parents[1] / 'migrations'
LEAVE = 'hr.leave'
CUSTODY = 'hr.custody'
OTHER = {'hr.payroll': False, 'users.limit': None}


def load_migration(version, filename):
    spec = importlib.util.spec_from_file_location(filename.replace('-', '_'), MIGRATIONS / version / filename)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


@tagged('post_install', '-at_install', 'liwan')
class TestModulesMergeMigration(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.validate = load_migration('19.0.1.32.0', 'pre-validate-modules.py')
        cls.merge = load_migration('19.0.1.32.0', 'post-merge-modules.py')
        cls.frozen = load_migration('19.0.1.31.0', 'post-leave-feature.py')
        cls.tenant_profile = cls.env['liwan.tenant.profile'].search([], limit=1)

    def store(self, features, post_trial=None, retained=()):
        self.env.cr.execute(
            '''UPDATE liwan_tenant_profile
                  SET features = %s, post_trial_features = %s, retained_read_features = %s,
                      commercial_digest = 'original-policy', post_trial_digest = 'original-fallback'
                WHERE id = %s''',
            [Json(features), None if post_trial is None else Json(post_trial), Json(list(retained)), self.tenant_profile.id],
        )

    def snapshot(self):
        self.env.cr.execute(
            '''SELECT features, post_trial_features, retained_read_features, commercial_digest, post_trial_digest
                 FROM liwan_tenant_profile WHERE id = %s''', [self.tenant_profile.id],
        )
        return self.env.cr.fetchone()

    def upgrade(self, *, direct=False, version='19.0.1.31.1'):
        # Odoo runs every pre script, then all post scripts in ascending version order.
        self.validate.migrate(self.env.cr, version)
        if direct:
            self.frozen.migrate(self.env.cr, version)
        self.merge.migrate(self.env.cr, version)
        once = self.snapshot()
        self.validate.migrate(self.env.cr, version)
        self.merge.migrate(self.env.cr, version)
        self.assertEqual(self.snapshot(), once, 'the migration must be idempotent')
        self.assertEqual(once[3:], ('original-policy', 'original-fallback'))
        return once[:3]

    def test_current_and_direct_older_upgrades_remove_closed_keys(self):
        for direct in (False, True):
            with self.subTest(direct=direct):
                self.store({**OTHER, 'hr.enabled': True, 'hr.expenses': True, LEAVE: False, CUSTODY: False})
                self.assertEqual(
                    self.upgrade(direct=direct, version='19.0.1.30.0' if direct else '19.0.1.31.1'),
                    ({**OTHER, 'hr.enabled': True, 'hr.expenses': True}, None, []),
                )

    def test_trial_only_grants_end_with_the_trial_and_no_trial_stays_null(self):
        self.store({'hr.enabled': True, LEAVE: True, 'hr.expenses': True, CUSTODY: True},
                   {'hr.enabled': False, LEAVE: False, 'hr.expenses': False, CUSTODY: False})
        self.assertEqual(self.upgrade(),
                         ({'hr.enabled': True, 'hr.expenses': True}, {'hr.enabled': False, 'hr.expenses': False}, []))
        self.store(OTHER)
        self.assertEqual(self.upgrade(), (OTHER, None, []))

    def test_enabled_and_retained_parents_preserve_the_readable_base(self):
        for parent_on, parent_retained in ((True, []), (False, ['hr.enabled', 'hr.expenses'])):
            with self.subTest(parent_on=parent_on):
                policy = {**OTHER, 'hr.enabled': parent_on, 'hr.expenses': parent_on, LEAVE: False, CUSTODY: False}
                self.store(policy, policy, ['tasks.enabled', LEAVE, *parent_retained, CUSTODY])
                kept = {**OTHER, 'hr.enabled': parent_on, 'hr.expenses': parent_on}
                self.assertEqual(self.upgrade(), (kept, kept, ['tasks.enabled', *parent_retained]))

    def test_validation_refuses_impossible_writes_and_reads_before_any_change(self):
        cases = (
            ({'hr.enabled': False, LEAVE: True}, None, [], 'features', LEAVE),
            ({'hr.enabled': False, LEAVE: True}, None, ['hr.enabled'], 'features', LEAVE),
            ({'hr.enabled': True}, {'hr.enabled': False, LEAVE: True}, [], 'post_trial_features', LEAVE),
            ({'hr.enabled': False}, None, [LEAVE], 'features', LEAVE),
            ({'hr.enabled': True}, {'hr.enabled': False}, [LEAVE], 'post_trial_features', LEAVE),
            ({'hr.expenses': False, CUSTODY: True}, None, [], 'features', CUSTODY),
            ({'hr.expenses': True}, {'hr.expenses': False, CUSTODY: True}, [], 'post_trial_features', CUSTODY),
            ({'hr.expenses': False}, None, [CUSTODY], 'features', CUSTODY),
            ({'hr.expenses': True}, {'hr.expenses': False}, [CUSTODY], 'post_trial_features', CUSTODY),
        )
        for features, post_trial, retained, policy, key in cases:
            with self.subTest(policy=policy, key=key, retained=retained):
                self.store(features, post_trial, retained)
                before = self.snapshot()
                with self.assertRaisesRegex(ValueError, f'id={self.tenant_profile.id}, policy={policy}, {key}'):
                    self.validate.migrate(self.env.cr, '19.0.1.30.0')
                self.assertEqual(self.snapshot(), before)

    def test_direct_upgrade_validates_before_frozen_script_can_mask_invalid_leave(self):
        self.store({'hr.enabled': False, LEAVE: True})
        before = self.snapshot()
        with self.assertRaisesRegex(ValueError, f'id={self.tenant_profile.id}'):
            self.upgrade(direct=True, version='19.0.1.30.0')
        self.assertEqual(self.snapshot(), before)

    def test_a_fresh_install_changes_nothing(self):
        self.store({'hr.enabled': True})
        before = self.snapshot()
        self.validate.migrate(self.env.cr, False)
        self.merge.migrate(self.env.cr, False)
        self.assertEqual(self.snapshot(), before)
