# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A backup that was running when its workspace was deleted leaves nothing in the bucket.

A capture reads `retired` once, before its dump, and uploads much later. The final deletion therefore purges the off-site
prefix only once every capture that began before access was stopped is over: no capture outlives
``watch.MAXIMUM_JOB_SECONDS``, and the control plane waits ``CAPTURE_DRAIN_SECONDS``. Both ends are driven for real here,
the command line of the capture against a registry file and the purge effect; only the PostgreSQL clients, the control
plane's permit and the settle wait are stand-ins.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import re
import signal
import subprocess
import time
import unittest
from pathlib import Path
from unittest import mock

from deploy import s3_client
from deploy.backup import cli, watch
from deploy.backup.errors import BackupError
from deploy.s3_client import FilesystemStore
from deploy.test_backup import ATTACHMENT_BYTES, TENANT, PipelineCase
from tools.shared_saas_lifecycle import tenant_offsite_purge_effect as purge_effect
from tools.shared_saas_lifecycle.odoo_effect import EffectError

ROOT = Path(__file__).resolve().parents[1]
DELETION_RUNNER = ROOT / 'apps/control-plane/src/commercial/tenant-deletion-run.ts'
REQUEST_ID = '11111111-2222-4333-8444-555555555555'


class TestDeletionDrain(PipelineCase):
    def setUp(self) -> None:
        super().setUp()
        (self.filestore() / 'attachment').write_bytes(ATTACHMENT_BYTES)
        self.registry = self.root / 'registry.json'
        self.publish(retired=False)
        environment = mock.patch.dict(os.environ, {**self.key_environment(), cli.REGISTRY_ENVIRONMENT_VARIABLE: str(self.registry)})
        environment.start()
        self.addCleanup(environment.stop)

    def publish(self, *, retired: bool) -> None:
        """The registry as the control plane publishes it, before and after `stop_access`."""
        revision = 2 if retired else 1
        self.registry.write_text(json.dumps({'schemaVersion': 1, 'snapshotRevision': revision, 'targets': [
            {'host': 'acme.example', 'tenantId': TENANT, 'database': 'liwan_scratch', 'filestore': 'liwan_scratch',
             'enabled': not retired, 'retired': retired, 'registryRevision': revision}]}), encoding='utf-8')

    def capture_command(self, *, before_upload=None, candidate_of: str | None = None, to_bucket: bool = False) -> tuple[int, dict]:
        """`capture` as the schedule runs it, or the manual copy stored under the name ``candidate_of``.

        ``before_upload`` runs after the dump, when the database lock is free again. ``to_bucket`` leaves ``--store-root``
        out; the bucket is ``self.store`` then, and never a real one.
        """
        source = ['--tenant', TENANT, '--kind', 'hourly', '--data-dir', str(self.root / 'data')] if candidate_of is None else [
            '--tenant', candidate_of, '--kind', 'candidate', '--db-name', 'liwan_scratch', '--filestore', str(self.filestore())]

        def run(argv, **options):
            if before_upload and Path(argv[0]).name == 'openssl':
                before_upload()
            return self.runner(argv, **options)

        def bucket(store_root, _environ, *, deleting):
            self.assertEqual((store_root, deleting), (None, False))
            return self.store

        stdout, self.stderr = io.StringIO(), io.StringIO()
        store = [] if to_bucket else ['--store-root', str(self.root / 'bucket')]
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(self.stderr), \
                mock.patch.object(cli, 'build_store', bucket) if to_bucket else contextlib.nullcontext():
            code = cli.main(['capture', *source, '--work-root', str(self.work_root), '--pg-dump', str(self.pg_dump()), *store], runner=run)
        return code, json.loads(stdout.getvalue() or '{}')

    @contextlib.contextmanager
    def unusable_registry(self, reason: str):
        """The ways no registry can be read: the variable is unset, its file is missing or not a registry, or a publication is pending."""
        pending = self.root / 'registry.json.pending'
        with mock.patch.dict(os.environ):
            if reason == 'unset':
                del os.environ[cli.REGISTRY_ENVIRONMENT_VARIABLE]
            elif reason == 'missing':
                self.registry.unlink()
            elif reason == 'pending':
                pending.touch()
            else:
                self.registry.write_text('{"schemaVersion": 1', encoding='utf-8')
            yield
        pending.unlink(missing_ok=True)
        self.publish(retired=False)

    @contextlib.contextmanager
    def decisive_read(self, answer: subprocess.CompletedProcess | Exception):
        """Only the resolver's read of one tenant gives ``answer``; every other process runs for real. Yields the resolver's calls."""
        reads, real = [], subprocess.run

        def run(argv, **options):
            if argv[:2] != ['node', str(cli.REGISTRY_RESOLVER)]:
                return real(argv, **options)
            reads.append(argv[2:])
            if argv[2].startswith('--'):
                return real(argv, **options)
            if isinstance(answer, Exception):
                raise answer
            return answer

        with mock.patch.object(subprocess, 'run', run):
            yield reads

    def purge(self, sleep=lambda _seconds: None) -> dict:
        return purge_effect.execute(
            {'action': 'purge', 'tenantId': TENANT, 'requestId': REQUEST_ID, 'settleSeconds': 60, 'config': {}},
            environ={purge_effect.STORE_ROOT_ENV: str(self.root / 'bucket')}, permit_fn=lambda _name: None, sleep=sleep)

    def objects(self) -> list[str]:
        return self.store.list(f'{TENANT}/')

    def test_an_upload_that_lands_after_the_retirement_is_deleted_by_the_delayed_purge(self):
        early = []

        def retire_and_purge_too_early():
            self.publish(retired=True)
            early.append(self.purge()['state'])

        code, answer = self.capture_command(before_upload=retire_and_purge_too_early)
        self.assertEqual((code, answer['status']), (cli.EXIT_OK, 'captured'))
        # What the wait is for: a purge during the capture answers `empty`, and the upload lands after it.
        self.assertEqual(early, ['empty'])
        self.assertEqual(len(self.objects()), 3)
        result = self.purge()
        self.assertEqual((result['state'], result['first_pass_deleted'], result['remaining']), ('empty', 3, 0))
        self.assertEqual(self.objects(), [])

    def test_a_capture_that_starts_after_the_retirement_uploads_nothing(self):
        self.capture_command()
        self.assertEqual(len(self.objects()), 3)
        self.publish(retired=True)
        self.assertEqual(self.purge()['state'], 'empty')
        self.runner.calls.clear()
        self.assertEqual(self.capture_command(), (cli.EXIT_OK, {'status': 'skipped', 'reason': 'retired', 'source': TENANT}))
        self.assertEqual((self.runner.calls, self.objects()), ([], []))

    def test_a_manual_copy_of_a_retired_tenant_is_skipped_like_any_other_capture(self):
        self.publish(retired=True)
        self.assertEqual(self.capture_command(candidate_of=TENANT), self.capture_command())
        self.assertEqual(self.capture_command(candidate_of=TENANT),
                         (cli.EXIT_OK, {'status': 'skipped', 'reason': 'retired', 'source': TENANT}))
        self.assertEqual((self.runner.calls, self.objects()), ([], []))

    def test_a_manual_copy_of_a_live_tenant_or_of_a_name_the_registry_does_not_bind_is_still_made(self):
        for name, retired in ((TENANT, False), ('unbound', True)):
            with self.subTest(name=name):
                self.publish(retired=retired)
                code, answer = self.capture_command(candidate_of=name)
                self.assertEqual((code, answer['status']), (cli.EXIT_OK, 'captured'))
                self.assertEqual(len(self.store.list(f'{name}/candidate/')), 3)

    def test_a_manual_copy_into_the_bucket_is_refused_when_no_registry_can_be_read(self):
        for reason in ('unset', 'missing', 'unreadable', 'pending'):
            name = f'copy_{reason}'
            with self.subTest(reason=reason), self.unusable_registry(reason):
                code, answer = self.capture_command(candidate_of=name, to_bucket=True)
                self.assertEqual(code, cli.EXIT_REFUSED)
                self.assertNotEqual(answer.get('status'), 'skipped')
                self.assertIn('LIWAN_TENANT_REGISTRY_PATH', self.stderr.getvalue())
                self.assertEqual((self.runner.calls, self.store.list(f'{name}/')), ([], []))

    def test_a_manual_copy_into_the_bucket_is_refused_when_the_read_that_decides_fails_alone(self):
        def answered(code: int, output: str) -> subprocess.CompletedProcess:
            return subprocess.CompletedProcess([], code, output, '')

        live = json.dumps({'database': 'liwan_scratch', 'filestore': 'liwan_scratch', 'retired': False})
        self.publish(retired=True)
        for failure, answer in {
            'unavailable': answered(2, ''),
            'unknown exit code': answered(1, live),
            'node itself broken': answered(3, ''),
            'killed': answered(-9, live),
            'timeout': subprocess.TimeoutExpired('node', cli.REGISTRY_TIMEOUT_SECONDS),
            'no node': FileNotFoundError('node'),
            'no output': answered(0, ''),
            'not an object': answered(0, '[]'),
            'no retired': answered(0, '{"database": "liwan_scratch", "filestore": "liwan_scratch"}'),
            'retired is not a boolean': answered(0, live.replace('false', '"true"')),
        }.items():
            with self.subTest(failure=failure), self.decisive_read(answer) as reads:
                code, _answer = self.capture_command(candidate_of=TENANT, to_bucket=True)
                self.assertEqual(code, cli.EXIT_REFUSED)
                self.assertIn('LIWAN_TENANT_REGISTRY_PATH', self.stderr.getvalue())
                self.assertEqual((self.runner.calls, self.objects()), ([], []))
                self.assertEqual(reads, [[str(self.registry), TENANT]])

    def test_a_manual_copy_into_the_bucket_of_a_retired_tenant_is_skipped(self):
        self.publish(retired=True)
        self.assertEqual(self.capture_command(candidate_of=TENANT, to_bucket=True),
                         (cli.EXIT_OK, {'status': 'skipped', 'reason': 'retired', 'source': TENANT}))
        self.assertEqual((self.runner.calls, self.objects()), ([], []))

    def test_a_manual_copy_into_the_bucket_of_a_live_tenant_or_an_unbound_name_is_made(self):
        for name in (TENANT, 'unbound'):
            with self.subTest(name=name):
                code, answer = self.capture_command(candidate_of=name, to_bucket=True)
                self.assertEqual((code, answer['status']), (cli.EXIT_OK, 'captured'))
                self.assertEqual(len(self.store.list(f'{name}/candidate/')), 3)
        with self.assertRaises(BackupError):  # every other reader still takes an unbound name for an error
            cli.registry_binding('unbound')

    def test_a_manual_copy_into_a_directory_needs_no_registry(self):
        for reason in ('unset', 'missing', 'unreadable', 'pending'):
            name = f'copy_{reason}'
            with self.subTest(reason=reason), self.unusable_registry(reason):
                code, answer = self.capture_command(candidate_of=name)
                self.assertEqual((code, answer['status']), (cli.EXIT_OK, 'captured'))
                self.assertEqual(len(self.store.list(f'{name}/candidate/')), 3)

    def test_a_capture_stuck_in_its_upload_ends_at_the_maximum_and_leaves_no_object(self):
        uploads = []

        def stuck(*_arguments):
            uploads.append(1)
            # Now the job is half a second short of the real maximum, and asks for the time of a workspace of any size.
            watch._job_started = time.monotonic() - (watch.MAXIMUM_JOB_SECONDS - 0.5)
            signal.setitimer(signal.ITIMER_REAL, 0)
            watch.cover(10 ** 18)
            time.sleep(30)

        with mock.patch.object(s3_client, '_copy_exact', stuck):
            code, answer = self.capture_command()
        self.assertEqual(uploads, [1])
        self.assertEqual((code, answer), (cli.EXIT_REFUSED, {'status': 'refused', 'reason': 'stage_ceiling'}))
        self.assertEqual([path for path in (self.root / 'bucket').rglob('*') if path.is_file()], [])

    def test_an_object_that_appears_during_the_purge_fails_it(self):
        self.capture_command()
        self.publish(retired=True)
        settled, late, listing = [], f'{TENANT}/hourly/late', FilesystemStore.list

        def list_then_land(store, prefix):
            keys = listing(store, prefix)
            if settled and not keys:  # the second pass saw an empty prefix: only the final listing is left
                self.store.put(late, b'late')
            return keys

        with mock.patch.object(FilesystemStore, 'list', list_then_land), self.assertRaisesRegex(EffectError, '^offsite_not_empty$'):
            self.purge(sleep=settled.append)
        self.assertEqual((settled, self.objects()), ([60], [late]))
        self.assertEqual(self.purge()['state'], 'empty')  # the retried step finishes the work

    def test_the_deletion_waits_longer_than_any_capture_may_live(self):
        declared = re.findall(r'^const CAPTURE_DRAIN_SECONDS = (\d+) \* (\d+)$', DELETION_RUNNER.read_text(encoding='utf-8'), re.MULTILINE)
        self.assertEqual(len(declared), 1, 'CAPTURE_DRAIN_SECONDS is not declared once as <hours> * <seconds>')
        hours, seconds = map(int, declared[0])
        self.assertGreater(hours * seconds, watch.MAXIMUM_JOB_SECONDS)


if __name__ == '__main__':
    unittest.main()
