# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Offline contract tests; the cross-language fixtures stay outside customer addons."""
import base64
import importlib.util
import io
import json
import math
import sys
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import FrozenInstanceError
from pathlib import Path
from unittest import TestCase, main, mock

from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

ROOT = Path(__file__).resolve().parents[3]
MODULE = ROOT / 'odoo-addons' / 'liwan_platform' / 'support_entry.py'
FIXTURE = json.loads((ROOT / 'packages/commercial-contracts/fixtures/support-entry.json').read_text())
SETTING = 'SUPPORT_ENTRY_PUBLIC_KEYS'


def encoded(value):
    return base64.urlsafe_b64encode(value).decode('ascii').rstrip('=')


class TestSupportEntry(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.module = None
        if MODULE.exists():
            spec = importlib.util.spec_from_file_location('liwan_support_entry_offline', MODULE)
            cls.module = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = cls.module
            spec.loader.exec_module(cls.module)

    def setUp(self):
        self.assertIsNotNone(self.module, 'the production support-entry verifier does not exist')
        self.keys = {
            kid: Ed25519PublicKey.from_public_bytes(base64.urlsafe_b64decode(key + '='))
            for kid, key in FIXTURE['verifier']['public_keys'].items()
        }
        self.workspace_id = FIXTURE['verifier']['workspace_id']
        self.valid = next(case for case in FIXTURE['cases'] if case['reason'] is None)

    def verify(self, token=None, **kwargs):
        return self.module.verify_support_entry(
            self.valid['token'] if token is None else token, self.keys,
            workspace_id=kwargs.pop('workspace_id', self.workspace_id),
            now=kwargs.pop('now', self.valid['now']), **kwargs,
        )

    def config(self, value, **kwargs):
        return self.module.load_support_entry_config({SETTING: value}, commercial_mode=kwargs.pop('commercial_mode', 'saas'), **kwargs)

    def test_cross_language_fixtures_define_each_verdict_and_first_refusal(self):
        for case in FIXTURE['cases']:
            with self.subTest(case=case['name']):
                if case['reason']:
                    with self.assertRaises(self.module.SupportEntryRefused) as raised:
                        self.verify(case['token'], now=case['now'])
                    self.assertEqual(raised.exception.reason, case['reason'])
                    self.assertEqual(str(raised.exception), 'support_entry_refused')
                else:
                    claims = self.verify(case['token'], now=case['now'])
                    self.assertEqual(claims.entry_id, case['payload']['entry_id'])
                    self.assertEqual(claims.workspace_id, case['payload']['workspace_id'])
                    self.assertEqual(claims.employee.id, case['payload']['employee']['id'])
                    self.assertEqual(claims.employee.name, case['payload']['employee']['name'])
                    self.assertEqual((claims.iat, claims.exp), (case['payload']['iat'], case['payload']['exp']))

    def test_checked_claims_are_immutable_and_contain_no_bearer_token(self):
        claims = self.verify()
        with self.assertRaises(FrozenInstanceError):
            claims.exp += 1
        with self.assertRaises(FrozenInstanceError):
            claims.employee.name = 'Changed'
        self.assertFalse(hasattr(claims, 'token'))
        self.assertFalse(hasattr(claims, 'reason'))

    def test_no_workspace_identity_or_wrong_identity_refuses_an_authentic_token(self):
        for workspace_id in (None, '', self.workspace_id.upper(), '00000000-0000-0000-0000-000000000000'):
            with self.subTest(workspace_id=workspace_id), self.assertRaises(self.module.SupportEntryRefused) as raised:
                self.verify(workspace_id=workspace_id)
            self.assertEqual(raised.exception.reason, 'foreign_workspace')

    def test_clock_is_rounded_down_and_expiry_has_no_grace(self):
        claims = self.verify()
        self.assertEqual(self.verify(now=claims.exp - 0.01).entry_id, claims.entry_id)
        with mock.patch.object(self.module.time, 'time', return_value=claims.exp - 0.01):
            self.assertEqual(self.module.verify_support_entry(self.valid['token'], self.keys, workspace_id=self.workspace_id), claims)
        with self.assertRaises(self.module.SupportEntryRefused) as raised:
            self.verify(now=claims.exp)
        self.assertEqual(raised.exception.reason, 'expired')
        for now in (True, '1800000000', math.nan, math.inf, -1):
            with self.subTest(now=now), self.assertRaises(ValueError):
                self.verify(now=now)

    def test_non_string_tokens_are_publicly_refused_without_crashing(self):
        for token in (None, 3, b'token', {}, []):
            with self.subTest(kind=type(token)), self.assertRaises(self.module.SupportEntryRefused) as raised:
                self.module.verify_support_entry(token, self.keys, workspace_id=self.workspace_id, now=self.valid['now'])
            self.assertEqual(raised.exception.reason, 'malformed')

    def test_absent_config_disables_entry_in_both_modes_and_default_is_non_saas(self):
        for mode in ('non_saas', 'saas'):
            config = self.module.load_support_entry_config({}, commercial_mode=mode)
            self.assertFalse(config.enabled)
            self.assertEqual(dict(config.public_keys), {})
        self.assertFalse(self.module.load_support_entry_config({}).enabled)
        with self.assertRaises(self.module.SupportEntryConfigError):
            self.config(self.fresh_public_keys(), commercial_mode='non_saas')
        for mode in (None, '', 'managed', True):
            with self.subTest(mode=mode), self.assertRaises(self.module.SupportEntryConfigError):
                self.module.load_support_entry_config({}, commercial_mode=mode)

    def fresh_public_keys(self):
        return {
            kid: encoded(Ed25519PrivateKey.generate().public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw))
            for kid in ('current', '__proto__')
        }

    def test_config_loads_rotation_keys_from_mapping_or_json_without_mutable_aliases(self):
        public_keys = self.fresh_public_keys()
        for value in (public_keys, json.dumps(public_keys)):
            config = self.config(value)
            self.assertTrue(config.enabled)
            self.assertEqual(set(config.public_keys), {'current', '__proto__'})
            for kid, key in config.public_keys.items():
                raw = key.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
                self.assertEqual(encoded(raw), public_keys[kid])
            with self.assertRaises(TypeError):
                config.public_keys['untrusted'] = config.public_keys['current']
        config = self.config(public_keys)
        public_keys.clear()
        self.assertEqual(set(config.public_keys), {'current', '__proto__'})

    def test_every_key_forbidden_by_contract_is_rejected_under_ordinary_kid(self):
        for entry in FIXTURE['public_keys_no_deployment_may_configure']:
            with self.subTest(reason=entry['reason'], key=entry['public_key']), self.assertRaises(self.module.SupportEntryConfigError) as raised:
                self.config({'current': entry['public_key']})
            self.assertIn(SETTING, str(raised.exception))
            self.assertNotIn(entry['public_key'], str(raised.exception))

    def test_test_kid_is_rejected_even_with_an_unrelated_key(self):
        public_key = self.fresh_public_keys()['current']
        for kid in ('test-current', 'test-', 'test-' + 'x' * 28):
            with self.subTest(kid=kid), self.assertRaises(self.module.SupportEntryConfigError) as raised:
                self.config({kid: public_key})
            self.assertIn(SETTING, str(raised.exception))
            self.assertNotIn(kid, str(raised.exception))

    def test_bad_config_is_a_setting_error_and_never_echoes_input(self):
        key = self.fresh_public_keys()['current']
        values = [None, '', {}, '[]', [], 918273645, '{private-input', '{"current":"x","current":"y"}',
                  {'bad.kid': key}, {'newline\n': key}, {'a' * 33: key}, {'current': key + '='},
                  {'current': key + '\n'}, {'current': 'x' * 43}, {'current': 918273645}, {'current': key[:-1]}]
        for value in values:
            with self.subTest(kind=type(value), value=value), self.assertRaises(self.module.SupportEntryConfigError) as raised:
                self.config(value)
            self.assertIn(SETTING, str(raised.exception))
            self.assertNotIn('918273645', str(raised.exception))
            self.assertNotIn(key, str(raised.exception))
            self.assertIsNone(raised.exception.__cause__)

    def test_fresh_trusted_key_verifies_and_removed_rotation_key_refuses(self):
        private = Ed25519PrivateKey.generate()
        public_key = encoded(private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw))
        payload = self.valid['token'].split('.')[1]
        signed = f'current.{payload}'
        signature = private.sign(("liwan-support-entry\n" + signed).encode())
        token = f'{signed}.{encoded(signature)}'
        config = self.config({'current': public_key})
        claims = self.module.verify_support_entry(token, config.public_keys, workspace_id=self.workspace_id, now=self.valid['now'])
        self.assertEqual(claims.entry_id, self.valid['payload']['entry_id'])
        with self.assertRaises(self.module.SupportEntryRefused) as raised:
            self.module.verify_support_entry(token, {}, workspace_id=self.workspace_id, now=self.valid['now'])
        self.assertEqual(raised.exception.reason, 'unknown_key')

    def test_backend_configuration_error_names_setting_without_backend_details(self):
        key = self.fresh_public_keys()['current']
        with mock.patch.object(self.module.Ed25519PublicKey, 'from_public_bytes', side_effect=UnsupportedAlgorithm('private-backend-detail')):
            try:
                self.config({'current': key})
            except (self.module.SupportEntryConfigError, UnsupportedAlgorithm) as error:
                self.assertIsInstance(error, self.module.SupportEntryConfigError)
                self.assertIn(SETTING, str(error))
                self.assertNotIn('private-backend-detail', str(error))
            else:
                self.fail('an unavailable signature backend must refuse configuration')

    def test_signature_backend_error_is_a_refusal_with_no_backend_details(self):
        key = mock.Mock(spec=Ed25519PublicKey)
        key.verify.side_effect = RuntimeError('private-backend-detail')
        kid = self.valid['token'].split('.')[0]
        with self.assertRaises(self.module.SupportEntryRefused) as raised:
            self.module.verify_support_entry(self.valid['token'], {kid: key}, workspace_id=self.workspace_id, now=self.valid['now'])
        self.assertEqual(raised.exception.reason, 'bad_signature')
        self.assertEqual(str(raised.exception), 'support_entry_refused')

    def test_deep_signed_json_is_refused_without_parser_errors_escaping(self):
        private = Ed25519PrivateKey.generate()
        segment = encoded(('[' * 600 + '0' + ']' * 600).encode())
        signed = f'current.{segment}'
        signature = private.sign(('liwan-support-entry\n' + signed).encode())
        with self.assertRaises(self.module.SupportEntryRefused) as raised:
            self.module.verify_support_entry(f'{signed}.{encoded(signature)}', {'current': private.public_key()}, workspace_id=self.workspace_id, now=self.valid['now'])
        self.assertIn(raised.exception.reason, ('bad_payload', 'non_canonical', 'bad_claims'))

    def test_verification_and_config_never_write_tokens_or_settings(self):
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(output):
            self.verify()
            with self.assertRaises(self.module.SupportEntryRefused):
                self.verify('private-token')
            with self.assertRaises(self.module.SupportEntryConfigError):
                self.config({'private-setting': 'private-value'})
        self.assertEqual(output.getvalue(), '')


if __name__ == '__main__':
    main()
