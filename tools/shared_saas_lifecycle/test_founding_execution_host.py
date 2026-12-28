"""Offline regression coverage for source-bound host execution and closure."""
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools.shared_saas_lifecycle import effect_schema as schema, odoo_effect as effect

ATTEMPT = '11111111-1111-4111-8111-111111111111'
REQUEST = '22222222-2222-4222-8222-222222222222'
DATABASE = 'liwan_scratch_' + 'a' * 32


def request(root=None):
    founding = {'supportAccount': {'name': 'Team', 'login': 'team@example.test'}}
    from tools.shared_saas_lifecycle.tenant_drop_effect import canonical_plan_digest
    digest = canonical_plan_digest(founding)
    value = {'action': 'apply', 'businessKey': '["shared-v1","tenant","provision","initial"]', 'payloadDigest': 'b' * 64,
             'host': 'tenant.example.test', 'controlTenantId': REQUEST, 'attemptId': ATTEMPT, 'fence': 1,
             'admin': {'name': 'Owner', 'login': 'owner@example.test'}, 'companyName': 'Company', 'founding': founding,
             'job': {'schemaVersion': 1, 'operation': 'provision', 'requestId': REQUEST,
                     'binding': {'tenantId': 'tenant', 'database': DATABASE, 'filestore': DATABASE, 'registryRevision': 1},
                     'catalog': {'version': 'v1', 'tier': 'core', 'sourceSha256': 'c' * 64},
                     'policy': {'schema_version': 1, 'channel': 'control_plane', 'modules': ['liwan_core'], 'features': {}},
                     'foundingSha256': digest}}
    value['foundingExecution'] = {'binding': {'subscription_id': 1, 'source_revision': 1, 'job_id': '33333333-3333-4333-8333-333333333333',
        'request_id': REQUEST, 'control_tenant_id': REQUEST, 'attempt_id': ATTEMPT, 'fence': 1,
        'payload_digest': 'b' * 64, 'founding_digest': digest, 'database': DATABASE, 'filestore': DATABASE, 'host': 'tenant.example.test'},
        'grant': {'execution_id': '44444444-4444-4444-8444-444444444444', 'generation': 1, 'deadline_at': None}}
    if root:
        value['config'] = {'schemaVersion': 1, 'projectName': 'liwan-shared-tests', 'composeFile': str(root / 'compose'),
                           'envFile': str(root / 'env'), 'stateDir': str(root), 'domainSuffix': 'example.test'}
    return value


def close_request(root):
    value = request(root)
    value['action'] = 'close_founding'
    for key in ('admin', 'companyName', 'founding'):
        del value[key]
    return value


class FoundingSchemaTests(unittest.TestCase):
    def test_source_apply_requires_proof_but_observe_never_carries_it(self):
        value = request()
        del value['foundingExecution']
        with self.assertRaises(schema.SchemaError):
            schema.validate('odoo_effect', value)
        value['action'] = 'observe'
        schema.validate('odoo_effect', value)
        value['foundingExecution'] = request()['foundingExecution']
        with self.assertRaises(schema.SchemaError):
            schema.validate('odoo_effect', value)

    def test_binding_is_exact_typed_and_cannot_name_a_different_target(self):
        schema.validate('odoo_effect', request())
        for field, wrong in (('attempt_id', REQUEST), ('fence', True), ('database', 'other'), ('founding_digest', 'd' * 64),
                             ('source_revision', 0), ('subscription_id', '1'), ('job_id', 'AAAAAAAA-1111-4111-8111-111111111111'), ('extra', 'x')):
            value = request()
            value['foundingExecution']['binding'][field] = wrong
            with self.subTest(field=field), self.assertRaises(schema.SchemaError):
                schema.validate('odoo_effect', value)

    def test_close_excludes_credentials_payload_and_unmarked_jobs(self):
        value = close_request(Path('/tmp'))
        del value['config']
        schema.validate('odoo_effect', value)
        for field, item in (('admin', {'name': 'a', 'login': 'b'}), ('founding', {}), ('companyName', 'x')):
            changed = {**value, field: item}
            with self.subTest(field=field), self.assertRaises(schema.SchemaError):
                schema.validate('odoo_effect', changed)
        del value['job']['foundingSha256']
        with self.assertRaises(schema.SchemaError):
            schema.validate('odoo_effect', value)

    def test_unmarked_apply_refuses_proof_and_grants_are_canonical(self):
        value = request()
        del value['founding'], value['job']['foundingSha256']
        with self.assertRaises(schema.SchemaError):
            schema.validate('odoo_effect', value)
        for field, invalid in (('deadline_at', '2030-02-30T00:00:00Z'), ('deadline_at', '2030-01-01T00:00:00+00:00'),
                               ('deadline_at', '2030-01-01T00:00:00.000Z'), ('generation', True), ('generation', 0), ('extra', 'x')):
            value = request()
            value['foundingExecution']['grant'][field] = invalid
            with self.subTest(field=field, value=invalid), self.assertRaises(schema.SchemaError):
                schema.validate('odoo_effect', value)


class FoundingHostTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()

    def runner(self, *, close=False):
        runner = effect.Runner(close_request(self.root) if close else request(self.root))
        runner.assert_no_effect_containers = lambda **kwargs: None
        return runner

    def test_generic_permit_cannot_authorize_source_writes(self):
        runner = self.runner()
        with patch.object(effect, 'emit'), patch('sys.stdin', io.StringIO('{"proceed":true}\n')), \
                patch.object(effect.select, 'select', return_value=([True], [], [])), \
                self.assertRaisesRegex(effect.EffectError, '^founding_execution_invalid$'):
            runner.permit('install')

    def test_only_exact_typed_approval_authorizes_a_stage(self):
        value = request(self.root)
        for approval, allowed in (({'proceed': True, 'foundingExecution': value['foundingExecution']}, True),
                                  ({'proceed': 1, 'foundingExecution': value['foundingExecution']}, False),
                                  ({'proceed': True, 'foundingExecution': value['foundingExecution'], 'extra': True}, False)):
            with self.subTest(approval=approval), patch.object(effect, 'emit'), \
                    patch('sys.stdin', io.StringIO(json.dumps(approval) + '\n')), \
                    patch.object(effect.select, 'select', return_value=([True], [], [])):
                runner = effect.Runner(value)
                if allowed:
                    runner.permit('reserve')
                else:
                    with self.assertRaisesRegex(effect.EffectError, '^founding_execution_invalid$'):
                        runner.permit('reserve')

    def test_deadline_is_checked_again_after_exact_approval(self):
        value = request(self.root)
        value['foundingExecution']['grant']['deadline_at'] = '2030-01-01T00:00:00Z'
        runner = effect.Runner(value)
        approval = {'proceed': True, 'foundingExecution': value['foundingExecution']}
        before = datetime(2029, 12, 31, 23, 59, 59, tzinfo=timezone.utc)
        cutoff = datetime(2030, 1, 1, tzinfo=timezone.utc)
        with patch.object(effect, 'emit'), patch('sys.stdin', io.StringIO(json.dumps(approval) + '\n')), \
                patch.object(effect.select, 'select', return_value=([True], [], [])), \
                patch.object(effect, 'utc_now', side_effect=[before, cutoff]), \
                self.assertRaisesRegex(effect.EffectError, '^founding_execution_expired$'):
            runner.permit('install')

    def test_close_before_apply_persists_one_receipt_and_blocks_delayed_writer(self):
        first = self.runner(close=True).close_founding()
        self.assertTrue(first['closed'])
        self.assertRegex(first['receipt_id'], r'^[a-f0-9-]{36}$')
        self.assertEqual(self.runner(close=True).close_founding(), first)
        runner = self.runner()
        runner.permit = lambda stage: None
        wrote = []
        runner.apply = lambda: wrote.append(True)
        with patch.object(effect, 'permit'), self.assertRaisesRegex(effect.EffectError, '^founding_execution_stopped$'):
            runner.apply_owned()
        self.assertEqual(wrote, [])
        self.assertFalse((self.root / effect.GATE_NAME).exists())

    def test_close_refuses_live_lock_unknown_owner_and_different_proof(self):
        gate = effect.RuntimeGate(self.root, {'attemptId': ATTEMPT, 'fence': 1, 'digest': 'b' * 64})
        gate.acquire()
        with self.assertRaises(effect.EffectError):
            self.runner(close=True).close_founding()
        gate.release_lock()
        with self.assertRaises(effect.EffectError):
            self.runner(close=True).close_founding()
        self.assertTrue((self.root / effect.GATE_NAME).exists())

    def test_close_refuses_a_live_effect_without_recording_a_receipt(self):
        runner = effect.Runner(close_request(self.root))
        runner.command = lambda args: 'liwan-shared-tests-effect-aaaaaaaa-install'
        with self.assertRaisesRegex(effect.EffectError, '^runtime_writer_present$'):
            runner.close_founding()
        self.assertFalse((self.root / 'founding-executions').exists())

    def test_interrupted_matching_gate_closes_without_erasing_admission(self):
        runner = self.runner()
        runner.permit = lambda stage: None
        def interrupted():
            raise effect.EffectError('runtime_timeout')
        runner.apply = interrupted
        with patch.object(effect, 'permit'), self.assertRaises(effect.EffectError):
            runner.apply_owned()
        owner = json.loads((self.root / effect.GATE_NAME / 'owner.json').read_text())
        receipt = self.runner(close=True).close_founding()
        self.assertTrue(receipt['closed'])
        history = self.root / 'runtime-gate-history' / ATTEMPT / 'owner.json'
        self.assertEqual(json.loads(history.read_text()), owner)
        conflicting = close_request(self.root)
        conflicting['foundingExecution']['grant']['generation'] = 2
        with self.assertRaisesRegex(effect.EffectError, '^founding_execution_conflict$'):
            effect.Runner(conflicting).close_founding()

    def test_stripping_founding_cannot_downgrade_a_stopped_target(self):
        self.runner(close=True).close_founding()
        value = request(self.root)
        del value['founding'], value['job']['foundingSha256'], value['foundingExecution']
        runner = effect.Runner(value)
        runner.assert_no_effect_containers = lambda **kwargs: None
        runner.permit = lambda stage: None
        writes = []
        runner.apply = lambda: writes.append('write')
        with self.assertRaisesRegex(effect.EffectError, '^founding_execution_conflict$'):
            runner.apply_owned()
        self.assertEqual(writes, [])

    def test_an_admission_without_a_gate_is_never_replayed(self):
        runner = self.runner()
        # An interrupted process persisted identity but never reached gate creation or the first tenant write.
        runner.bind_founding()
        runner.permit = lambda stage: None
        writes = []
        runner.apply = lambda: writes.append('write')
        with self.assertRaisesRegex(effect.EffectError, '^founding_execution_conflict$'):
            runner.apply_owned()
        self.assertEqual(writes, [])

    def test_ordinary_backup_can_use_a_founded_database_and_releases_the_lock(self):
        self.runner(close=True).close_founding()
        value = request(self.root)
        del value['founding'], value['job']['foundingSha256'], value['foundingExecution']
        value['job']['operation'] = 'backup'
        runner = effect.Runner(value)
        runner.permit = lambda stage: None
        runner.assert_no_effect_containers = lambda **kwargs: None
        writes = []
        runner.apply = lambda: writes.append('backup')
        runner.apply_owned()
        self.assertEqual(writes, ['backup'])
        lock = effect.RuntimeLock(self.root)
        lock.acquire()
        lock.release()

    def test_restore_cannot_resurrect_a_closed_founding_target(self):
        self.runner(close=True).close_founding()
        value = request(self.root)
        del value['founding'], value['job']['foundingSha256'], value['foundingExecution']
        value['job']['operation'] = 'restore'
        runner = effect.Runner(value)
        runner.permit = lambda stage: None
        runner.assert_no_effect_containers = lambda **kwargs: None
        writes = []
        runner.apply = lambda: writes.append('restore')
        with self.assertRaisesRegex(effect.EffectError, '^founding_execution_conflict$'):
            runner.apply_owned()
        self.assertEqual(writes, [])


if __name__ == '__main__':
    unittest.main()
