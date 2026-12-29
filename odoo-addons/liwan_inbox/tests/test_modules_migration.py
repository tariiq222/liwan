# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The modules of the application, their starting packages, and the 19.0.1.35.0 migration of the tenant profile."""
import importlib.util
from pathlib import Path

from psycopg2.extras import Json

from odoo.tests import TransactionCase, new_test_user, tagged

MIGRATIONS = Path(__file__).parents[1] / 'migrations' / '19.0.1.35.0'
PREVIOUS = '19.0.1.34.0'
MODULES = {'inbox.whatsapp', 'inbox.tiktok', 'inbox.team', 'inbox.automation', 'inbox.campaigns',
           'inbox.catalog', 'inbox.flows', 'inbox.reports'}


def load_migration(filename):
    spec = importlib.util.spec_from_file_location(filename.replace('-', '_'), MIGRATIONS / f'{filename}.py')
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


@tagged('post_install', '-at_install', 'liwan')
class TestInboxModuleRegistry(TransactionCase):
    def test_modules_and_starting_packages(self):
        registry = self.env['liwan.feature.registry']
        self.assertEqual(set(registry._liwan_feature_children('inbox.enabled')), MODULES)
        for key in MODULES:
            self.assertEqual(registry._liwan_feature_requires(key), (), key)
        presets = {p['id']: set(p['features']) for p in registry._liwan_feature_presets('inbox.enabled')}
        self.assertEqual(list(presets), ['reply', 'service', 'selling', 'full'])
        self.assertEqual(presets['reply'], {'inbox.whatsapp'})
        self.assertEqual(presets['service'], {'inbox.whatsapp', 'inbox.team', 'inbox.automation', 'inbox.reports'})
        self.assertEqual(presets['selling'], {'inbox.whatsapp', 'inbox.tiktok', 'inbox.automation', 'inbox.campaigns', 'inbox.catalog'})
        self.assertEqual(presets['full'], MODULES)


