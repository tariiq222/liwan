# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The on-demand backup effect through the real gate process: fake PostgreSQL clients, a filesystem store, no network."""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from deploy import s3_client
from deploy.backup import cli, daily, reports, runs, schedule, tenant_storage, watch
from deploy.backup.errors import BackupError
from deploy.backup.lock import LOCK_DIR_ENV, RELEASE_HOLD_FD_ENV, ReleaseHold, database_lock, lock_directory
from tools.shared_saas_lifecycle import effect_gate as gate
from tools.shared_saas_lifecycle import tenant_backup_effect as effect
from tools.shared_saas_lifecycle.odoo_effect import EffectError

ROOT = Path(__file__).resolve().parents[2]
REQUEST_ID = '687674dc-5789-4a99-b151-12d69f010cc3'
TENANT, DATABASE = 'acme', 'liwan_acme'
WAIT_SECONDS = 30
STEP_SECONDS = 5 * 60  # what one uploaded part or one downloaded file takes on the fake clock
PRUNE_KEYS = ('LIWAN_BACKUP_S3_PRUNE_ACCESS_KEY', 'LIWAN_BACKUP_S3_PRUNE_SECRET_KEY')
# `pg_dump` stops half way through its file while `block` lies beside it, as a long dump would.
CLIENTS = {
    'psql': 'echo 8192\n',
    'pg_dump': 'printf "PGDMP customer rows" > "$out"\n'
               'if [ -e "$here/block" ]; then echo $$ > "$here/dumping"; while [ -e "$here/block" ]; do sleep 0.05; done; fi\n',
    'pg_restore': 'cp "$here/$table.sql" "$out"\n',
}
CLIENT_HEADER = '''#!/bin/sh
here=$(dirname "$0")
while [ $# -gt 0 ]; do
  case "$1" in -f) out=$2; shift;; --table=*) table=${1#--table=};; esac
  shift
done
'''
TABLES = {
    'ir_module_module': 'COPY public.ir_module_module (id, name, state) FROM stdin;\n1\tbase\tinstalled\n\\.\n',
    'ir_attachment': 'COPY public.ir_attachment (id, name, store_fname, file_size, checksum) FROM stdin;\n\\.\n',
    'fs_storage': '-- PostgreSQL database dump complete\n',
}


def request(**over):
    return {'schemaVersion': 1, 'tenantId': TENANT, 'requestId': REQUEST_ID, **over}


