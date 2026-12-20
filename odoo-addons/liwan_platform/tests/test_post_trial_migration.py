# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The 19.0.1.17.0 migration: the post-trial fallback leaves the tenant profile without a change of access."""
import importlib.util
from datetime import timedelta
from pathlib import Path

from psycopg2.extras import Json

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged

from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

MIGRATIONS = Path(__file__).parents[1] / 'migrations' / '19.0.1.17.0'
PREVIOUS = '19.0.1.16.0'
CRON_RECORDS = ('ir_cron_apply_post_trial', 'ir_cron_apply_post_trial_ir_actions_server')
FALLBACK_DIGEST = 'b' * 64
TRIAL_DIGEST = 'a' * 64
LEDGER_LIVE = {'ai.balance.granted': 190, 'ai.allowance.trial': 0, 'ai.allowance.monthly': 12}
LEDGER_FALLBACK = {'ai.balance.granted': 7, 'ai.allowance.trial': 7, 'ai.allowance.monthly': 7}


def _load(name):
    spec = importlib.util.spec_from_file_location(name.replace('-', '_').removesuffix('.py'), MIGRATIONS / name)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@tagged('post_install', '-at_install', 'liwan')
class TestRetirePostTrial(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.pre = _load('pre-refuse_unsettled_trial.py')
        cls.post = _load('post-retire_post_trial.py')
        cls.service = cls.env['liwan.entitlement.service'].sudo()
        cls.record = cls.env.ref('liwan_platform.tenant_profile')
        cls.record._liwan_initialize_legacy_policy(cls.env['liwan.feature.registry']._liwan_installed_module_ids())
        cls.operator = cls.record.with_context(**{OPERATOR_CONTEXT: True})
        cls.operator.write({'commercial_revision_id': 'trial-revision', 'commercial_digest': TRIAL_DIGEST})

    def _old_schema(self, trial_ends_at, fallback=None, digest=FALLBACK_DIGEST):
        """The columns the previous version carried, as an upgraded database still holds them (DDL rolls back with the test)."""
        self.env.cr.execute(
            'ALTER TABLE liwan_tenant_profile ADD COLUMN trial_ends_at timestamp, ADD COLUMN post_trial_features jsonb, '
            'ADD COLUMN post_trial_modules jsonb, ADD COLUMN post_trial_digest varchar',
        )
        self.env.cr.execute(
            'UPDATE liwan_tenant_profile SET trial_ends_at = %s, post_trial_features = %s, post_trial_digest = %s WHERE id = %s',
            [trial_ends_at, Json(fallback) if fallback is not None else None, digest, self.record.id],
        )
        self.record.invalidate_recordset()

    def _fallback(self):
        return {**self.record.features, 'storage.limit_mb': 0}

    def _lapsed(self):
        return fields.Datetime.now() - timedelta(minutes=1)

    def _upgrade(self):
        self.pre.migrate(self.env.cr, PREVIOUS)
        self.post.migrate(self.env.cr, PREVIOUS)
        self.record.invalidate_recordset()

    def _state(self):
        return (self.record.features, self.record.retained_read_features, self.record.commercial_digest,
                self.record.commercial_revision_id, self.record.commercial_valid_until, self.record.status)

    def test_a_trial_that_ended_without_its_fallback_gets_the_fallback_it_was_already_served(self):
        fallback = self._fallback()
        self._old_schema(self._lapsed(), fallback)
        self._upgrade()
        self.assertEqual(self.record.features, fallback)
        self.assertEqual(self.service._liwan_limit_value('storage.limit_mb'), 0)
        self.assertEqual(self.record.commercial_digest, FALLBACK_DIGEST)
        self.assertEqual(self.record.commercial_revision_id, 'trial-revision')
        self.assertFalse(self.record.commercial_valid_until)
        self.assertTrue(self.service._liwan_excess_is_settled())

    def test_the_live_ai_ledger_survives_and_the_fallback_ledger_does_not(self):
        if 'ai.balance.granted' not in self.service._liwan_registry()._liwan_feature_map():
            self.skipTest('requires the registered AI entitlement addon')
        self.operator.write({'features': {**self.record.features, **LEDGER_LIVE}})
        self._old_schema(self._lapsed(), {**self._fallback(), **LEDGER_FALLBACK})
        self._upgrade()
        self.assertEqual({key: self.record.features[key] for key in LEDGER_LIVE}, LEDGER_LIVE)
        self.assertEqual(self.record.features['storage.limit_mb'], 0)

    def test_a_lapsed_tenant_stays_suspended_and_retains_what_it_keeps_but_not_the_trial_grant(self):
        closed = {key for key, value in self.record.features.items() if value is True}
        self.assertTrue(closed)
        trial_only, kept = sorted(closed)[0], sorted(closed)[1:]
        self.operator.write({'status': 'suspended', 'suspension_reason': 'non_payment'})
        self.env.cr.execute('UPDATE liwan_tenant_profile SET retained_read_features = %s WHERE id = %s', [Json(['already.kept']), self.record.id])
        fallback = {**self.record.features, trial_only: False}
        self._old_schema(self._lapsed(), fallback)
        self._upgrade()
        self.assertEqual((self.record.status, self.record.suspension_reason), ('suspended', 'non_payment'))
        retained = self.record.retained_read_features
        self.assertEqual(retained[0], 'already.kept')
        self.assertTrue(set(kept) <= set(retained))
        self.assertNotIn(trial_only, retained)

    def test_a_running_trial_keeps_the_policy_it_holds(self):
        self._old_schema(fields.Datetime.now() + timedelta(days=3), self._fallback())
        before = self._state()
        self._upgrade()
        self.assertEqual(self._state(), before)

    def test_a_workspace_whose_fallback_was_already_applied_changes_nothing(self):
        self.operator.write({'features': self._fallback(), 'commercial_digest': FALLBACK_DIGEST})
        self._old_schema(None, None, None)
        before = self._state()
        self._upgrade()
        self.assertEqual(self._state(), before)

    def test_a_lapsed_trial_without_a_fallback_is_refused_before_anything_changes(self):
        self._old_schema(self._lapsed(), None, None)
        before = self._state()
        with self.assertRaises(UserError):
            self.pre.migrate(self.env.cr, PREVIOUS)
        self.assertEqual(self._state(), before)

    def test_the_cron_and_its_server_action_are_removed(self):
        self._old_schema(None, None, None)
        cron = self.env['ir.cron'].create({
            'name': 'Apply the tenant\'s post-trial policy', 'model_id': self.env['ir.model']._get_id('liwan.tenant.profile'),
            'state': 'code', 'code': 'pass', 'user_id': self.env.ref('base.user_root').id,
        })
        action = cron.ir_actions_server_id
        for name, record in zip(CRON_RECORDS, (cron, action), strict=True):
            self.env['ir.model.data'].create({
                'module': 'liwan_platform', 'name': name, 'model': record._name, 'res_id': record.id, 'noupdate': True,
            })
        self._upgrade()
        for name in CRON_RECORDS:
            self.assertFalse(self.env.ref(f'liwan_platform.{name}', raise_if_not_found=False))
        self.assertFalse(cron.exists())
        self.assertFalse(action.exists())

    def test_a_database_that_never_had_the_trial_columns_has_nothing_to_settle(self):
        before = self._state()
        self._upgrade()
        self.assertEqual(self._state(), before)

    def test_a_fresh_install_runs_nothing(self):
        before = self._state()
        self.pre.migrate(self.env.cr, False)
        self.post.migrate(self.env.cr, False)
        self.assertEqual(self._state(), before)