@tagged('post_install', '-at_install', 'liwan')
class TestInboxModulesMigration(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.remove_templates = load_migration('pre-remove-inbox-templates-feature')
        cls.grant_modules = load_migration('post-grant-channel-and-team-modules')
        # A TikTok channel is created under the full first policy; each case then stores the lists it migrates.
        cls.tenant_profile = cls.env['liwan.tenant.profile']._liwan_initialize_legacy_policy(
            cls.env['liwan.feature.registry']._liwan_installed_module_ids(),
        )
        cls.settings = cls.env['liwan.inbox.settings']._get_for_company()

    def setUp(self):
        super().setUp()
        self.env.flush_all()
        self.env.cr.execute('DELETE FROM liwan_inbox_department')
        self.env.cr.execute('DELETE FROM liwan_inbox_agent')
        self.env.invalidate_all()

    def seed(self, features, post_trial_features=None, retained_read_features=()):
        # The policy write guard admits trusted operators only; the migration itself runs on the raw table.
        self.env.cr.execute(
            'UPDATE liwan_tenant_profile SET features = %s, post_trial_features = %s, retained_read_features = %s WHERE id = %s',
            [Json(features), None if post_trial_features is None else Json(post_trial_features),
             Json(list(retained_read_features)), self.tenant_profile.id],
        )

    def stored(self):
        self.env.cr.execute(
            'SELECT features, post_trial_features, retained_read_features FROM liwan_tenant_profile WHERE id = %s',
            [self.tenant_profile.id],
        )
        return self.env.cr.fetchone()

    def migrate(self, migration, version=PREVIOUS):
        self.env.flush_all()
        migration.migrate(self.env.cr, version)
        return self.stored()

    def make_department(self):
        self.env['liwan.inbox.department'].create({'name': 'Migration department'})

    def make_tiktok_channel(self):
        connection = self.env['liwan.integration.connection'].create({'provider': 'tiktok', 'external_id': 'migration-open-id'})
        self.env['liwan.inbox.channel'].create({'name': 'Migration TikTok', 'kind': 'tiktok', 'connection_id': connection.id})

    def make_agent(self, **values):
        user = new_test_user(self.env, login='inbox_migration_agent', groups='base.group_user')
        return self.env['liwan.inbox.agent'].create({'user_id': user.id, 'company_id': self.env.company.id, **values})

    # the retired key

    def test_templates_key_leaves_every_list_and_the_rest_stays(self):
        self.seed(
            {'inbox.enabled': True, 'inbox.whatsapp': False, 'inbox.templates': True},
            {'inbox.enabled': True, 'inbox.templates': False},
            ['inbox.templates', 'inbox.enabled'],
        )
        expected = ({'inbox.enabled': True, 'inbox.whatsapp': False}, {'inbox.enabled': True}, ['inbox.enabled'])
        self.assertEqual(self.migrate(self.remove_templates), expected)
        self.assertEqual(self.migrate(self.remove_templates), expected)

    # the two new keys

    def test_an_unused_database_gets_both_keys_off(self):
        self.seed({'inbox.enabled': True}, None, ['inbox.enabled'])
        features, post_trial, retained = self.migrate(self.grant_modules)
        self.assertEqual(features, {'inbox.enabled': True, 'inbox.tiktok': False, 'inbox.team': False})
        self.assertIsNone(post_trial)
        self.assertEqual(retained, ['inbox.enabled'])

    def test_used_modules_follow_the_application(self):
        self.make_department()
        self.make_tiktok_channel()
        self.seed({'inbox.enabled': True}, {'inbox.enabled': False})
        features, post_trial, _retained = self.migrate(self.grant_modules)
        self.assertEqual(features, {'inbox.enabled': True, 'inbox.tiktok': True, 'inbox.team': True})
        self.assertEqual(post_trial, {'inbox.enabled': False, 'inbox.tiktok': False, 'inbox.team': False})

    def test_a_retained_application_retains_what_it_uses(self):
        self.make_department()
        self.seed({'inbox.enabled': False}, None, ['inbox.enabled'])
        features, _post_trial, retained = self.migrate(self.grant_modules)
        self.assertEqual(features, {'inbox.enabled': False, 'inbox.tiktok': False, 'inbox.team': False})
        self.assertEqual(retained, ['inbox.enabled', 'inbox.team'])
        self.assertEqual(self.migrate(self.grant_modules)[2], retained)

    def test_every_team_signal_counts(self):
        def unavailable_agent():
            self.make_agent(available=False)

        def agent_with_a_shift():
            agent = self.make_agent()
            self.env['liwan.inbox.hours.range'].create({'agent_id': agent.id, 'weekday': 0, 'start_minute': 540, 'end_minute': 1020})

        signals = {
            'unavailable agent': unavailable_agent,
            'agent shift': agent_with_a_shift,
            'assignment policy': lambda: self.settings.write({'assignment_policy': 'round_robin'}),
            'agent shifts on': lambda: self.settings.write({'agent_shifts_enabled': True}),
            'unavailable release': lambda: self.settings.write({'unavailable_release': 'release'}),
        }
        for name, arrange in signals.items():
            with self.subTest(signal=name), self.env.cr.savepoint() as savepoint:
                self.seed({'inbox.enabled': True})
                arrange()
                self.assertIs(self.migrate(self.grant_modules)[0]['inbox.team'], True)
                savepoint.rollback()
                self.env.invalidate_all()

    def test_an_available_agent_is_no_team_signal(self):
        self.make_agent()
        self.seed({'inbox.enabled': True})
        self.assertIs(self.migrate(self.grant_modules)[0]['inbox.team'], False)

    def test_a_second_run_keeps_what_an_operator_changed(self):
        self.make_department()
        self.seed({'inbox.enabled': True})
        self.assertIs(self.migrate(self.grant_modules)[0]['inbox.team'], True)
        self.seed({'inbox.enabled': True, 'inbox.tiktok': False, 'inbox.team': False})
        self.assertIs(self.migrate(self.grant_modules)[0]['inbox.team'], False)

    def test_fresh_install_runs_no_update(self):
        self.make_department()
        lists = ({'inbox.enabled': True, 'inbox.templates': True}, {'inbox.templates': True}, ['inbox.enabled', 'inbox.templates'])
        self.seed(*lists)
        self.assertEqual(self.migrate(self.remove_templates, version=False), lists)
        self.assertEqual(self.migrate(self.grant_modules, version=False), lists)