@unittest.skipUnless(shutil.which('node'), 'node reads the tenant registry')
class Host(unittest.TestCase):
    """A host with the settings of the scheduled backup, one active workspace and one retired."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix='liwan-backup-now-')).resolve()
        self.addCleanup(shutil.rmtree, self.root)
        self.clients, self.work, self.store = self.root / 'clients', self.root / 'work', self.root / 'store'
        self.clients.mkdir()
        for name, body in CLIENTS.items():
            (self.clients / name).write_text(CLIENT_HEADER + body)
            (self.clients / name).chmod(0o755)
        for table, script in TABLES.items():
            (self.clients / f'{table}.sql').write_text(script)
        (self.root / 'data' / 'filestore' / DATABASE).mkdir(parents=True)
        keys = self.root / 'keys'
        keys.mkdir(mode=0o700)
        (keys / 'k1').write_text('correct horse battery staple\n')
        (keys / 'k1').chmod(0o600)
        self.registry = self.root / 'registry.json'
        self.registry.write_text(json.dumps({'schemaVersion': 1, 'snapshotRevision': 1, 'targets': [
            {'host': f'{name}.example', 'tenantId': name, 'database': f'liwan_{name}', 'filestore': f'liwan_{name}',
             'enabled': not retired, 'retired': retired, 'registryRevision': 1} for name, retired in ((TENANT, False), ('gone', True))]}))
        self.settings = {
            'PATH': os.environ['PATH'], cli.REGISTRY_ENVIRONMENT_VARIABLE: str(self.registry),
            schedule.ENV_WORK_ROOT: str(self.work), schedule.ENV_DATA_DIR: str(self.root / 'data'),
            schedule.ENV_PG_DUMP: str(self.clients / 'pg_dump'), schedule.ENV_STORE_ROOT: str(self.store),
            'LIWAN_BACKUP_KEYRING_DIR': str(keys), 'LIWAN_BACKUP_KEY_ID': 'k1', LOCK_DIR_ENV: str(self.root / 'locks'),
        }
        patcher = mock.patch.dict(os.environ, self.settings)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.config = schedule.ScheduleConfig.from_environment(self.settings)

    def start(self, body=None, scope=gate.BACKUP_SCOPE):
        """One connection to the gate as systemd starts it, still open."""
        child = subprocess.Popen(gate.child_argv(gate.__name__) + ['--scope', scope], cwd=ROOT, env=self.settings,
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        self.addCleanup(self.close, child)
        child.stdin.write(json.dumps({'effect': 'tenant_backup_effect'}) + '\n' + json.dumps(body or request()) + '\n')
        child.stdin.flush()
        return child

    @staticmethod
    def close(child):
        child.kill()
        child.wait()
        child.stdin.close()
        child.stdout.close()

    def answer(self, child):
        """Every line but the progress ones; none of them may name anything of the host."""
        text = child.stdout.read()
        for secret in (str(self.root), DATABASE, 'pg_dump', 'k1', 'hourly', 'staple'):
            self.assertNotIn(secret, text)
        return [line for line in map(json.loads, text.splitlines()) if line != {'progress': True}]

    def refusal(self, code, body=None):
        self.assertEqual([{'error_code': code}, {'exit': 1}], self.answer(self.start(body)))

    def capture_now(self):
        result, end = self.answer(self.start())
        self.assertEqual({'exit': 0}, end)
        self.assertEqual({'state', 'capturedAt'}, set(result['result']))
        self.assertEqual('captured', result['result']['state'])
        return datetime.fromisoformat(result['result']['capturedAt'].replace('Z', '+00:00'))

    def keys(self):
        return s3_client.FilesystemStore(self.store).list(f'{TENANT}/')

    def scheduled_capture(self, at):
        code, _report = schedule.invoke_cli([*self.config.capture_arguments(TENANT, 'hourly'), '--now', at.isoformat()])
        self.assertEqual(cli.EXIT_OK, code)

    @contextlib.contextmanager
    def capture_in_progress(self):
        """An on-demand capture that holds the workspace's lock until the block ends."""
        (self.clients / 'block').touch()
        child = self.start()
        deadline = time.monotonic() + WAIT_SECONDS
        while not (self.clients / 'dumping').exists() or not (self.clients / 'dumping').read_text().strip():
            self.assertLess(time.monotonic(), deadline, 'the dump did not start')
            time.sleep(0.02)
        try:
            yield child
        finally:
            (self.clients / 'block').unlink()


