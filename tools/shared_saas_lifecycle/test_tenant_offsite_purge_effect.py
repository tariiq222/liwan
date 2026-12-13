# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Isolated checks of the off-site purge effect: a filesystem store in a temporary directory, no bucket and no network."""
import io
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from deploy import s3_client
from tools.shared_saas_lifecycle import tenant_offsite_purge_effect as effect
from tools.shared_saas_lifecycle.odoo_effect import EffectError

ROOT = Path(__file__).resolve().parents[2]
PRUNE_ENV = {
    'LIWAN_BACKUP_S3_ENDPOINT': 'https://bucket.invalid', 'LIWAN_BACKUP_S3_REGION': 'region', 'LIWAN_BACKUP_S3_BUCKET': 'bucket',
    'LIWAN_BACKUP_S3_PRUNE_ACCESS_KEY': 'prune-access', 'LIWAN_BACKUP_S3_PRUNE_SECRET_KEY': 'prune-secret',
}
CAPTURE_ONLY_ENV = {
    'LIWAN_BACKUP_S3_ENDPOINT': 'https://bucket.invalid', 'LIWAN_BACKUP_S3_REGION': 'region', 'LIWAN_BACKUP_S3_BUCKET': 'bucket',
    'LIWAN_BACKUP_S3_ACCESS_KEY': 'capture-access', 'LIWAN_BACKUP_S3_SECRET_KEY': 'capture-secret',
}


REQUEST_ID = '687674dc-5789-4a99-b151-12d69f010cc3'


def request(**over):
    return {'action': 'purge', 'tenantId': 'acme', 'requestId': REQUEST_ID, 'settleSeconds': 0, 'config': {}, **over}


class Case(unittest.TestCase):
    def setUp(self):
        self.store = Path(os.path.realpath(tempfile.mkdtemp(prefix='liwan-offsite-test-')))
        self.addCleanup(self.remove, self.store)
        self.env = {effect.STORE_ROOT_ENV: str(self.store)}
        self.permits = []
        self.seen_at_permit = []

    @staticmethod
    def remove(path):
        for entry in os.scandir(path):
            if entry.is_dir(follow_symlinks=False):
                Case.remove(entry.path)
            else:
                os.unlink(entry.path)
        os.rmdir(path)

    def put(self, *keys):
        for key in keys:
            path = self.store / key
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'x')

    def keys(self):
        return sorted(p.relative_to(self.store).as_posix() for p in self.store.rglob('*') if p.is_file())

    def permit(self, stage):
        self.permits.append(stage)
        self.seen_at_permit.append(self.keys())

    def run_effect(self, body=None, env=None, **kwargs):
        return effect.execute(request() if body is None else body, environ=self.env if env is None else env, permit_fn=kwargs.pop('permit_fn', self.permit),
                              sleep=kwargs.pop('sleep', lambda _seconds: None))

    def code(self, body=None, env=None, **kwargs):
        with self.assertRaises(EffectError) as caught:
            self.run_effect(body, env, **kwargs)
        return str(caught.exception)


