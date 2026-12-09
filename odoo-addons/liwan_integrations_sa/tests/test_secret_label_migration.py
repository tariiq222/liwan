# Part of Odoo. See LICENSE file for full copyright and licensing details.
import importlib.util
from pathlib import Path
from unittest.mock import patch

from cryptography.fernet import Fernet

from odoo.tests import TransactionCase, tagged

from odoo.addons.liwan_core.models import secret_box
from odoo.addons.liwan_integrations_sa.models.constants import SECRET_PURPOSE

PREVIOUS = '19.0.1.3.0'
MIGRATION = Path(__file__).parents[1] / 'migrations' / '19.0.1.3.1' / 'post-label-connection-secrets.py'


@tagged('post_install', '-at_install', 'liwan')
class TestSecretLabelMigration(TransactionCase):
    def setUp(self):
        super().setUp()
        spec = importlib.util.spec_from_file_location('post_label_connection_secrets', MIGRATION)
        self.migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.migration)
        key = Fernet.generate_key().decode()
        self.enterContext(patch.dict('os.environ', {secret_box.KEYS_ENV: f'k1:{key}', secret_box.KEY_ID_ENV: 'k1'}))
        self.connection = self.env['liwan.integration.connection'].create({
            'provider': 'meta', 'external_id': '123456789012345', 'state': 'disabled',
        })

    def store_unlabelled(self, token):
        return self.env['liwan.integration.secret'].create({
            'connection_id': self.connection.id, 'name': 'handshake', 'value_enc': token,
        })

    def test_migration_labels_the_stored_secret_of_a_disabled_connection_and_is_idempotent(self):
        labelled = secret_box.encrypt(self.env, SECRET_PURPOSE, 'handshake fixture')
        secret = self.store_unlabelled(labelled.removeprefix('k1.'))
        for _ in range(2):
            self.migration.migrate(self.env.cr, PREVIOUS)
            secret.invalidate_recordset(['value_enc'])
            self.assertTrue(secret.value_enc.startswith('k1.'))
            self.assertEqual(secret.value_enc, labelled)
            self.assertEqual(self.connection._liwan_secret('handshake'), 'handshake fixture')

    def test_migration_raises_when_the_k1_key_cannot_open_the_token(self):
        token = Fernet(Fernet.generate_key()).encrypt(b'unrelated master fixture').decode()
        secret = self.store_unlabelled(token)
        with self.assertRaisesRegex(RuntimeError, r'liwan\.integration\.secret\.value_enc.*\bk1\b'):
            self.migration.migrate(self.env.cr, PREVIOUS)
        secret.invalidate_recordset(['value_enc'])
        self.assertEqual(secret.value_enc, token)