class CaptureTest(Host):
    def test_the_copy_is_an_ordinary_hourly_one_and_the_scheduled_prune_removes_it_by_its_rule(self):
        captured_at = self.capture_now()
        prefix = f'{TENANT}/hourly/{captured_at:%Y-%m-%dT%H%M%SZ}/'
        on_demand = self.keys()
        self.assertEqual(3, len(on_demand))
        self.assertTrue(all(key.startswith(prefix) for key in on_demand), on_demand)
        self.scheduled_capture(captured_at + timedelta(hours=1))
        scheduled = sorted(set(self.keys()) - set(on_demand))
        self.assertEqual([key.rsplit('/', 1)[1] for key in on_demand], [key.rsplit('/', 1)[1] for key in scheduled])
        for age, left in ((timedelta(days=6), sorted(on_demand + scheduled)), (timedelta(days=7, hours=2), scheduled)):
            code, _report = schedule.invoke_cli(['prune', '--tenant', TENANT, '--work-root', str(self.work), '--store-root', str(self.store),
                                                 '--now', (captured_at + age).isoformat()])
            self.assertEqual((cli.EXIT_OK, left), (code, self.keys()))

    def test_it_writes_no_schedule_state_and_leaves_no_file_behind(self):
        left = self.work / effect.WORK_DIRECTORY / 'capture-killed'
        left.mkdir(parents=True)
        (left / 'database.dump').write_text('customer rows of a killed run')
        self.capture_now()
        self.assertEqual([], list(self.work.iterdir()))

    def test_what_a_killed_run_left_is_gone_before_the_next_dump(self):
        left = self.work / effect.WORK_DIRECTORY / 'capture-killed'
        left.mkdir(parents=True)
        (left / 'database.dump').write_text('customer rows of a killed run')
        with self.capture_in_progress():
            self.assertFalse(left.exists())

    def test_a_capture_reports_that_it_moves(self):
        out = io.StringIO()
        self.addCleanup(watch.report_progress_to, lambda: None)
        with mock.patch.object(watch, 'PROGRESS_SECONDS', 0):  # every move is reported, not one in 30 seconds
            self.assertEqual(0, effect.main(io.StringIO(json.dumps(request()) + '\n'), out))
        *progress, result = map(json.loads, out.getvalue().splitlines())
        self.assertIn({'progress': True}, progress)  # without it the gate and the worker end a long capture as silent
        self.assertEqual('captured', result['result']['state'])

    def assert_never_silent(self, transport, spent, environ):
        """A capture that spends `spent[0]` seconds in `transport`, more than the silence limit, is never quiet for longer than one step."""
        said = []

        class Stream(io.StringIO):
            def write(self, text):
                said.append(spent[0])
                return super().write(text)

        clock = SimpleNamespace(monotonic=lambda: time.monotonic() + spent[0])
        self.addCleanup(watch.report_progress_to, lambda: None)
        with mock.patch.dict(os.environ, environ), mock.patch.object(watch, 'time', clock), mock.patch.object(watch, '_reported_at', 0.0), \
                mock.patch.object(s3_client, 'urlopen_transport', transport), mock.patch.object(s3_client, 'MULTIPART_PART_BYTES', 1024):
            self.assertEqual(0, effect.main(io.StringIO(json.dumps(request()) + '\n'), Stream()))
        self.assertGreater(spent[0], gate.SILENCE_LIMIT)
        moments = [0, *said, spent[0]]
        self.assertLessEqual(max(later - earlier for earlier, later in zip(moments, moments[1:])), STEP_SECONDS)

    def test_an_upload_longer_than_the_silence_limit_keeps_reporting(self):
        spent = [0]

        def transport(message):
            query = parse_qs(urlsplit(message.url).query, keep_blank_values=True)
            if message.method == 'GET':
                return 200, {}, b'<ListBucketResult><IsTruncated>false</IsTruncated></ListBucketResult>'
            if 'uploads' in query:
                return 200, {}, b'<InitiateMultipartUploadResult><UploadId>one</UploadId></InitiateMultipartUploadResult>'
            if 'partNumber' in query:
                spent[0] += STEP_SECONDS
            return 200, {'etag': '"part"'}, b'<CompleteMultipartUploadResult/>'

        bucket = {name: 'https://bucket.invalid' for name, _field in s3_client.ENVIRONMENT_FIELDS}
        self.assert_never_silent(transport, spent, {**bucket, schedule.ENV_STORE_ROOT: ''})

    def test_a_download_of_external_files_longer_than_the_silence_limit_keeps_reporting(self):
        spent, payload = [0], b'invoice'
        location = {'endpoint': 'https://fixture.compat.objectstorage.me-jeddah-1.oraclecloud.com', 'bucket': 'liwan-tenant-acme',
                    'access_key': 'fixture-access', 'secret_key': 'fixture-secret'}
        config = self.root / 'storage.json'
        config.write_text(json.dumps({'schema_version': 1, 'tenants': {TENANT: {'database': DATABASE, 'source': location}}}))
        config.chmod(0o600)
        options = {**tenant_storage.PROVISIONED_OPTIONS, 'endpoint_url': location['endpoint'], 'key': 'fixture-access', 'secret': 'fixture-secret'}
        (self.clients / 'fs_storage.sql').write_text(
            f'COPY public.fs_storage ({", ".join(tenant_storage.STORAGE_COLUMNS)}) FROM stdin;\n'
            f'{tenant_storage.STORAGE_CODE}\ts3\t{location["bucket"]}\t{json.dumps(options)}\tf\n\\.\n')
        rows = ''.join(f'{number}\tinvoice\t{tenant_storage.STORAGE_CODE}://47/invoice-{number}\t{len(payload)}\t{hashlib.sha1(payload).hexdigest()}\n'
                       for number in range(12))
        (self.clients / 'ir_attachment.sql').write_text(TABLES['ir_attachment'].replace('\\.\n', rows + '\\.\n'))

        def transport(message):
            if message.method == 'GET':
                spent[0] += STEP_SECONDS
                message.download.write(payload)
            return 200, {'content-length': str(len(payload))}, b''

        self.assert_never_silent(transport, spent, {tenant_storage.CONFIG_ENV: str(config)})

    def test_a_workspace_that_is_retired_or_not_bound_is_refused(self):
        for tenant, code in (('gone', 'workspace_retired'), ('nobody', 'workspace_not_bound'), ('control-plane', 'workspace_not_bound')):
            with self.subTest(tenant=tenant):
                self.refusal(code, request(tenantId=tenant))
        self.registry.write_text('{')
        self.refusal('backup_failed')  # an unreadable registry says nothing about the workspace
        self.assertFalse(self.store.exists() and any(self.store.iterdir()))

    def test_only_the_backup_instance_runs_it(self):
        for scope in (gate.LOCAL_SCOPE, gate.NETWORK_SCOPE):
            with self.subTest(scope=scope):
                self.assertEqual([{'error_code': 'effect_scope_refused'}, {'exit': 2}], self.answer(self.start(scope=scope)))