class PurgeTest(Case):
    def test_only_the_tenants_prefix_is_emptied_and_the_evidence_is_counts(self):
        self.put('acme/daily/a.tar', 'acme/hourly/b.tar', 'acme-two/a.tar', 'other/a.tar', 'control-plane/a.tar')
        answer = self.run_effect()
        self.assertEqual({'state': 'empty', 'first_pass_deleted': 2, 'second_pass_deleted': 0, 'delete_errors': 0, 'remaining': 0}, answer)
        self.assertEqual(['acme-two/a.tar', 'control-plane/a.tar', 'other/a.tar'], self.keys())

    def test_an_already_empty_prefix_is_done(self):
        self.assertEqual({'state': 'empty', 'first_pass_deleted': 0, 'second_pass_deleted': 0, 'delete_errors': 0, 'remaining': 0},
                         self.run_effect())

    def test_the_permit_is_asked_once_before_the_first_deletion_and_the_settle_wait_is_the_requests(self):
        self.put('acme/a.tar')
        waits = []
        self.run_effect(request(settleSeconds=45), sleep=waits.append)
        self.assertEqual(['purge-offsite'], self.permits)
        self.assertEqual([['acme/a.tar']], self.seen_at_permit)
        self.assertEqual([45], waits)

    def test_a_refused_permit_deletes_nothing(self):
        self.put('acme/a.tar')

        def lost(_stage):
            raise EffectError('authority_lost')
        self.assertEqual('authority_lost', self.code(permit_fn=lost))
        self.assertEqual(['acme/a.tar'], self.keys())

    def test_a_dry_run_changes_nothing_and_asks_no_permit(self):
        self.put('acme/a.tar')
        self.assertEqual({'state': 'would_purge'}, self.run_effect(request(dryRun=True)))  # the drill root is the temporary directory
        self.assertEqual(['acme/a.tar'], self.keys())
        self.assertEqual([], self.permits)

    def test_a_dry_run_makes_one_read_only_request_with_the_prune_key_and_nothing_else(self):
        class Probe:
            calls = []

            def list(self, prefix):
                self.calls.append(('list', prefix))
                return []

            def __getattr__(self, name):
                raise AssertionError(f'a dry run called {name}')
        probe = Probe()
        seen = []

        def build(root, environ, *, deleting=False):
            seen.append((root, deleting, sorted(environ)))
            return probe
        with patch('tools.shared_saas_lifecycle.tenant_offsite_purge_effect.build_store', build):
            self.assertEqual({'state': 'would_purge'}, self.run_effect(request(dryRun=True), env=dict(PRUNE_ENV)))
        self.assertEqual([('list', 'acme/.preflight-probe')], probe.calls)
        self.assertEqual([(None, True, sorted(PRUNE_ENV))], seen)  # the deleting store: the prune key, never the capture key
        self.assertEqual([], self.permits)

    def test_a_dry_run_names_a_probe_that_fails_so_a_missing_egress_stops_the_deletion_before_the_commit(self):
        for failure in (s3_client.StorageError('connection refused'), OSError('network is unreachable'), s3_client.StorageError('403')):
            class Down:
                def list(self, _prefix, failure=failure):
                    raise failure
            with self.subTest(failure=failure), patch('tools.shared_saas_lifecycle.tenant_offsite_purge_effect.build_store', lambda *_a, **_k: Down()):
                self.assertEqual('offsite_unreachable', self.code(request(dryRun=True), env=dict(PRUNE_ENV)))
        self.assertEqual([], self.permits)

    def test_a_dry_run_with_a_drill_root_needs_a_writable_directory(self):
        missing = self.store / 'missing-drill-root'
        for env, why in (({effect.STORE_ROOT_ENV: str(missing)}, 'missing'), ({effect.STORE_ROOT_ENV: str(self.store / 'file')}, 'a file')):
            (self.store / 'file').write_bytes(b'x')
            with self.subTest(why=why):
                self.assertEqual('offsite_store_unwritable', self.code(request(dryRun=True), env=env))
        with patch('os.access', return_value=False):  # a read-only mount, as the narrowed unit leaves any other path
            self.assertEqual('offsite_store_unwritable', self.code(request(dryRun=True)))
        self.assertFalse(missing.exists())
        self.assertEqual([], self.permits)

    def test_a_dry_run_needs_complete_bucket_settings(self):
        for env in ({}, CAPTURE_ONLY_ENV, {k: v for k, v in PRUNE_ENV.items() if k != 'LIWAN_BACKUP_S3_BUCKET'}):
            self.assertEqual('offsite_purge_failed', self.code(request(dryRun=True), env=env))
        self.assertEqual([], self.permits)

    def test_the_capture_key_is_never_a_fallback_for_the_prune_key(self):
        self.assertEqual('offsite_purge_failed', self.code(env=dict(CAPTURE_ONLY_ENV)))
        self.assertEqual('offsite_purge_failed', self.code(env={}))

    def test_a_prefix_that_is_not_empty_afterwards_is_offsite_not_empty(self):
        class Stubborn:
            def list(self, prefix):
                return [prefix + 'young.tar']

            def delete(self, key):
                """The bucket's retention rule refuses it; the pipeline counts the error."""
                raise s3_client.StorageError(key)
        with patch('tools.shared_saas_lifecycle.tenant_offsite_purge_effect.build_store', return_value=Stubborn()):
            self.assertEqual('offsite_not_empty', self.code())

    def test_a_store_failure_is_offsite_purge_failed_without_detail(self):
        class Broken:
            def list(self, _prefix):
                raise s3_client.StorageError('secret-detail')
        with patch('tools.shared_saas_lifecycle.tenant_offsite_purge_effect.build_store', return_value=Broken()):
            self.assertEqual('offsite_purge_failed', self.code())

    def test_the_request_shape_is_strict(self):
        for bad in (request(tenantId='control-plane'), request(tenantId=''), request(tenantId='a/b'), request(tenantId='Acme'),
                    request(tenantId='acme/'), request(tenantId=None), request(settleSeconds=-1), request(settleSeconds=3601),
                    request(settleSeconds=1.5), request(settleSeconds=True), request(settleSeconds='5'), request(dryRun='yes'),
                    request(action='drop'), request(extra=1), {'action': 'purge', 'tenantId': 'acme', 'config': {}}, [], 'x',
                    # the deletion request id is required and a uuid: the gate compares it with the armed entry
                    {key: value for key, value in request().items() if key != 'requestId'}, request(requestId=None), request(requestId=''),
                    request(requestId='not-a-uuid'), request(requestId=REQUEST_ID.upper()), request(requestId=REQUEST_ID + 'x')):
            with self.subTest(bad=bad):
                self.put('acme/a.tar')
                self.assertEqual('request_invalid', self.code(bad))
                self.assertEqual(['acme/a.tar'], self.keys())
        self.assertEqual([], self.permits)

    def test_main_prints_one_line_and_never_a_detail(self):
        self.put('acme/a.tar')
        real_execute = effect.execute
        with patch.dict(os.environ, self.env, clear=True), \
                patch.object(effect, 'execute', lambda body: real_execute(body, permit_fn=lambda _stage: None)):
            out = io.StringIO()
            self.assertEqual(0, effect.main(io.StringIO(json.dumps(request()) + '\n'), out))
            self.assertEqual('empty', json.loads(out.getvalue())['result']['state'])
            out = io.StringIO()
            self.assertEqual(1, effect.main(io.StringIO(json.dumps(request(tenantId='control-plane')) + '\n'), out))
            self.assertEqual({'error_code': 'request_invalid'}, json.loads(out.getvalue()))
            out = io.StringIO()
            self.assertEqual(1, effect.main(io.StringIO('x' * (effect.MAX_OUTPUT + 2) + '\n'), out))
            self.assertEqual({'error_code': 'request_invalid'}, json.loads(out.getvalue()))
            out = io.StringIO()
            self.assertEqual(1, effect.main(io.StringIO('{not json\n'), out))
            self.assertEqual({'error_code': 'request_invalid'}, json.loads(out.getvalue()))
        with patch.object(effect, 'execute', lambda *_a: (_ for _ in ()).throw(RuntimeError('leaky'))):
            out = io.StringIO()
            self.assertEqual(1, effect.main(io.StringIO(json.dumps(request()) + '\n'), out))
        self.assertEqual({'error_code': 'script_failed'}, json.loads(out.getvalue()))


