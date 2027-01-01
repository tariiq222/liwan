# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The feature of the website connection and the two 19.0.1.8.0 scripts that go with it."""
import importlib.util
from pathlib import Path

from psycopg2.extras import Json

from odoo.exceptions import UserError
from odoo.tests import tagged

from .test_integration_keys_auth import BOUND_MODEL, IntegrationKeyCase

MIGRATIONS = Path(__file__).parents[1] / 'migrations' / '19.0.1.8.0'
PREVIOUS = '19.0.1.7.0'
PARENT, KEY = 'integrations.enabled', 'integrations.sites'


def load_migration(filename):
    spec = importlib.util.spec_from_file_location(filename.replace('-', '_'), MIGRATIONS / f'{filename}.py')
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


@tagged('post_install', '-at_install', 'liwan')
class TestSitesFeatureMigration(IntegrationKeyCase):

    def setUp(self):
        super().setUp()
        self.grant = load_migration('post-grant-sites-feature')
        self.check = load_migration('end-publishable-keys-site-bound')
        self.tenant_profile = self.env.ref('liwan_platform.tenant_profile')

    def seed(self, features, post_trial_features=None, retained_read_features=()):
        # The policy write guard admits trusted operators only; the migration itself runs on the raw table.
        self.env.flush_all()
        self.env.cr.execute(
            'UPDATE liwan_tenant_profile SET features = %s, post_trial_features = %s, retained_read_features = %s WHERE id = %s',
            [Json(features), None if post_trial_features is None else Json(post_trial_features),
             Json(list(retained_read_features)), self.tenant_profile.id],
        )

    def migrate(self, version=PREVIOUS):
        self.grant.migrate(self.env.cr, version)
        self.env.cr.execute(
            'SELECT features, post_trial_features, retained_read_features FROM liwan_tenant_profile WHERE id = %s',
            [self.tenant_profile.id],
        )
        return self.env.cr.fetchone()

    def test_the_feature_is_a_module_of_the_integrations(self):
        definition = self.env['liwan.feature.registry']._liwan_feature_map()[KEY]
        self.assertEqual((definition['owner'], definition['parent']), ('liwan_integrations_sa', PARENT))

    def test_the_sites_feature_follows_integrations_in_the_three_lists(self):
        self.seed({PARENT: True}, {PARENT: False}, [PARENT])
        self.assertEqual(self.migrate(), ({PARENT: True, KEY: True}, {PARENT: False, KEY: False}, [PARENT, KEY]))
        self.seed({PARENT: False}, {PARENT: True})
        self.assertEqual(self.migrate(), ({PARENT: False, KEY: False}, {PARENT: True, KEY: True}, []))
        self.seed({}, None, ['tasks.enabled'])
        self.assertEqual(self.migrate(), ({KEY: False}, None, ['tasks.enabled']))

    def test_a_stored_value_is_never_replaced_and_a_second_run_changes_nothing(self):
        kept = ({PARENT: True, KEY: False}, {PARENT: True, KEY: False}, [KEY, PARENT])
        self.seed(*kept)
        self.assertEqual(self.migrate(), kept)
        self.seed({PARENT: True}, {PARENT: True}, [PARENT])
        granted = self.migrate()
        self.assertEqual(self.migrate(), granted)

    def test_a_fresh_install_runs_nothing(self):
        self.seed({PARENT: True}, None, [PARENT])
        self.assertEqual(self.migrate(version=None), ({PARENT: True}, None, [PARENT]))

    def test_a_publishable_key_left_on_another_model_stops_the_upgrade(self):
        self.make_key()
        key, _value = self.make_publishable()
        self.env.flush_all()
        self.check.migrate(self.env.cr, PREVIOUS)
        self.env.cr.execute(
            'UPDATE liwan_integration_key SET bound_model = %s, bound_res_id = %s, scopes = %s WHERE id = %s',
            [BOUND_MODEL, self.intake.id, Json(['test_keys.bound']), key.id],
        )
        with self.assertRaisesRegex(UserError, rf'\b{key.id} \({key.name}\)'):
            self.check.migrate(self.env.cr, PREVIOUS)
        self.check.migrate(self.env.cr, None)