class LockTest(Host):
    def test_a_running_scheduled_capture_refuses_the_call_and_goes_on(self):
        with database_lock(DATABASE):  # what the scheduled capture holds
            self.refusal('backup_in_progress')
            with self.assertRaises(BackupError), database_lock(DATABASE):
                self.fail('the scheduled capture lost its lock')
        self.assertFalse(self.store.exists() and self.keys())
        self.scheduled_capture(datetime.now(timezone.utc))
        self.assertEqual(3, len(self.keys()))

    def test_a_database_a_release_holds_is_workspace_held(self):
        hold = ReleaseHold(lock_directory())
        self.addCleanup(hold.release)
        self.assertEqual([], hold.acquire([DATABASE], wait_seconds=0))
        self.refusal('workspace_held')

    def test_a_scheduled_run_that_meets_the_capture_reports_busy_and_its_daily_copy_stays_owed(self):
        now = datetime.now(timezone.utc)
        self.scheduled_capture(now - timedelta(minutes=10))
        alerts, stderr, codes = [], io.StringIO(), []

        def invoke(argv):
            code, report = schedule.invoke_cli(argv)
            codes.append((argv[0], code))
            return code, report

        with self.capture_in_progress() as child:
            with contextlib.redirect_stderr(stderr):
                code = schedule.run(self.config, now=now.replace(hour=12, minute=15), tenants=lambda: [TENANT], invoke=invoke,
                                    alert=lambda argv: alerts.append(argv) or 0)
        self.assertEqual((schedule.EXIT_OK, []), (code, alerts))
        self.assertEqual([('capture', cli.EXIT_HELD)] * 2, [entry for entry in codes if entry[0] == 'capture'])  # hourly, then the due daily
        self.assertIn(f'{TENANT}: daily busy: another backup of it is running', stderr.getvalue())
        self.assertEqual('owed', daily.read(self.config.daily_path(TENANT)).state)
        self.assertEqual(runs.OUTCOME_HELD, runs.read_runs(self.work)[TENANT]['outcome'])
        self.assertEqual('captured', self.answer(child)[0]['result']['state'])  # and the run did not disturb the capture