class StopTest(Case):
    @staticmethod
    def close(child):
        child.kill()
        child.wait()
        child.stdin.close()
        child.stdout.close()

    def test_a_terminate_signal_during_the_settle_wait_stops_the_purge_as_authority_lost(self):
        """The gate sends SIGTERM when the control plane drops the connection (the lease was lost): the purge must stop, not finish."""
        self.put('acme/a.tar')
        child = subprocess.Popen([sys.executable, '-E', '-s', '-B', '-m', 'tools.shared_saas_lifecycle.tenant_offsite_purge_effect'],
                                 cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                 env={'PATH': '/usr/bin:/bin', **self.env}, text=True)
        self.addCleanup(self.close, child)
        child.stdin.write(json.dumps(request(settleSeconds=300)) + '\n')
        child.stdin.flush()
        self.assertEqual({'permit': 'purge-offsite'}, json.loads(child.stdout.readline()))
        child.stdin.write('{"proceed":true}\n')
        child.stdin.flush()
        deadline = time.monotonic() + 20
        while self.keys() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertEqual([], self.keys(), 'the first pass ran')
        child.send_signal(signal.SIGTERM)
        self.assertEqual({'error_code': 'authority_lost'}, json.loads(child.stdout.readline()))
        self.assertEqual(1, child.wait(timeout=10))


if __name__ == '__main__':
    unittest.main()
