# Part of Odoo. See LICENSE file for full copyright and licensing details.
import base64
import os
from unittest.mock import patch

from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged

from odoo.addons.liwan_core.models import secret_box

MASTER = base64.urlsafe_b64encode(b'\x07' * 32).decode()
SECOND_MASTER = base64.urlsafe_b64encode(b'\x08' * 48).decode()
RING = f'k1:{MASTER},k2:{SECOND_MASTER}'
PURPOSE = 'liwan.test.purpose'


def derived_fernet(purpose, database_uuid):
    key = HKDF(
        algorithm=hashes.SHA256(), length=32, salt=None,
        info=purpose.encode() + b':' + database_uuid.encode(),
    ).derive(base64.urlsafe_b64decode(MASTER))
    return Fernet(base64.urlsafe_b64encode(key))


@tagged('post_install', '-at_install')
class SecretBoxCase(TransactionCase):

    def setUp(self):
        super().setUp()
        patcher = patch.dict(os.environ, {secret_box.KEYS_ENV: RING, secret_box.KEY_ID_ENV: 'k1'})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.params = self.env['ir.config_parameter']
        self.uuid = self.params._get_param('database.uuid')

    def test_token_is_bound_to_the_database_uuid(self):
        token = secret_box.encrypt(self.env, PURPOSE, 'secret-value')
        key_id, fernet = token.split('.', 1)
        self.assertEqual(key_id, 'k1')
        self.assertEqual(derived_fernet(PURPOSE, self.uuid).decrypt(fernet.encode()), b'secret-value')
        self.assertEqual(secret_box.decrypt(self.env, PURPOSE, token), 'secret-value')

    def test_current_key_changes_without_losing_reads_under_the_previous_key(self):
        previous = secret_box.encrypt(self.env, PURPOSE, 'first')
        with patch.dict(os.environ, {secret_box.KEY_ID_ENV: 'k2'}):
            current = secret_box.encrypt(self.env, PURPOSE, 'second')
            self.assertTrue(current.startswith('k2.'))
            self.assertEqual(secret_box.decrypt(self.env, PURPOSE, current), 'second')
            self.assertEqual(secret_box.decrypt(self.env, PURPOSE, previous), 'first')
            with self.assertRaises(UserError):
                secret_box.decrypt(self.env, PURPOSE, current.replace('k2.', 'k1.', 1))

    def test_unknown_id_is_logged_but_not_exposed_to_the_caller(self):
        _, fernet = secret_box.encrypt(self.env, PURPOSE, 'secret-value').split('.', 1)
        with self.assertLogs(secret_box.__name__, level='WARNING') as logs:
            with self.assertRaisesRegex(UserError, r'^A stored secret cannot be decrypted with the configured key\.$'):
                secret_box.decrypt(self.env, PURPOSE, f'missing.{fernet}')
        self.assertIn('missing', logs.output[0])
        self.assertNotIn(fernet, logs.output[0])

    def test_stored_key_id_requires_a_fernet_envelope_before_reporting_a_label(self):
        token = secret_box.encrypt(self.env, PURPOSE, 'fixture value')
        _, _, body = token.partition('.')
        raw = base64.urlsafe_b64decode(body)
        wrong_version = base64.urlsafe_b64encode(b'\x81' + raw[1:]).decode()
        short_block = base64.urlsafe_b64encode(raw[:-1]).decode()
        self.assertEqual(secret_box.stored_key_id(token), 'k1')
        self.assertEqual(secret_box.stored_key_id(f'absent.{body}'), 'absent')
        for invalid in ('fixture-prefix.plaintext', f'k1.{wrong_version}', f'k1.{short_block}', body):
            self.assertIsNone(secret_box.stored_key_id(invalid))

    def test_unlabelled_token_is_not_read(self):
        fernet = derived_fernet(PURPOSE, self.uuid).encrypt(b'secret-value').decode()
        with self.assertRaises(UserError):
            secret_box.decrypt(self.env, PURPOSE, fernet)

    def test_invalid_ring_refuses_to_encrypt_or_decrypt(self):
        token = secret_box.encrypt(self.env, PURPOSE, 'secret-value')
        for case, keys, key_id in (
            ('missing keys', '', 'k1'),
            ('missing current id', RING, ''),
            ('unknown current id', RING, 'k3'),
            ('invalid id', f'K1:{MASTER}', 'K1'),
            ('duplicate id', f'k1:{MASTER},k1:{SECOND_MASTER}', 'k1'),
            ('short secret', f'k1:{MASTER},k2:eA==', 'k1'),
            ('invalid base64', f'k1:{MASTER}!', 'k1'),
            ('empty entry', f'{RING},', 'k1'),
        ):
            with self.subTest(case=case), patch.dict(os.environ, {
                secret_box.KEYS_ENV: keys, secret_box.KEY_ID_ENV: key_id,
            }):
                with self.assertRaisesRegex(UserError, r'^Secret storage is not configured\.$'):
                    secret_box.encrypt(self.env, PURPOSE, 'never stored')
                with self.assertRaisesRegex(UserError, r'^Secret storage is not configured\.$'):
                    secret_box.decrypt(self.env, PURPOSE, token)

    def test_changed_uuid_cannot_decrypt(self):
        token = secret_box.encrypt(self.env, PURPOSE, 'secret-value')
        self.params.set_param('database.uuid', 'another-database-identity')
        with self.assertRaises(UserError):
            secret_box.decrypt(self.env, PURPOSE, token)

    def test_empty_uuid_refuses_encrypt_and_decrypt(self):
        token = secret_box.encrypt(self.env, PURPOSE, 'secret-value')
        self.params.set_param('database.uuid', '')
        with self.assertRaises(UserError):
            secret_box.encrypt(self.env, PURPOSE, 'secret-value')
        with self.assertRaises(UserError):
            secret_box.decrypt(self.env, PURPOSE, token)

    def test_other_purpose_cannot_decrypt(self):
        token = secret_box.encrypt(self.env, PURPOSE, 'secret-value')
        with self.assertRaises(UserError):
            secret_box.decrypt(self.env, 'liwan.other.purpose', token)

    def test_internal_user_and_public_user_can_round_trip(self):
        token = secret_box.encrypt(self.env, PURPOSE, 'secret-value')
        internal = self.env['res.users'].create({
            'name': 'Secret Box Internal', 'login': 'secret_box_internal',
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id])],
        })
        for user in (internal, self.env.ref('base.public_user')):
            env = self.env(user=user)
            self.assertEqual(secret_box.decrypt(env, PURPOSE, token), 'secret-value')
            self.assertEqual(
                secret_box.decrypt(env, PURPOSE, secret_box.encrypt(env, PURPOSE, 'again')), 'again')