class SettingsTest(Host):
    def test_the_effect_gets_every_variable_a_scheduled_capture_reads(self):
        class Recorded(dict):
            """The environment, noting every name a capture looks up in it."""
            names = set()

            def get(self, name, default=None):
                self.names.add(name)
                return super().get(name, default)

            def __getitem__(self, name):
                self.names.add(name)
                return super().__getitem__(name)

        bucket = {name: 'https://bucket.invalid' for name, _field in s3_client.ENVIRONMENT_FIELDS}
        environ = Recorded({name: value for name, value in {**os.environ, **bucket}.items() if name != schedule.ENV_STORE_ROOT})
        with mock.patch.object(os, 'environ', environ), \
                mock.patch.object(s3_client, 'S3Store', lambda *_args, **_kwargs: s3_client.FilesystemStore(self.store)):
            config = schedule.ScheduleConfig.from_environment(os.environ)
            code, _report = schedule.invoke_cli(config.capture_arguments(TENANT, 'hourly'))
        self.assertEqual(cli.EXIT_OK, code)
        read = {name for name in environ.names if isinstance(name, str) and name.startswith('LIWAN_')}
        self.assertLessEqual({tenant_storage.CONFIG_ENV, schedule.ENV_STORE_ROOT, LOCK_DIR_ENV, *bucket}, read, 'the record lost its grip on the capture')
        handed = set(gate.child_env(dict.fromkeys(read, 'x'), gate.BACKUP_EFFECT, None, gate.BACKUP_SCOPE))
        # Only what an on-demand capture must not have: the schedule's report directory and the hold a release passes to its own captures.
        self.assertEqual({reports.REPORT_DIR_ENV, RELEASE_HOLD_FD_ENV}, read - handed)


class StopTest(Host):
    def test_a_closed_stream_stops_the_capture_and_leaves_nothing(self):
        with self.capture_in_progress() as child:
            self.assertTrue(list(self.work.glob(f'{effect.WORK_DIRECTORY}/capture-*/snapshot/database.dump')))  # customer rows, in plaintext
            dump = int((self.clients / 'dumping').read_text())
            child.stdin.close()
            self.assertNotEqual(0, child.wait(WAIT_SECONDS))
        self.assertEqual('', child.stdout.read())  # no result and no zero exit: the control plane closes the job as failed
        with self.assertRaises(ProcessLookupError):
            os.kill(dump, 0)
        self.assertEqual([], list(self.work.iterdir()))
        self.assertEqual([], self.keys())
        with database_lock(DATABASE):  # the lock went with the capture
            pass

    def test_a_stopped_unit_never_ends_with_a_result(self):
        with self.capture_in_progress() as child:
            child.send_signal(signal.SIGTERM)
            lines = self.answer(child)
        self.assertEqual([{'exit': 1}], [line for line in lines if 'exit' in line])
        self.assertFalse([line for line in lines if 'result' in line])
        self.assertEqual([], list(self.work.iterdir()))

    def test_a_stop_during_the_upload_aborts_it_and_a_second_signal_does_not_cut_the_clean_up_short(self):
        sent, answered = [], []

        def transport(message):
            answer = reply(message)
            answered.append(message.method)
            return answer

        def reply(message):
            query = parse_qs(urlsplit(message.url).query, keep_blank_values=True)
            sent.append((message.method, 'uploadId' in query))
            if message.method == 'GET':
                return 200, {}, b'<ListBucketResult><IsTruncated>false</IsTruncated></ListBucketResult>'
            if message.method == 'POST':
                return 200, {}, b'<InitiateMultipartUploadResult><UploadId>one</UploadId></InitiateMultipartUploadResult>'
            os.kill(os.getpid(), signal.SIGTERM)  # during the part, and again during the abort
            return 204, {}, b''

        credentials = s3_client.Credentials(access_key='a', secret_key='s', region='r', endpoint='https://bucket.invalid', bucket='b')
        out = io.StringIO()
        self.addCleanup(watch.report_progress_to, lambda: None)
        with mock.patch.object(cli, 'build_store', return_value=s3_client.S3Store(credentials, transport=transport)):
            self.assertEqual(1, effect.main(io.StringIO(json.dumps(request()) + '\n'), out))
        self.assertEqual({'error_code': 'backup_failed'}, json.loads(out.getvalue().splitlines()[-1]))
        self.assertEqual([('GET', False), ('POST', False), ('PUT', True), ('DELETE', True)], sent)  # never completed, and aborted
        self.assertEqual(['GET', 'POST', 'DELETE'], answered)  # the second signal came during the abort and did not interrupt it
        self.assertEqual([], list(self.work.iterdir()))


class AnswerTest(unittest.TestCase):
    def test_every_refusal_of_the_capture_has_its_word(self):
        refused = {word: json.dumps({'status': 'refused', 'reason': word}) for word in effect.REFUSAL_WORDS}
        for code, report, expected in (
                *((cli.EXIT_REFUSED, report, word) for word, report in refused.items()),
                (cli.EXIT_HELD, refused['backup_in_progress'], 'backup_in_progress'), (cli.EXIT_HELD, '', 'workspace_held'),
                (cli.EXIT_OBJECT_STORAGE, refused['object_storage_unsupported'], 'object_storage_unsupported'),
                (cli.EXIT_TRANSIENT, '', 'provider_unavailable'), (cli.EXIT_REFUSED, '', 'backup_failed'),
                (cli.EXIT_REFUSED, '{"reason": "/srv/liwan"}', 'backup_failed'), (cli.EXIT_OK, '{}', 'backup_failed'),
                (cli.EXIT_OK, json.dumps({'status': 'skipped', 'reason': 'retired', 'source': TENANT}), 'workspace_retired')):
            with self.subTest(code=code, report=report), self.assertRaises(EffectError) as caught:
                effect.outcome(code, report, TENANT)
            self.assertEqual(expected, str(caught.exception))

    def test_a_receipt_of_another_workspace_or_class_is_no_success(self):
        receipt = {'status': 'captured', 'tenant': TENANT, 'kind': 'hourly', 'captured_at': '2026-12-24T101112Z'}
        self.assertEqual({'state': 'captured', 'capturedAt': '2026-12-24T10:11:12Z'}, effect.outcome(cli.EXIT_OK, json.dumps(receipt), TENANT))
        for wrong in ({'tenant': 'other'}, {'kind': 'daily'}, {'captured_at': 'now'}):
            with self.subTest(wrong=wrong), self.assertRaises(EffectError):
                effect.outcome(cli.EXIT_OK, json.dumps({**receipt, **wrong}), TENANT)

    def test_the_words_are_those_of_the_wire_contract(self):
        self.assertEqual({'workspace_held', 'backup_in_progress', 'workspace_not_bound', 'workspace_retired', 'storage_insufficient',
                          'artifact_stalled', 'stage_ceiling', 'artifact_limit', 'object_storage_unsupported', 'provider_unavailable',
                          'backup_failed', 'request_invalid'}, effect.ERROR_CODES)

    def test_a_malformed_request_is_refused_and_an_unexpected_error_names_nothing(self):
        self.addCleanup(watch.report_progress_to, lambda: None)
        for bad in ('{', '[]', json.dumps(request(schemaVersion=2)), json.dumps(request(tenantId='../x')), json.dumps(request(requestId='x')),
                    json.dumps(request(config={}))):
            out = io.StringIO()
            with self.subTest(bad=bad):
                self.assertEqual(1, effect.main(io.StringIO(bad + '\n'), out))
                self.assertEqual({'error_code': 'request_invalid'}, json.loads(out.getvalue()))
        out = io.StringIO()
        with mock.patch.object(effect, 'execute', side_effect=RuntimeError('/srv/liwan leaked')):
            self.assertEqual(1, effect.main(io.StringIO(json.dumps(request()) + '\n'), out))
        self.assertEqual({'error_code': 'backup_failed'}, json.loads(out.getvalue()))


class EnvironmentTest(unittest.TestCase):
    def test_the_effect_gets_every_setting_of_the_scheduled_capture_and_none_of_the_rest(self):
        example = (ROOT / 'deploy/control-plane/tenant-backup.env.example').read_text()
        names = set(re.findall(r'(?m)^(?:# )?([A-Z][A-Z0-9_]+)=', example))
        unused = {name for name in names if name.startswith('LIWAN_ALERT_')} | {*PRUNE_KEYS, 'LIWAN_BACKUP_REPORT_DIR'}
        env = {name: 'x' for name in names}
        child = gate.child_env(env, gate.BACKUP_EFFECT, None, gate.BACKUP_SCOPE)
        self.assertEqual(names - unused, set(child) - {'PATH', 'PYTHONUNBUFFERED'})
        self.assertLessEqual({schedule.ENV_WORK_ROOT, schedule.ENV_STORE_ROOT, LOCK_DIR_ENV, 'PGPASSFILE'}, set(child))

    def test_the_lock_directory_is_the_scheduled_ones_and_never_one_of_the_gates_own(self):
        self.assertNotIn(LOCK_DIR_ENV, gate.child_env({}, gate.BACKUP_EFFECT, None, gate.BACKUP_SCOPE))


if __name__ == '__main__':
    unittest.main()
