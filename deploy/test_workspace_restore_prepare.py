# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The restore of one workspace beside its live database: its locks, its containers, its copy, and the commands that drive it.

The scripts that create and drop the copy run through ``/bin/sh`` against a throwaway PostgreSQL server, and after each of
their statements the listing the shared Odoo uses (``odoo-addons/liwan_shared_dbselect``) is asked, as the role it uses,
whether it sees the copy. Compose is faked, so nothing here starts a container.
"""
from __future__ import annotations

import errno
import hashlib
import importlib.util
import io
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from contextlib import redirect_stderr, redirect_stdout, suppress
from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock
from urllib.parse import urlsplit

from deploy import s3_client, test_backup
from deploy.alerts import DEFAULT_DISK_USAGE_PERCENT
from deploy.backup import artifact, disk_space, tenant_restore, tenant_storage
from deploy.backup.bucket import DirectoryBucket
from deploy.backup.capture import capture
from deploy.backup.cli import REGISTRY_ENVIRONMENT_VARIABLE, REGISTRY_RESOLVER
from deploy.backup.errors import (
    BackupError,
    BackupHeldError,
    NamedRefusalError,
    ObjectStorageUnsupportedError,
    RestoreBusyError,
    StorageInsufficientError,
)
from deploy.backup.keyring import (
    KEY_ID_ENVIRONMENT_VARIABLE,
    KEYRING_ENVIRONMENT_VARIABLE,
    Keyring,
)
from deploy.backup.lock import (
    LOCK_DIR_ENV,
    RELEASE_DATABASE,
    ReleaseHold,
    database_lock,
    databases_with_helpers,
    helpers_hold,
    lock_directory,
    restore_lock,
    shared_hold,
)
from deploy.backup.manifest import STAMP_FORMAT
from deploy.backup.recover import PinnedArtifact
from deploy.backup.snapshot import CaptureSource
from deploy.release import release
from deploy.release.tenant_postgres import (
    ODOO_RUNTIME_ROLE,
    tenant_bootstrap_sql,
    tenant_create_database_sql,
    tenant_isolation_statements,
)
from deploy.restore import (
    cli,
    discard,
    prepare,
    release_state,
    workspace_copy,
)
from deploy.restore import record as record_files
from deploy.restore.stack import (
    DB_SERVICE,
    CodedRefusalError,
    RestoreStageError,
    RestoreTerminated,
    RuntimeConfig,
    Stack,
)
from deploy.restore.workspace_copy import (
    CopyExistsError,
    CopyNames,
    CopyOfAnotherTenantError,
    CopyState,
    CopyUnprovenError,
    WorkspaceCopy,
)
from deploy.s3_client import FilesystemStore
from deploy.test_backup_bucket import FakeS3Transport
from deploy.test_tenant_backup_storage import ENDPOINT, location
from tools.shared_saas_lifecycle.test_runtime_role_postgres import (
    PG_DUMP,
    PG_RESTORE,
    cluster_environment,
)
from tools.shared_saas_lifecycle.test_tenant_drop_effect import (
    POSTGRES,
    POSTGRES_AVAILABLE,
    PostgresCluster,
)

REPO = Path(__file__).resolve().parents[1]
# The clients beside the server's own initdb. A capture runs a client by its resolved path, and on Debian and Ubuntu
# /usr/bin/pg_dump and /usr/bin/psql link to pg_wrapper, which picks its program by the name it is called by.
CLIENTS = Path(POSTGRES['initdb'] or '').parent
DATABASE = 'customerdb'
PROJECT = 'liwan-shared-test'


def require_on_ci(available: object, missing: str) -> None:
    """Fail on CI without ``available``: there the run must not pass without the tests that need it, which are skipped elsewhere."""
    if not available and os.environ.get('GITHUB_ACTIONS') == 'true':
        raise AssertionError(missing)


require_on_ci(POSTGRES_AVAILABLE and PG_DUMP and PG_RESTORE and shutil.which('node'), 'the PostgreSQL programs and node are needed by the workspace restore tests')


def shared_dbselect():
    """The server-wide module of the shared Odoo, by path: it imports Odoo only inside the server."""
    spec = importlib.util.spec_from_file_location('liwan_shared_dbselect_prepare', REPO / 'odoo-addons/liwan_shared_dbselect/__init__.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class SessionCluster(PostgresCluster):
    """The throwaway server, asked about itself over one ``psql`` a role that stays open: starting one a question is most of what a test
    would wait for. Only the maintenance database is asked that way, so no database a test drops or looks for sessions on has one.
    """

    ANSWERED = 'the-question-is-answered'

    def __init__(self) -> None:
        self.sessions: dict[tuple[int, str | None], tuple[subprocess.Popen, object]] = {}  # by process: a forked run opens its own
        super().__init__()

    def sql(self, database, statement, role=None):
        if database != 'postgres':
            return super().sql(database, statement, role=role)
        key = (os.getpid(), role)
        if key not in self.sessions:
            argv = list(self.argv)
            if role:
                argv[argv.index('-U') + 1] = role
            errors = tempfile.TemporaryFile()  # noqa: SIM115 -- lives as long as the session, closed by close()
            self.sessions[key] = (subprocess.Popen([*argv, '-X', '-q', '-At', '-v', 'ON_ERROR_STOP=1', '-d', database],
                                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors), errors)
        session, errors = self.sessions[key]
        session.stdin.write(f'{statement}\n;\n\\echo {self.ANSWERED}\n'.encode())
        session.stdin.flush()
        lines = []
        while (line := session.stdout.readline().decode()) != f'{self.ANSWERED}\n':
            if not line:  # psql stopped at an error
                code, said = self.close(*self.sessions.pop(key))
                raise subprocess.CalledProcessError(code, session.args, ''.join(lines).encode(), said)
            lines.append(line)
        return ''.join(lines).strip()

    @staticmethod
    def close(session: subprocess.Popen, errors) -> tuple[int, bytes]:
        """Its exit code and what it said on stderr."""
        with errors:
            session.communicate()
            errors.seek(0)
            return session.returncode, errors.read()

    def stop(self):
        for key in [key for key in self.sessions if key[0] == os.getpid()]:
            self.close(*self.sessions.pop(key))
        super().stop()


class TestSharedHold(test_backup.PipelineCase):
    def exclusive(self) -> ReleaseHold:
        hold = ReleaseHold(lock_directory())
        self.addCleanup(hold.release)
        return hold

    def test_two_shared_holders_and_a_capture_run_together_and_keep_a_release_out(self):
        release = self.exclusive()
        with shared_hold(DATABASE), shared_hold(DATABASE), database_lock(DATABASE):
            self.assertEqual(release.acquire([DATABASE], wait_seconds=0), [DATABASE])
        self.assertEqual(release.acquire([DATABASE], wait_seconds=0), [])

    def test_it_is_refused_while_a_release_holds_the_database_and_free_after_it(self):
        release = self.exclusive()
        self.assertEqual(release.acquire([DATABASE], wait_seconds=0), [])
        with self.assertRaisesRegex(BackupHeldError, DATABASE), shared_hold(DATABASE):
            self.fail('the run must not start')
        with shared_hold('otherdb'):
            pass
        release.release()
        with shared_hold(DATABASE):
            pass

    def test_an_exception_frees_it(self):
        with suppress(ZeroDivisionError), shared_hold(DATABASE):
            raise ZeroDivisionError
        self.assertEqual(self.exclusive().acquire([DATABASE], wait_seconds=0), [])


class TestRestoreLock(test_backup.PipelineCase):
    def assert_busy(self) -> None:
        with self.assertRaises(RestoreBusyError) as raised, restore_lock(DATABASE):
            self.fail('the run must not start')
        self.assertIsInstance(raised.exception, NamedRefusalError)
        self.assertEqual(raised.exception.CODE, 'restore_in_progress')

    def test_a_second_run_on_the_database_is_refused_and_everything_else_goes_on(self):
        with restore_lock(DATABASE):
            self.assert_busy()
            with restore_lock('otherdb'), shared_hold(DATABASE), database_lock(DATABASE):
                pass
        with restore_lock(DATABASE):
            pass

    def test_an_exception_frees_it(self):
        with suppress(ZeroDivisionError), restore_lock(DATABASE):
            raise ZeroDivisionError
        with restore_lock(DATABASE):
            pass

    def test_a_killed_process_frees_it(self):
        with subprocess.Popen(
            [sys.executable, '-B', '-c',
             ('import sys; sys.path.insert(0, sys.argv[1]); '
              'from deploy.backup.lock import restore_lock; '
              'held = restore_lock(sys.argv[2]); held.__enter__(); '
              'print("held", flush=True); sys.stdin.read()'), str(REPO), DATABASE],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
        ) as holder:
            try:
                self.assertEqual(holder.stdout.readline().strip(), 'held')
                self.assert_busy()
            finally:
                holder.kill()
        with restore_lock(DATABASE):
            pass

    def test_a_link_in_place_of_the_lock_file_is_refused(self):
        (lock_directory() / f'{DATABASE}.restore').symlink_to(self.root / 'elsewhere')
        with self.assertRaisesRegex(BackupError, 'cannot open the backup lock'), restore_lock(DATABASE):
            self.fail('the run must not start')


class TestHelpersHold(test_backup.PipelineCase):
    def test_a_run_is_seen_by_every_other_database_for_as_long_as_one_of_its_processes_lives(self):
        self.assertEqual(databases_with_helpers(besides=DATABASE), [])
        with helpers_hold(DATABASE) as descriptor:
            left_behind = subprocess.Popen(['sleep', '60'], pass_fds=(descriptor,))
        self.addCleanup(left_behind.wait)
        self.addCleanup(left_behind.kill)
        self.assertEqual((databases_with_helpers(besides='otherdb'), databases_with_helpers(besides=DATABASE)), ([DATABASE], []))
        with self.assertRaises(RestoreBusyError), helpers_hold(DATABASE):
            self.fail('the next run on the same database must not start')
        left_behind.kill()
        left_behind.wait()
        with helpers_hold(DATABASE):
            pass
        self.assertEqual(databases_with_helpers(besides='otherdb'), [])

    def test_a_hold_that_cannot_be_looked_at_is_not_a_free_one(self):
        (lock_directory() / f'{DATABASE}.helpers').symlink_to(self.root / 'elsewhere')
        with self.assertRaisesRegex(BackupError, 'cannot open the backup lock'):
            databases_with_helpers(besides='otherdb')


class TestStackContainers(unittest.TestCase):
    def test_a_container_carries_the_mark_of_its_caller_and_is_removed_by_that_name(self):
        calls = []

        def runner(argv, **_kwargs):
            calls.append(argv)
            if argv[:2] == ['docker', 'compose']:
                raise subprocess.TimeoutExpired(argv, 1)

        stack = Stack(RuntimeConfig(PROJECT, Path('/compose.yml'), Path('/env'), Path('/state')), runner, container_mark='-restore-')
        with self.assertRaisesRegex(RestoreStageError, 'timeout'):
            stack.db_script('create', 'true', DATABASE)
        run, removed = calls
        name = run[run.index('--name') + 1]
        self.assertRegex(name, rf'^{PROJECT}-restore-[a-f0-9]{{8}}-create$')
        self.assertEqual(removed, ['docker', 'rm', '--force', name])


@unittest.skipUnless(POSTGRES_AVAILABLE, 'initdb, pg_ctl and psql are required for the real PostgreSQL tests')
class TestCopyDatabase(unittest.TestCase):
    """The copy of a live tenant is never in the list Odoo serves and runs cron on, from its creation until it is gone."""

    LIVE = 'liwan_live'

    @classmethod
    def setUpClass(cls):
        cls.cluster = SessionCluster()
        cls.addClassCleanup(cls.cluster.stop)
        cls.listing = shared_dbselect().CONNECTABLE_DATABASES_SQL.replace('%s', "('postgres', 'template0')")
        cls.cluster.sql('postgres', f'CREATE DATABASE {cls.LIVE}')
        for statement in tenant_isolation_statements(cls.LIVE, ODOO_RUNTIME_ROLE):
            cls.cluster.sql('postgres', statement)

    def setUp(self):
        self.copy = 'liwan_copy_' + uuid.uuid4().hex[:16]
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.seen = Path(directory.name) / 'seen'

    def script(self, text: str) -> subprocess.CompletedProcess:
        """One stage as the ``db`` container runs it, with the service host replaced by the throwaway server."""
        text = text.replace(f'-h {DB_SERVICE} ', f'-h {self.cluster.socket} -p {self.cluster.port} ')
        return subprocess.run(['/bin/sh', '-c', text, 'liwan-restore', self.copy], stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, check=False, env=cluster_environment(self.cluster))

    def listed(self) -> list[str]:
        return self.cluster.sql('postgres', self.listing, role=ODOO_RUNTIME_ROLE).splitlines()

    def state(self) -> str:
        """``<template>|<open>|<odoo holds CONNECT>`` of the copy, empty when it does not exist."""
        return self.cluster.sql('postgres', self.state_sql())

    def state_sql(self) -> str:
        return ("SELECT datistemplate, datallowconn, has_database_privilege('odoo', oid, 'CONNECT') "
                f"FROM pg_database WHERE datname = '{self.copy}'")

    def make_copy(self, *, ai: bool = False) -> None:
        """The copy as ``prepare`` leaves it; the listing is asked after every statement."""
        done = self.script(tenant_restore.create_database_script(self.copy, DB_SERVICE, template=True))
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertEqual(self.listed(), [self.LIVE])
        grants = (f'GRANT CONNECT ON DATABASE {self.copy} TO liwan_ai',) if ai else ()
        for statement in (*tenant_isolation_statements(self.copy, ODOO_RUNTIME_ROLE), *grants):
            self.cluster.sql('postgres', statement)
            self.assertEqual(self.listed(), [self.LIVE])
        self.assertEqual(self.state(), 't|t|t')

    def observed_drop(self, *, kill_after: int | None = None) -> str:
        """The drop script with a probe after each of its statements, and a SIGKILL of psql after statement ``kill_after``."""
        head, body, tail = self.drop_parts()
        ask = shlex.join([POSTGRES['psql'], '-X', '-q', '-At', '-d', 'postgres', '-U', ODOO_RUNTIME_ROLE])
        probe = f'\\! ({ask} -c {shlex.quote(self.listing)}; echo =; {ask} -c {shlex.quote(self.state_sql())}; echo +) >> {self.seen}'
        lines = []
        for number, statement in enumerate(body):
            if number == kill_after:
                break
            lines += [statement, probe]
        if kill_after is not None:
            lines.append('\\! kill -9 $PPID')
        return '\n'.join([head, *lines, tail])

    def drop_parts(self) -> tuple[str, list[str], str]:
        """The shell part of the script, its statements (one a line) and the end of the here-document."""
        head, _, rest = tenant_restore.drop_template_script(self.copy, DB_SERVICE).partition("'LIWAN_DROP_COPY'\n")
        body, _, _ = rest.partition('\nLIWAN_DROP_COPY\n')
        return head + "'LIWAN_DROP_COPY'", body.split('\n'), 'LIWAN_DROP_COPY\n'

    def observations(self) -> list[tuple[list[str], str]]:
        """``(listed databases, state of the copy)`` after each statement that ran."""
        if not self.seen.exists():
            return []
        parts = [part.split('=\n') for part in self.seen.read_text(encoding='utf-8').split('+\n')[:-1]]
        self.seen.unlink()
        return [(listed.splitlines(), state.strip()) for listed, state in parts]

    def test_a_copy_that_is_no_template_would_be_listed(self):
        """The control: what the listing answers is the template mark, not something else about the copy."""
        self.assertEqual(self.script(tenant_restore.create_database_script(self.copy, DB_SERVICE)).returncode, 0)
        self.addCleanup(self.cluster.sql, 'postgres', f'DROP DATABASE {self.copy}')
        for statement in tenant_isolation_statements(self.copy, ODOO_RUNTIME_ROLE):
            self.cluster.sql('postgres', statement)
        self.assertEqual(self.listed(), [self.copy, self.LIVE])

    def check_drop_from_every_statement(self, *, ai: bool) -> None:
        statements = len(self.drop_parts()[1])
        for kill_after in range(statements + 1):
            with self.subTest(killed_after=kill_after):
                self.make_copy(ai=ai)
                killed = self.script(self.observed_drop(kill_after=kill_after))
                self.assertEqual(killed.returncode, -signal.SIGKILL, killed.stderr)
                observed = self.observations()
                self.assertEqual(len(observed), kill_after)
                self.assertEqual(self.cluster.exists(self.copy), kill_after < statements)
                self.assertEqual(self.listed(), [self.LIVE])
                finished = self.script(self.observed_drop())
                self.assertEqual(finished.returncode, 0, finished.stderr)
                observed += self.observations()
                self.assertEqual(len(observed), kill_after + statements)
                for listed, state in observed:
                    self.assertEqual(listed, [self.LIVE])
                    # Not a template any more only once nobody can connect and `odoo` holds no grant.
                    self.assertTrue(state.startswith('t|') or state in ('f|f|f', ''), state)
                self.assertFalse(self.cluster.exists(self.copy))
                again = self.script(tenant_restore.drop_template_script(self.copy, DB_SERVICE))
                self.assertEqual(again.returncode, 0, again.stderr)

    def test_the_drop_finishes_from_every_statement_it_was_killed_after_and_the_copy_is_never_listed(self):
        self.check_drop_from_every_statement(ai=False)

    def test_the_same_on_a_server_that_has_the_ai_role(self):
        self.cluster.sql('postgres', 'CREATE ROLE liwan_ai LOGIN')
        self.addCleanup(self.cluster.sql, 'postgres', 'DROP ROLE liwan_ai')
        self.check_drop_from_every_statement(ai=True)

    def test_a_copy_whose_drop_itself_was_interrupted_is_dropped(self):
        self.make_copy()
        self.cluster.sql('postgres', f'ALTER DATABASE {self.copy} ALLOW_CONNECTIONS false; ALTER DATABASE {self.copy} IS_TEMPLATE false')
        # What PostgreSQL leaves behind when DROP DATABASE is killed half way: an invalid database, which no ALTER accepts.
        self.cluster.sql('postgres', f"UPDATE pg_database SET datconnlimit = -2 WHERE datname = '{self.copy}'")
        with self.assertRaises(subprocess.CalledProcessError):
            self.cluster.sql('postgres', f'ALTER DATABASE {self.copy} IS_TEMPLATE false')
        done = self.script(tenant_restore.drop_template_script(self.copy, DB_SERVICE))
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertFalse(self.cluster.exists(self.copy))

    def test_a_session_a_killed_run_left_open_does_not_stop_the_drop(self):
        self.make_copy()
        argv = [*self.cluster.argv[:-1], ODOO_RUNTIME_ROLE, '-X', '-d', self.copy, '-c', 'SELECT pg_sleep(60)']
        with subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as session:
            try:
                deadline = time.monotonic() + 30
                while self.cluster.sql('postgres', f"SELECT count(*) FROM pg_stat_activity WHERE datname = '{self.copy}'") == '0':
                    self.assertLess(time.monotonic(), deadline, 'the session did not open')
                    time.sleep(0.05)
                done = self.script(tenant_restore.drop_template_script(self.copy, DB_SERVICE))
                self.assertEqual((done.returncode, done.stderr), (0, ''))
            finally:
                session.kill()
        self.assertFalse(self.cluster.exists(self.copy))

    def test_a_live_tenant_database_is_refused_and_left_as_it_was(self):
        acl = f"SELECT datacl, datallowconn, datistemplate FROM pg_database WHERE datname = '{self.LIVE}'"
        before = self.cluster.sql('postgres', acl)
        done = self.script(tenant_restore.drop_template_script(self.LIVE, DB_SERVICE))
        self.assertNotEqual(done.returncode, 0)
        self.assertIn('database_not_a_copy', done.stderr)
        self.assertEqual(self.cluster.sql('postgres', acl), before)
        self.assertEqual(self.listed(), [self.LIVE])


# ---------------------------------------------------------------------------------------------------------------------
# The whole `prepare` run: a real capture of a real database, restored beside it through the real scripts.
# ---------------------------------------------------------------------------------------------------------------------

LIVE = 'liwan_acme'
OTHER = 'liwan_other'
OTHER_TENANT = 'other'
TENANT = test_backup.TENANT
CAPTURED_AT = datetime(2026, 12, 20, tzinfo=timezone.utc)
STAMP = '2026-12-20T000000Z'
NOW = datetime(2026, 12, 20, 6, tzinfo=timezone.utc)
COMMIT, ODOO_COMMIT = 'c' * 40, 'd' * 40
RELEASE_MODULES = ['liwan_api', 'liwan_core', 'liwan_platform']
RUNNING = {'base': '19.0.1.3', 'liwan_api': '19.0.1.5.0', 'liwan_core': '19.0.1.24.0', 'liwan_platform': '19.0.1.46.0'}
# What `prepare` leaves in the state of a copy whose modules are all at the running versions: this release has not loaded it yet.
RELOAD = {'action': 'upgrade', 'older': [], 'missing': [], 'forgotten': [], 'reload': True, 'ai': 'not_served'}
LOCAL_FILES = (b'a contract', b'an invoice')
EXTERNAL_KEYS = {'77/invoice-47.pdf': b'an invoice kept in the bucket', '78/empty.txt': b''}
BUCKET_NAME = 'liwan-tenant-acme'
LIVE_BUCKET_FILE = {'90/written-after-the-capture': b'an object the artifact does not name'}
# Every stage that changes something, in order.
BUILD_STAGES = ('create', 'stamp', 'restore-db', 'restore-ai', 'unpack', 'verify-query', 'check-files')
REMOVAL_STAGES = ('drop', 'remove-files')
ODOO_STUB = """
import json,pathlib
def adapt_version(version):
    parts = version.split('.')
    [int(part) for part in parts]
    return version if version.startswith('19.0') else '19.0.' + version
class Manifest:
    @staticmethod
    def for_addon(name, *, display_warning=True):
        from odoo.tools import config
        assert config.arguments, 'the addons path is not set'
        code = json.loads(pathlib.Path(__file__).with_name('running.json').read_text()).get(name)
        version, installable = code if isinstance(code, list) else (code, True)
        return version and {'version': adapt_version(version), 'installable': installable}
"""
CONFIG_STUB = """
class config:
    arguments = None
    @classmethod
    def parse_config(cls, arguments, *, setup_logging):
        cls.arguments = arguments
"""


STACK_ENVIRONMENT = {
    'odoo': {'HTTP_PROXY': 'http://odoo-egress:3128', 'HTTPS_PROXY': 'http://odoo-egress:3128', 'NO_PROXY': 'db', 'ODOO_SMTP_SERVER': 'odoo-mail',
             'LIWAN_SECRET_KEYS': 'k2:hunter2,k1:hunter1',
             'LIWAN_SENTRY_DSN': 'https://sentry', 'LIWAN_TIKTOK_RELAY_URL': 'http://tiktok-relay:8090', 'LIWAN_AUTHENTICA_API_KEY': 'a-key', 'PASSWORD': 'hunter2'},
    'ai': {'HTTP_PROXY': 'http://ai-egress:3128', 'HTTPS_PROXY': 'http://ai-egress:3128', 'AI_DATABASE_URL': 'postgresql://liwan_ai:hunter2@db/liwan_ai',
           'AI_PLATFORM_PROVIDER_FILE': '/etc/liwan-ai/platform-provider.json'},
}
STACK_NETWORKS = {'odoo': ('guard_odoo', 'database', 'relay_odoo', 'odoo_egress', 'odoo_mail'), 'ai': ('guard_web', 'database', 'ai_internal')}
IMAGES = {'odoo': f'liwan-odoo:{COMMIT}', 'ai': f'liwan-ai-service:{COMMIT}'}


def sealed(key_id: str | None, length: int = 100) -> str:
    """A stored secret as Odoo seals it; without a key id, as it did before the tokens named theirs."""
    return f'{key_id}.'.removeprefix('None.') + 'gAAAAABn' + 'x' * length + '=='


def with_ring(*key_ids: str):
    """What makes the answer of ``compose config`` one of a stack whose Odoo has these keys."""
    def render(document):
        document['services']['odoo']['environment']['LIWAN_SECRET_KEYS'] = ','.join(f'{key_id}:hunter2' for key_id in key_ids)
        return document
    return render


def store_name(payload: bytes) -> str:
    """Where Odoo's filestore keeps ``payload``."""
    digest = hashlib.sha1(payload).hexdigest()
    return f'{digest[:2]}/{digest}'


def storage_credentials(**changes) -> s3_client.Credentials:
    return s3_client.Credentials(**{**location(BUCKET_NAME), **changes}, region=tenant_storage.SIGNING_REGION)


class Host:
    """The shared host behind the process seam: a real server, a real filestore, and containers that outlive a killed run.

    Everything it knows lies on the disk, so a run in a process of its own that is killed leaves it as a real one would.
    """

    SERVICES = (('odoo', 'running'), ('proxy', 'running'), ('web', 'running'), ('db', 'running'))

    def __init__(self, root: Path, cluster: PostgresCluster, listing: str) -> None:
        self.root, self.cluster, self.listing = root, cluster, listing
        self.filestore = root / 'data' / 'filestore'
        self.filestore.mkdir(parents=True)
        self.log = root / 'commands.log'
        self.log.touch()
        self.containers_path = root / 'containers.json'
        self.save_containers([[f'{PROJECT}-{service}-1', service, state] for service, state in self.SERVICES])
        self.docker_total = 1 << 50
        self.docker_free = [1 << 50]  # the free space of the Docker disk; the last answer repeats
        self.before: dict[str, object] = {}
        self.after: dict[str, object] = {}
        self.fail: dict[str, tuple[str, int, str]] = {}  # stage -> (when, exit code, stderr)
        self.stuck: set[str] = set()  # containers `docker rm` does not remove
        self.ai: tuple[str, int, int] | None = None  # the versions of the AI service of the stack, None without that service
        self.rendered: dict[str, object] = {}  # stage -> what a test makes of the answer of `compose config`
        self.plant_code()

    def plant_code(self) -> None:
        modules = self.root / 'code' / 'odoo' / 'odoo' / 'modules'
        for package in (modules.parent, modules, modules.parent / 'tools', self.root / 'code' / 'liwan' / 'tools'):
            package.mkdir(parents=True, exist_ok=True)
        for package in (modules.parent, modules):
            (package / '__init__.py').touch()
        (modules / 'module.py').write_text(ODOO_STUB, encoding='utf-8')
        (modules.parent / 'tools' / '__init__.py').write_text(CONFIG_STUB, encoding='utf-8')
        (self.root / 'code' / 'liwan' / 'tools' / 'oca_addons.py').write_text('print("/oca/one,/oca/two")\n', encoding='utf-8')
        self.running_versions(RUNNING)

    def serve_ai(self, state: str, checkpoint: int, schema: int) -> None:
        """An ``ai`` service whose image holds these versions, as the packages the real one imports say them."""
        self.ai = (state, checkpoint, schema)
        for name, text in {
            'langgraph/checkpoint/postgres/aio.py': f'class AsyncPostgresSaver:\n    MIGRATIONS = list(range({checkpoint + 1}))\n',
            'liwan_ai_service/contracts.py': f'AI_STATE_VERSION = {state!r}\n', 'liwan_ai_service/store.py': f'def schema_version():\n    return {schema}\n',
        }.items():
            path = self.root / 'code' / 'ai' / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding='utf-8')

    def running_versions(self, versions: dict[str, str | list]) -> None:
        (self.root / 'code' / 'odoo' / 'odoo' / 'modules' / 'running.json').write_text(json.dumps(versions), encoding='utf-8')

    def containers(self) -> list[list[str]]:
        return json.loads(self.containers_path.read_text(encoding='utf-8'))

    def save_containers(self, rows) -> None:
        self.containers_path.write_text(json.dumps(rows), encoding='utf-8')

    def commands(self) -> list[dict]:
        return [json.loads(line) for line in self.log.read_text(encoding='utf-8').splitlines()]

    def stages(self) -> list[str]:
        return [entry['stage'] for entry in self.commands() if entry['stage']]

    def write_log(self, argv: list[str], stage: str | None) -> None:
        listed = self.cluster.sql('postgres', self.listing, role=ODOO_RUNTIME_ROLE).splitlines()
        with self.log.open('a', encoding='utf-8') as log:
            log.write(json.dumps({'argv': argv, 'stage': stage, 'listed': listed}) + '\n')

    def __call__(self, argv, **kwargs):
        argv = [str(argument) for argument in argv]
        if Path(argv[0]).name == artifact.OPENSSL_BINARY:
            kwargs.pop('check', None)
            return subprocess.run(argv, check=False, **kwargs)
        if argv[:2] == ['docker', 'ps']:
            answer = '\n'.join('|'.join(row) for row in self.containers())
            self.write_log(argv, None)
            return subprocess.CompletedProcess(argv, 0, answer, '')
        if argv[:3] == ['docker', 'rm', '--force']:
            self.save_containers([row for row in self.containers() if row[0] != argv[3] or row[0] in self.stuck])
            self.write_log(argv, None)
            return subprocess.CompletedProcess(argv, 0, '', '')
        if 'config' in argv:
            stage = 'isolation' if kwargs.get('input') else 'stack-services'
            return self.on_the_host(argv, stage, lambda: self.render(argv, stage, kwargs.get('input') or ''))
        return self.compose_run(argv, kwargs)

    def on_the_host(self, argv: list[str], stage: str, action) -> subprocess.CompletedProcess:
        """A command that starts no container."""
        when, code, stderr = self.fail.get(stage, (None, 0, ''))
        self.hook(self.before, stage)
        done = subprocess.CompletedProcess(argv, code, '', stderr) if when else action()
        self.hook(self.after, stage)
        self.write_log(argv, stage)
        return done

    def render(self, argv: list[str], stage: str, override: str) -> subprocess.CompletedProcess:
        """The stack as `compose config` shows it, under the override that isolates the services it names."""
        services = {}
        for name in ('odoo', *(('ai',) if self.ai else ())):
            part = re.search(rf'^  {name}:\n((?:    .*\n)*)', override, re.MULTILINE)
            changes = part[1] if part else ''
            environment = {key: json.loads(value) for key, value in re.findall(r'^      (\w+): (".*")$', changes, re.MULTILINE)}
            networks = ('database',) if 'networks: !override [database]' in changes else STACK_NETWORKS[name]
            services[name] = {'image': IMAGES[name], 'networks': dict.fromkeys(networks), 'environment': {**STACK_ENVIRONMENT[name], **environment}}
        networks = {name: {'name': f'{PROJECT}_{name}', 'internal': True} for service in services.values() for name in service['networks']}
        document = {'services': services, 'networks': networks}
        return subprocess.CompletedProcess(argv, 0, json.dumps(self.rendered[stage](document) if stage in self.rendered else document), '')

    def compose_run(self, argv: list[str], kwargs) -> subprocess.CompletedProcess:
        name = argv[argv.index('--name') + 1]
        stage = re.fullmatch(rf'{PROJECT}-restore-(?:[0-9a-f]{{16}}|status)-[0-9a-f]{{8}}-(.+)', name).group(1)
        self.save_containers([*self.containers(), [name, '', 'running']])
        when, code, stderr = self.fail.get(stage, (None, 0, ''))
        self.hook(self.before, stage)
        done = subprocess.CompletedProcess(argv, code, '', stderr)
        if when != 'before':
            done = self.execute(argv, stage, kwargs)
            if when == 'after':
                done = subprocess.CompletedProcess(argv, code, '', stderr)
        self.hook(self.after, stage)
        self.save_containers([row for row in self.containers() if row[0] != name])
        self.write_log(argv, stage)
        return done

    @staticmethod
    def hook(hooks, stage: str) -> None:
        if stage in hooks:
            hooks[stage]()

    def execute(self, argv: list[str], stage: str, kwargs) -> subprocess.CompletedProcess:
        if stage == 'storage':
            free = self.docker_free.pop(0) if len(self.docker_free) > 1 else self.docker_free[0]
            return subprocess.CompletedProcess(argv, 0, json.dumps([0, self.docker_total, free]), '')
        entrypoint = argv.index('--entrypoint')
        program, service, arguments = argv[entrypoint + 1], argv[entrypoint + 2], argv[entrypoint + 3:]
        if service == 'db':
            socket = str(self.cluster.socket)
            arguments = [socket if value == 'db' and arguments[index - 1] == '-h' else value.replace('-h db ', f'-h {socket} ')
                         for index, value in enumerate(arguments)]
            environment = {**cluster_environment(self.cluster), 'PATH': f'{CLIENTS}{os.pathsep}{os.environ["PATH"]}',
                           'AI_DB_PASSWORD': 'unused-under-trust-auth' if self.ai else ''}
        elif service == 'ai':
            assert (argv[entrypoint - 10:entrypoint - 8], program) == (['--file', '-'], 'python'), argv
            assert kwargs.pop('input') == release_state.NO_NETWORK_OVERRIDE, 'the versions are read without a network'
            program = sys.executable
            environment = {**os.environ, 'PYTHONPATH': str(self.root / 'code' / 'ai'), 'PYTHONDONTWRITEBYTECODE': '1'}  # as apps/ai-service/Dockerfile sets it
        else:
            assert (service, program) == ('odoo', '/opt/venv/bin/python'), argv
            program = sys.executable
            for container, here in (('/var/lib/odoo', self.root / 'data'), ('/opt/odoo', self.root / 'code' / 'odoo'),
                                    ('/opt/liwan', self.root / 'code' / 'liwan')):
                arguments = [value.replace(container, str(here)) for value in arguments]
            environment = {**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'}  # as deploy/odoo/Dockerfile sets it
        given = {key: kwargs[key] for key in ('input', 'stdin') if kwargs.get(key) is not None} or {'stdin': subprocess.DEVNULL}
        return subprocess.run([program, *arguments], **given, capture_output=True, text=True, check=False, env=environment)


@unittest.skipUnless(POSTGRES_AVAILABLE and PG_DUMP and PG_RESTORE, 'the PostgreSQL server and client programs are required')
class PrepareCase(unittest.TestCase):
    """One server with a live tenant that was captured for real; every test has a host of its own on it."""

    external: dict[str, bytes] = {}
    host_class = Host

    @classmethod
    def setUpClass(cls):
        cls.cluster = SessionCluster()
        cls.addClassCleanup(cls.cluster.stop)
        cls.listing = shared_dbselect().CONNECTABLE_DATABASES_SQL.replace('%s', "('postgres', 'template0')")
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        cls.fixture = Path(directory.name).resolve()
        ring = cls.fixture / 'keyring'
        ring.mkdir(mode=0o700)
        (ring / 'k1').write_text(test_backup.PASSPHRASE + '\n', encoding='utf-8')
        (ring / 'k1').chmod(0o600)
        cls.keyring = Keyring(ring, 'k1')
        cls.live_files = cls.fixture / 'filestore' / LIVE
        for payload in LOCAL_FILES:
            target = cls.live_files / store_name(payload)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(payload)
        cls.make_live_database()
        (cls.fixture / 'locks').mkdir(mode=0o700)
        with mock.patch.dict(os.environ, {LOCK_DIR_ENV: str(cls.fixture / 'locks')}), cls.patched_transport(FakeS3Transport(BUCKET_NAME, cls.external)):
            cls.capture(FilesystemStore(cls.fixture / 'store'), CAPTURED_AT)

    @classmethod
    def make_live_database(cls) -> None:
        cls.cluster.sql('postgres', tenant_create_database_sql(LIVE))
        for statement in tenant_isolation_statements(LIVE, ODOO_RUNTIME_ROLE):
            cls.cluster.sql('postgres', statement)
        cls.cluster.sql(LIVE, tenant_bootstrap_sql(ODOO_RUNTIME_ROLE))
        rows = [f"('{store_name(payload)}', '{hashlib.sha1(payload).hexdigest()}', {len(payload)})" for payload in LOCAL_FILES]
        rows += [f"('tenant_files://{key}', '{hashlib.sha1(payload).hexdigest()}', {len(payload)})" for key, payload in cls.external.items()]
        modules = ', '.join(f"('{name}', 'installed', '{version}')" for name, version in RUNNING.items())
        cls.cluster.sql(LIVE, (
            'CREATE TABLE ir_module_module (id serial PRIMARY KEY, name varchar, state varchar, latest_version varchar);'
            f"INSERT INTO ir_module_module (name, state, latest_version) VALUES {modules}, ('website', 'uninstalled', NULL);"
            'CREATE TABLE liwan_tenant_profile (id serial PRIMARY KEY); INSERT INTO liwan_tenant_profile DEFAULT VALUES;'
            'CREATE TABLE ir_attachment (id serial PRIMARY KEY, store_fname varchar, checksum varchar, file_size integer);'
            f"INSERT INTO ir_attachment (store_fname, checksum, file_size) VALUES (NULL, NULL, 0), {', '.join(rows)};"
            'CREATE TABLE sale_order (id serial PRIMARY KEY, name varchar, create_date timestamp);'
            f"INSERT INTO sale_order (name, create_date) VALUES ('S0001', '{CAPTURED_AT:%Y-%m-%d}');"
            'CREATE TABLE sale_order_tag_rel (order_id integer, tag_id integer); INSERT INTO sale_order_tag_rel VALUES (1, 1), (1, 2);'
            'CREATE TABLE nobody_used_this (id serial PRIMARY KEY, create_date timestamp);'
        ), role=ODOO_RUNTIME_ROLE)
        if cls.external:
            options = json.dumps({**tenant_storage.PROVISIONED_OPTIONS, 'endpoint_url': ENDPOINT, 'key': 'a-key-rotated-since', 'secret': 's'})
            cls.cluster.sql(LIVE, (
                'CREATE TABLE fs_storage (id serial PRIMARY KEY, code varchar, protocol varchar, directory_path varchar, options text, '
                'eval_options_from_env boolean);'
                "INSERT INTO fs_storage (code, protocol, directory_path, options, eval_options_from_env) "
                f"VALUES ('tenant_files', 's3', '{BUCKET_NAME}', '{options}', false);"), role=ODOO_RUNTIME_ROLE)

    @staticmethod
    def patched_transport(transport):
        return mock.patch.object(s3_client, 'urlopen_transport', transport)

    @classmethod
    def storage(cls, **changes) -> tenant_storage.TenantStorage | None:
        if not cls.external:
            return None
        return tenant_storage.TenantStorage(LIVE, storage_credentials(), storage_credentials(**changes), {})

    @classmethod
    def capture(cls, store, captured_at: datetime, kind: str = 'hourly', *, tenant: str = TENANT, database: str = LIVE):
        storage = cls.storage()
        source = CaptureSource(
            db_name=database, bucket=storage.capture_bucket(cls.live_files) if storage else DirectoryBucket(cls.live_files),
            pg_dump=CLIENTS / 'pg_dump', pg_host=str(cls.cluster.socket), pg_port=cls.cluster.port, pg_user='postgres',
            attachment_storage=storage and storage.source)
        return capture(store=store, tenant=tenant, source=source, kind=kind, work_root=cls.fixture / 'work', keyring=cls.keyring,
                       now=captured_at, runner=subprocess.run)

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        for name in ('state', 'records'):
            (self.root / name).mkdir()
        for name in ('compose.yml', 'env'):
            (self.root / name).touch()
        self.state = self.root / 'state'
        self.runtime = RuntimeConfig(PROJECT, self.root / 'compose.yml', self.root / 'env', self.state)
        self.record_path = self.root / 'records' / 'prepare.json'
        shutil.copytree(self.fixture / 'store', self.root / 'store')
        self.store = FilesystemStore(self.root / 'store')
        self.names = CopyNames(LIVE)
        self.host = self.host_class(self.root, self.cluster, self.listing)
        self.binding = {'database': LIVE, 'filestore': LIVE, 'retired': False}
        self.registry = lambda: self.binding  # what the published registry answers at that moment
        self.bound = [LIVE, OTHER]
        self.bucket = FakeS3Transport(BUCKET_NAME, {**self.external, **LIVE_BUCKET_FILE})
        self.requests = []
        self.release_paths = release.Paths(config_root=self.root / 'liwan-release', state_root=self.root / 'release-state', releases=self.root / 'releases')
        self.checkout = self.release_paths.releases / COMMIT
        self.removed_addons({'liwan_gone': '19.0.1.5.0', 'liwan_gone_too': '19.0.1.4.0'})
        self.required = list(RELEASE_MODULES)  # what the catalog of the release installs in every workspace
        self.serve()
        self.worked_on = [LIVE]  # the live databases whose copies the test runs a command for
        lifecycle_path = CopyNames.lifecycle_path
        self.production_lifecycle_path = lifecycle_path
        # Keep real persistent flock bookkeeping with the existing lock infrastructure, outside customer-state snapshots.
        # The production reservations location and account/path protection have separate real-process coverage.
        for patcher in (mock.patch.dict(os.environ, {LOCK_DIR_ENV: str(self.root / 'locks')}),
                        mock.patch.object(CopyNames, 'lifecycle_path', lambda names, state_dir: lock_directory() / lifecycle_path(names, state_dir).name),
                        self.patched_transport(self.transport),
                        mock.patch.object(release_state, 'expected_modules', lambda: sorted(self.required)),
                        mock.patch.object(release_state, 'ROOT', self.checkout),
                        mock.patch.object(release_state, 'Paths', lambda: self.release_paths)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(self.drop_copy, self.names.database)
        self.addCleanup(self.assert_the_host_was_left_alone)

    def removed_addons(self, removed: object) -> None:
        """The list of removed addons in the checkout of the release."""
        path = self.checkout / release_state.REMOVED_ADDONS_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f'REMOVED_ADDONS = {removed!r}\n', encoding='utf-8')

    def serve(self) -> None:
        """The records a finished release leaves."""
        config = self.release_paths.config_root / 'staging.env'
        config.parent.mkdir(exist_ok=True)
        config.write_text(''.join(f'{key}=x\n' for key in release.CONFIG_KEYS) + f'LIWAN_RELEASE_PROJECT={PROJECT}\n', encoding='utf-8')
        config.chmod(0o600)
        self.pool = self.release_paths.state_root / 'staging' / 'pools' / 'default'
        shutil.rmtree(self.pool, ignore_errors=True)
        (self.pool / 'state').mkdir(parents=True)
        (self.pool / 'state' / 'served.json').write_text(json.dumps(
            {'commit': COMMIT, 'ref': 'main', 'version': None, 'odooCommit': ODOO_COMMIT, 'at': NOW.isoformat()}), encoding='utf-8')
        (self.pool / 'state' / 'release.env').write_text(f'LIWAN_IMAGE_TAG={COMMIT}\nODOO_COMMIT={ODOO_COMMIT}\n', encoding='utf-8')
        (self.pool / 'current').symlink_to(self.checkout)

    def transport(self, request):
        self.requests.append((request.method, urlsplit(request.url).path))
        return self.bucket(request)

    def drop_copy(self, database: str) -> None:
        if self.cluster.exists(database):
            self.cluster.sql('postgres', f'ALTER DATABASE {database} IS_TEMPLATE false')
            self.cluster.sql('postgres', f'DROP DATABASE {database} WITH (FORCE)')

    def assert_the_host_was_left_alone(self) -> None:
        """What holds for every run of every test: no service was touched, and Odoo saw the live database and nothing else."""
        own = (f'{PROJECT}-restore-status-', *(f'{PROJECT}{CopyNames(live).container_mark}' for live in self.worked_on))
        compose = ['docker', 'compose', '--project-name', PROJECT, '--env-file', str(self.root / 'env'), '--file', str(self.root / 'compose.yml')]
        for entry in self.host.commands():
            argv = entry['argv']
            if argv[:2] == ['docker', 'rm']:
                self.assertEqual(argv[:3], ['docker', 'rm', '--force'])
                self.assertTrue(argv[3].startswith(own) and len(argv) == 4, argv)
            elif 'config' in argv:
                self.assertEqual(argv, [*compose, '--profile', '*', 'config', '--format', 'json'])
            elif argv[len(compose):len(compose) + 2] == ['--file', '-']:
                self.assertEqual(argv[len(compose) + 2:len(compose) + 9], ['run', '--rm', '--no-deps', '--pull', 'never', '-T', '--name'])
                self.assertTrue(argv[len(compose) + 9].startswith(own), argv)
            elif argv[:2] != ['docker', 'ps']:
                self.assertEqual(argv[:len(compose) + 5], [*compose, 'run', '--rm', '--no-deps', '-T', '--name'])
                self.assertTrue(argv[len(compose) + 5].startswith(own), argv)
            self.assertNotIn('-effect-', ' '.join(argv))
            self.assertEqual([name for name in entry['listed'] if name != OTHER], [LIVE], entry['stage'])
        services = [row for row in self.host.containers() if row[1]]
        self.assertEqual(services, [[f'{PROJECT}-{service}-1', service, state] for service, state in Host.SERVICES])

    def request(self, **changes) -> prepare.PrepareRequest:
        values = {'tenant': TENANT, 'binding': self.binding, 'runtime': self.runtime, 'record_path': self.record_path,
                  'operator': 'operator-one', 'reason': 'the customer lost records', 'captured_at': STAMP,
                  'attachment_storage': self.storage()}
        return prepare.PrepareRequest(**{**values, **changes})

    def read_binding(self) -> dict[str, object]:
        return self.registry()

    def prepare(self, **changes) -> dict[str, object]:
        return prepare.prepare_copy(self.request(**changes), store=self.store, keyring=self.keyring, read_binding=self.read_binding,
                                    bound_databases=lambda: self.bound, runner=self.host, now=NOW, clock=lambda: 0.0, hostname='host-one')

    def copy(self) -> WorkspaceCopy:
        return WorkspaceCopy(self.names, Stack(self.runtime, self.host, container_mark=self.names.container_mark), tenant=TENANT)

    def discard(self) -> None:
        """What ``discard --copy`` does."""
        copy = self.copy()
        self.assertEqual(copy.remove(copy.read_state()), [])
        self.record_path.unlink(missing_ok=True)

    def assert_no_copy(self) -> None:
        self.assertFalse(self.cluster.exists(self.names.database))
        self.assertFalse((self.host.filestore / self.names.database).exists())
        self.assertEqual([path.name for path in self.state.iterdir() if self.names.digest in path.name], [])
        self.assertEqual([row[0] for row in self.host.containers() if self.names.digest in row[0]], [])

    def assert_refused(self, message: str | type[Exception], **changes) -> Exception:
        """The run is refused, and nothing says it ever ran: no copy, no file of its own, no record, no write to the bucket."""
        before, objects = sorted(self.state.iterdir()), dict(self.bucket.objects)
        kind, pattern = (BackupError, message) if isinstance(message, str) else (message, '')
        with self.assertRaisesRegex(kind, pattern) as raised:
            self.prepare(**changes)
        self.assertFalse(set(BUILD_STAGES) & set(self.host.stages()))
        self.assertEqual(sorted(self.state.iterdir()), before)
        self.assertFalse(self.record_path.exists())
        self.assertEqual(self.bucket.objects, objects)
        self.assertFalse([method for method, _path in self.requests if method not in ('GET', 'HEAD')])
        return raised.exception

    def assert_ready(self, record: dict[str, object]) -> None:
        self.assertEqual((record['status'], record['failure'], record['rollback_incomplete']), ('prepared', None, []))
        self.assertEqual(self.cluster.sql(self.names.database, 'SELECT name FROM sale_order', role=ODOO_RUNTIME_ROLE), 'S0001')
        self.assertEqual(self.cluster.sql('postgres', f"SELECT datistemplate FROM pg_database WHERE datname = '{self.names.database}'"), 't')
        for payload in LOCAL_FILES:
            self.assertEqual((self.host.filestore / self.names.database / store_name(payload)).read_bytes(), payload)
        state = self.copy().read_state()
        self.assertEqual((state.status, state.restore_id), ('ready', record['restore_id']))
        self.assertEqual([path.name for path in self.state.iterdir() if self.names.digest in path.name], [self.names.state_path(self.state).name])

    def assert_failed(self, record: dict[str, object], stage: str) -> None:
        self.assertEqual((record['status'], record['failure']['stage']), ('failed', stage), record['failure'])
        self.assertEqual(json.loads(self.record_path.read_text(encoding='utf-8')), record)
        self.assert_no_copy()

    def run_killed(self, stage: str, when: str, run=None) -> int:
        """Run in a process of its own that is killed at ``stage``, its container still running: no clean-up code runs."""
        child = os.fork()
        if child == 0:
            try:
                hooks = self.host.before if when == 'before' else self.host.after
                hooks[stage] = lambda: os.kill(os.getpid(), signal.SIGKILL)
                (run or self.prepare)()
            finally:
                os._exit(1)
        return os.waitstatus_to_exitcode(os.waitpid(child, 0)[1])

    def run_orphaned(self, stage: str, run=None) -> subprocess.Popen:
        """Run as :meth:`run_killed` does, but the client that was to create the container of ``stage`` outlives the run."""
        left_behind = self.root / 'left-behind.pid'
        compose_run = self.host.compose_run

        def client(argv, kwargs):
            if argv[argv.index('--name') + 1].endswith(f'-{stage}'):
                left_behind.write_text(str(subprocess.Popen(['sleep', '60'], pass_fds=kwargs['pass_fds']).pid), encoding='utf-8')
                os.kill(os.getpid(), signal.SIGKILL)
            return compose_run(argv, kwargs)

        child = os.fork()
        if child == 0:
            try:
                self.host.compose_run = client
                (run or self.prepare)()
            finally:
                os._exit(1)
        self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(child, 0)[1]), -signal.SIGKILL)
        orphan = int(left_behind.read_text(encoding='utf-8'))
        self.addCleanup(self.end, orphan)
        self.assertEqual([row for row in self.host.containers() if not row[1]], [])
        return orphan

    def wait_for(self, question: str, answer: str) -> None:
        deadline = time.monotonic() + 30
        while self.cluster.sql('postgres', question) != answer:
            self.assertLess(time.monotonic(), deadline, question)
            time.sleep(0.05)

    def wait_until_ended(self, pid: int) -> None:
        deadline = time.monotonic() + 30
        while databases_with_helpers(besides=OTHER):
            self.assertLess(time.monotonic(), deadline, pid)
            time.sleep(0.05)

    @staticmethod
    def end(pid: int) -> None:
        with suppress(ProcessLookupError):
            os.kill(pid, signal.SIGKILL)

    def another_tenants_copy(self, state: str = 'exited') -> None:
        """A second tenant with everything a run can leave: its database, files, state, work directory, and a container in ``state``."""
        names = CopyNames(OTHER)
        copy_state = CopyState('0a' * 16, 'ready', PinnedArtifact(OTHER_TENANT, OTHER, 'hourly', STAMP, 'cd' * 32), NOW.isoformat(), NOW.isoformat())
        self.cluster.sql('postgres', f"CREATE DATABASE {names.database} IS_TEMPLATE true")
        self.cluster.sql('postgres', f"COMMENT ON DATABASE {names.database} IS '{copy_state.comment}'")
        self.addCleanup(self.drop_copy, names.database)
        (self.host.filestore / names.database).mkdir()
        (self.state / f'{names.work_prefix}abc').mkdir(mode=0o700)
        names.state_path(self.state).write_text(json.dumps(copy_state.payload()), encoding='utf-8')
        self.host.save_containers([*self.host.containers(), [f'{PROJECT}{names.container_mark}0a1b2c3d-unpack', '', state]])

    def assert_the_other_tenant_was_left_alone(self) -> None:
        names = CopyNames(OTHER)
        self.assertTrue(self.cluster.exists(names.database))
        self.assertTrue((self.host.filestore / names.database).is_dir())
        self.assertEqual(sorted(path.name for path in self.state.iterdir() if names.digest in path.name),
                         [f'{names.work_prefix}abc', names.state_path(self.state).name])
        self.assertEqual(len([row for row in self.host.containers() if names.digest in row[0]]), 1)


class TestPrepare(PrepareCase):
    def test_first_dry_run_at_production_lock_location_creates_only_documented_bookkeeping(self):
        (self.state / 'reservations').mkdir(mode=0o700)

        def snapshot():
            return {str(path): path.read_bytes() if path.is_file() else None for path in self.root.rglob('*')
                    if path != self.host.log and self.root / 'locks' not in (path, *path.parents)}

        before = snapshot()
        with mock.patch.object(CopyNames, 'lifecycle_path', self.production_lifecycle_path):
            record = self.prepare(dry_run=True)
        lock = self.state / 'reservations' / f'.workspace-lifecycle-{self.names.digest}.lock'
        self.assertEqual(record['status'], 'dry_run')
        self.assertEqual(snapshot(), {**before, str(lock): b''})
        self.assertEqual(lock.stat().st_mode & 0o777, 0o644)

    def test_the_copy_is_built_beside_the_live_database_and_proves_itself(self):
        started = []
        self.host.before['create'] = lambda: started.append((json.loads(self.record_path.read_text(encoding='utf-8'))['status'], self.copy().read_state().status))
        live = self.cluster.sql('postgres', f"SELECT datacl, datistemplate FROM pg_database WHERE datname = '{LIVE}'")
        record = self.prepare()
        self.assert_ready(record)
        self.assertEqual(started, [('started', 'preparing')])
        self.assertEqual(json.loads(self.record_path.read_text(encoding='utf-8')), record)
        state = self.copy().read_state()
        comment = self.cluster.sql('postgres', f"SELECT shobj_description(oid, 'pg_database') FROM pg_database WHERE datname = '{self.names.database}'")
        self.assertEqual(comment, state.comment)
        self.assertEqual(json.loads(comment), {'liwan_restore': record['restore_id'], 'manifest_sha256': record['source_manifest_sha256']})
        self.assertEqual({key: record[key] for key in ('tenant', 'database', 'copy', 'operator', 'reason', 'hostname', 'data_loss_window_seconds',
                                                       'artifact_captured_at', 'upgrade_required', 'accepted_codes', 'record_written')}, {
            'tenant': TENANT, 'database': LIVE, 'copy': f'liwan_copy_{hashlib.sha256(LIVE.encode()).hexdigest()[:16]}',
            'operator': 'operator-one', 'reason': 'the customer lost records', 'hostname': 'host-one', 'data_loss_window_seconds': 21600.0,
            'artifact_captured_at': CAPTURED_AT.isoformat(), 'upgrade_required': RELOAD, 'accepted_codes': [], 'record_written': True})
        self.assertEqual(record['counts'], {'attachment_objects': 2, 'external_objects': 0, 'external_objects_put_back': 0})
        self.assertEqual((record['checks']['missing_modules'], record['checks']['missing_attachment_files']), ([], 0))
        self.assertEqual(self.cluster.sql('postgres', f"SELECT datacl, datistemplate FROM pg_database WHERE datname = '{LIVE}'"), live)
        self.assertFalse((self.state / 'classifications').exists())
        self.assertNotIn(test_backup.PASSPHRASE, self.record_path.read_text(encoding='utf-8') + self.names.state_path(self.state).read_text(encoding='utf-8'))

    def test_the_decrypted_files_are_gone_before_the_copy_is_marked_ready(self):
        marks = []

        def replace_state(path, payload):
            marks.append((payload['status'], any(entry.name.startswith(self.names.work_prefix) for entry in self.state.iterdir())))
            record_files.replace_record(path, payload)

        with mock.patch.object(workspace_copy, 'replace_record', replace_state):
            self.assert_ready(self.prepare())
        self.assertEqual(marks, [('fetching', False), ('preparing', True), ('ready', False)])

    def test_a_finished_copy_is_refused_until_it_is_discarded(self):
        self.assert_ready(self.prepare())
        state = self.names.state_path(self.state).read_bytes()
        self.record_path.unlink()
        commands = len(self.host.commands())
        with self.assertRaises(CopyExistsError):
            self.prepare()
        self.assertEqual([entry['stage'] for entry in self.host.commands()[commands:]], [None, 'writer-check', 'exists-db', 'exists-copy'])
        self.assertEqual((self.names.state_path(self.state).read_bytes(), self.record_path.exists()), (state, False))
        self.discard()
        self.assert_no_copy()
        self.assert_ready(self.prepare())

    def test_a_discard_that_was_interrupted_is_finished_by_the_next_run(self):
        for stage in ('drop', 'remove-files'):
            with self.subTest(stage=stage):
                self.prepare()
                self.assertEqual(self.run_killed(stage, 'after', self.discard), -signal.SIGKILL)
                self.assertEqual(self.copy().read_state().status, 'removing')
                self.record_path.unlink()
                self.assert_ready(self.prepare())
                self.discard()

    def test_an_older_artifact_is_built_and_says_what_its_upgrade_must_do(self):
        self.host.running_versions({**RUNNING, 'liwan_core': '19.0.2.0.0', 'liwan_hr': '19.0.1.0.0'})
        self.required.append('liwan_hr')
        record = self.prepare()
        self.assert_ready(record)
        self.assertEqual(record['upgrade_required'], {**RELOAD, 'older': ['liwan_core'], 'missing': ['liwan_hr']})
        self.assertEqual(asdict(self.copy().read_state().upgrade_required), record['upgrade_required'])

    def test_a_copy_that_lost_a_module_of_its_artifact_is_not_verified(self):
        self.host.after['restore-db'] = lambda: self.cluster.sql(
            self.names.database, "UPDATE ir_module_module SET state = 'uninstalled' WHERE name = 'liwan_core'", role=ODOO_RUNTIME_ROLE)
        record = self.prepare()
        self.assert_failed(record, 'verify')
        self.assertEqual(record['checks']['missing_modules'], ['liwan_core'])

    def test_a_copy_that_lost_an_attachment_file_is_not_verified(self):
        self.host.after['unpack'] = (self.host.filestore / self.names.database / store_name(LOCAL_FILES[0])).unlink
        record = self.prepare()
        self.assert_failed(record, 'check-files')
        self.assertEqual(record['failure']['reason'], 'attachment_missing')

    def test_a_dry_run_reports_and_creates_and_removes_nothing(self):
        def snapshot():
            return sorted(str(path) for path in self.root.rglob('*') if path != self.host.log and self.root / 'locks' not in (path, *path.parents))

        before = snapshot()
        record = self.prepare(dry_run=True)
        self.assertEqual((record['status'], record['record_written']), ('dry_run', False))
        self.assertEqual(record['earlier_copy'], {'status': None, 'refusal': None, 'database': False, 'filestore': False, 'containers': 0, 'work_directory': 0})
        self.assertEqual(snapshot(), before)
        self.run_killed('unpack', 'after')
        left = snapshot()
        record = self.prepare(dry_run=True, record_path=self.root / 'records' / 'dry.json')
        self.assertEqual(record['earlier_copy'], {'status': 'preparing', 'refusal': None, 'database': True, 'filestore': True, 'containers': 1, 'work_directory': 1})
        self.assertEqual(snapshot(), left)
        self.assertTrue(self.cluster.exists(self.names.database))
        self.assertFalse({'drop', 'remove-files'} & set(self.host.stages()))
        self.record_path.unlink()
        self.prepare()
        self.assertEqual(self.prepare(dry_run=True, record_path=self.root / 'records' / 'dry.json')['earlier_copy']['refusal'], 'copy_exists')

    # -- who else works on the tenant ------------------------------------------------------------------------------------

    def test_a_second_run_is_refused_captures_go_on_and_a_release_waits(self):
        seen = {}

        def others():
            names = sorted(path.name for path in self.state.iterdir())
            commands = len(self.host.commands())
            with self.assertRaises(RestoreBusyError) as raised:
                self.prepare(record_path=self.root / 'records' / 'second.json')
            seen['second'] = (raised.exception.CODE, len(self.host.commands()) == commands, sorted(path.name for path in self.state.iterdir()) == names,
                              (self.root / 'records' / 'second.json').exists())
            seen['capture'] = self.capture(self.store, NOW).captured_at
            release = ReleaseHold(lock_directory())
            seen['release'] = release.acquire([LIVE], wait_seconds=0)

        self.host.after['restore-db'] = others
        self.assert_ready(self.prepare())
        self.assertEqual(seen, {'second': ('restore_in_progress', True, True, False), 'capture': NOW, 'release': [LIVE]})

    def test_a_release_that_holds_the_database_refuses_the_run(self):
        hold = ReleaseHold(lock_directory())
        self.assertEqual(hold.acquire([LIVE], wait_seconds=0), [])
        self.addCleanup(hold.release)
        self.assert_refused(BackupHeldError)
        self.assertEqual(self.host.commands(), [])

    def test_a_tenant_retired_unbound_or_rebound_during_the_run_leaves_no_copy(self):
        def unbound():
            message = 'could not read a valid tenant registry binding'
            raise BackupError(message)

        cases = (lambda: {**self.binding, 'retired': True}, unbound, lambda: {**self.binding, 'database': 'liwan_new', 'filestore': 'liwan_new'})
        for binding in cases:
            with self.subTest(binding=binding):
                self.registry = lambda: self.binding
                self.host.after['restore-db'] = lambda binding=binding: setattr(self, 'registry', binding)
                self.assert_failed(self.prepare(), 'binding-check')
                self.record_path.unlink()

    def test_a_binding_that_changed_during_the_fetch_is_a_refusal(self):
        self.host.after['module-versions'] = lambda: setattr(self, 'registry', lambda: {**self.binding, 'retired': True})
        self.assertEqual(self.assert_refused('is retired').CODE, 'tenant_retiring')
        self.registry = lambda: self.binding
        self.host.after['module-versions'] = lambda: self.bound.append(self.names.database)
        self.assert_refused('the name of this copy')

    # -- refusals ----------------------------------------------------------------------------------------------------------

    def test_a_tenant_or_binding_that_is_no_plain_name_is_refused_before_any_command(self):
        for tenant in ('acme; rm -rf /', '$(id)', 'acme*', "acme' OR '1'='1", '../acme', 'acme\n', '`id`', ''):
            with self.subTest(tenant=tenant):
                self.assert_refused('tenant must match', tenant=tenant)
        for database in ('liwan_a"; DROP DATABASE x', 'liwan-*', 'Liwan', 'liwan_a\n', '$(id)'):
            with self.subTest(database=database):
                self.assert_refused('not a name this restore can create', binding={'database': database, 'filestore': database, 'retired': False})
        self.assertEqual(self.host.commands(), [])

    def test_a_retired_or_malformed_binding_and_a_bound_copy_name_are_refused_before_any_command(self):
        self.assertEqual(self.assert_refused('is retired', binding={**self.binding, 'retired': True}).CODE, 'tenant_retiring')
        self.assert_refused('malformed', binding={**self.binding, 'filestore': OTHER})
        self.bound.append(self.names.database)
        self.assert_refused('the name of this copy')
        self.assertEqual(self.host.commands(), [])

    def test_a_tenant_without_its_live_database_is_refused(self):
        binding = {'database': 'liwan_gone', 'filestore': 'liwan_gone', 'retired': False}
        names = CopyNames('liwan_gone')
        with mock.patch.object(self, 'names', names):
            self.assert_refused('does not exist', binding=binding)
        self.host.log.write_text('')

    def test_an_artifact_that_is_not_this_tenants_retention_copy_is_refused_before_any_command(self):
        ref = PinnedArtifact(TENANT, LIVE, 'hourly', STAMP, self.manifest_digest())
        self.assert_refused('restore binding', captured_at=None, artifact_ref=replace(ref, source='other'))
        self.assert_refused('restore binding', captured_at=None, artifact_ref=replace(ref, scope=OTHER))
        self.assert_refused('digest differs', captured_at=None, artifact_ref=replace(ref, manifest_sha256='ab' * 32))
        self.assert_refused('no complete artifact', captured_at='2026-12-01T000000Z')
        self.assert_refused('exactly one', captured_at=None)
        self.assert_refused('exactly one', artifact_ref=ref)
        self.capture(self.store, NOW, kind='candidate')
        self.assert_refused('candidate', captured_at=NOW.strftime(STAMP_FORMAT))
        self.keyring_with_another_passphrase()
        self.assert_refused('authentication failed')
        self.assertEqual(self.host.commands(), [])

    def manifest_digest(self) -> str:
        prefix = artifact.artifact_prefix(TENANT, 'hourly', CAPTURED_AT)
        return artifact.sha256_bytes(self.store.get(prefix + artifact.MANIFEST_NAME))

    def keyring_with_another_passphrase(self) -> None:
        ring = self.root / 'ring'
        ring.mkdir(mode=0o700)
        (ring / 'k1').write_text('another passphrase of the same key id\n', encoding='utf-8')
        (ring / 'k1').chmod(0o600)
        self.keyring = Keyring(ring, 'k1')

    def test_a_pinned_artifact_is_restored(self):
        ref = PinnedArtifact(TENANT, LIVE, 'hourly', STAMP, self.manifest_digest())
        self.assert_ready(self.prepare(captured_at=None, artifact_ref=ref))

    def test_an_artifact_its_upgrade_would_refuse_is_refused_before_a_database_exists(self):
        without_api = {name: version for name, version in RUNNING.items() if name != 'liwan_api'}
        for versions, code, said in (
            ({**RUNNING, 'liwan_core': '19.0.1.9.0'}, 'artifact_newer', 'liwan_core 19.0.1.24.0 (running 19.0.1.9.0)'),
            ({**RUNNING, 'base': '19.0.1.2'}, 'artifact_newer', 'base 19.0.1.3 (running 19.0.1.2)'),
            ({**RUNNING, 'liwan_core': ['19.0.1.24.0', False]}, 'release_modules_inconsistent', 'liwan_core'), (without_api, 'release_modules_inconsistent', 'liwan_api'),
        ):
            with self.subTest(versions=versions):
                self.host.running_versions(versions)
                error = self.assert_refused(CodedRefusalError)
                self.assertEqual(error.CODE, code)
                self.assertIn(said, str(error))
        self.required.remove('liwan_api')
        self.removed_addons({})
        self.assertEqual(self.assert_refused(CodedRefusalError).CODE, 'artifact_module_unknown')

    def test_a_backup_whose_module_rows_cannot_be_read_is_refused(self):
        self.addCleanup(self.cluster.sql, LIVE, "DELETE FROM ir_module_module WHERE name IS NULL OR name = 'unread'", ODOO_RUNTIME_ROLE)
        for minute, row in enumerate(("NULL, 'installed'", "'unread', NULL"), start=1):
            with self.subTest(row=row):
                self.cluster.sql(LIVE, f"INSERT INTO ir_module_module (name, state, latest_version) VALUES ({row}, '1.0')", role=ODOO_RUNTIME_ROLE)
                stamp = NOW + timedelta(minutes=minute)
                self.capture(self.store, stamp)
                self.assert_refused('inspect-modules failed: unreadable_answer', captured_at=stamp.strftime(STAMP_FORMAT))
                self.cluster.sql(LIVE, "DELETE FROM ir_module_module WHERE name IS NULL OR name = 'unread'", role=ODOO_RUNTIME_ROLE)

    def test_a_backup_sealed_under_a_key_that_left_the_ring_is_refused_before_a_database_exists(self):
        self.addCleanup(self.cluster.sql, LIVE, 'DROP TABLE a_secret', ODOO_RUNTIME_ROLE)
        self.cluster.sql(LIVE, f"CREATE TABLE a_secret (name varchar, first_enc varchar, second_enc text); INSERT INTO a_secret VALUES ('k7.gAAAAAB', '{sealed('k2')}', NULL), "
                               f"('one', '{sealed('k0')}', '{sealed(None, 5000)}'), ('two', '', 'k8.not-a-token')", role=ODOO_RUNTIME_ROLE)
        self.capture(self.store, NOW)
        at = {'captured_at': NOW.strftime(STAMP_FORMAT)}
        for ring, missing in ((('k1', 'k2'), 'k0'), (('k0', 'k2'), 'k1'), (('k2',), 'k0, k1')):
            with self.subTest(ring=ring):
                self.host.rendered = {'stack-services': with_ring(*ring)}
                error = self.assert_refused(CodedRefusalError, **at)
                self.assertEqual((error.CODE, str(error).rpartition(': ')[2]), ('sealed_key_missing', missing))
        self.host.rendered = {'stack-services': with_ring('k0', 'k1', 'k2')}
        self.assert_ready(self.prepare(**at))

    def test_sealed_columns_or_a_key_ring_that_cannot_be_read_are_never_none(self):
        execute = self.host.execute
        for cut in ('', 'LIWAN_COLUMNS_LISTED\n', 'CREATE TABLE public.ir_module_module (\n    id integer\n);\n'):
            def lying(argv, stage, kwargs, cut=cut):
                return subprocess.CompletedProcess(argv, 0, cut, '') if stage == 'inspect-columns' else execute(argv, stage, kwargs)

            with self.subTest(cut=cut), mock.patch.object(self.host, 'execute', lying):
                self.assert_refused('inspect-columns failed: unreadable_answer')
        for ring in ((), ('k1', 'K 2')):
            with self.subTest(ring=ring):
                self.host.rendered = {'stack-services': with_ring(*ring)}
                self.assert_refused('stack-services failed: unreadable_answer')

    def test_a_stack_whose_odoo_is_not_the_served_one_is_refused(self):
        def another_odoo(document):
            document['services']['odoo']['image'] = 'liwan-odoo:latest'
            return document

        self.host.rendered = {'stack-services': another_odoo}
        self.assertEqual(self.assert_refused(CodedRefusalError).CODE, 'stack_not_served_release')

    def test_a_backup_without_a_tenant_profile_is_refused(self):
        self.addCleanup(self.cluster.sql, LIVE, 'INSERT INTO liwan_tenant_profile DEFAULT VALUES', ODOO_RUNTIME_ROLE)
        self.cluster.sql(LIVE, 'DELETE FROM liwan_tenant_profile', role=ODOO_RUNTIME_ROLE)
        self.capture(self.store, NOW)
        self.assertEqual(self.assert_refused(CodedRefusalError, captured_at=NOW.strftime(STAMP_FORMAT)).CODE, 'artifact_no_tenant_profile')

    def test_a_host_that_does_not_prove_its_release_makes_no_copy(self):
        (self.pool / 'state' / 'served.json').unlink()
        self.assertEqual(self.assert_refused(CodedRefusalError).CODE, 'no_served_release')
        self.assertEqual(self.assert_refused(CodedRefusalError, dry_run=True).CODE, 'no_served_release')
        self.assertFalse(set(self.host.stages()) - {'writer-check'})

    def test_a_disk_without_room_is_refused_before_and_after_the_fetch(self):
        self.host.docker_free = [0]
        self.assert_refused(StorageInsufficientError)
        self.assertNotIn('inspect-modules', self.host.stages())
        self.host.docker_free = [1 << 50, 0]
        self.assert_refused(StorageInsufficientError)
        self.assertIn('inspect-modules', self.host.stages())

    def test_a_copy_that_would_bring_the_docker_disk_to_its_alert_level_is_refused(self):
        manifest = json.loads(self.store.get(artifact.artifact_prefix(TENANT, 'hourly', CAPTURED_AT) + artifact.MANIFEST_NAME))
        files = disk_space.space_for(manifest['contents_object_bytes'], manifest['contents_object_count'])
        copy = manifest['database_bytes'] + disk_space.WAL_BYTES + files
        self.host.docker_total = 1000 * 1024 ** 3
        level = self.host.docker_total * (100 - DEFAULT_DISK_USAGE_PERCENT) // 100 + copy
        self.host.docker_free = [level]
        self.assert_refused(StorageInsufficientError, dry_run=True)
        self.assert_refused(StorageInsufficientError)
        self.assertNotIn('inspect-modules', self.host.stages())
        self.host.docker_free = [level + 1, level]
        self.assert_refused(StorageInsufficientError)
        self.assertIn('inspect-modules', self.host.stages())
        self.host.docker_free = [level + 1]
        self.assertEqual(self.prepare(dry_run=True)['status'], 'dry_run')
        self.assert_ready(self.prepare())

    def test_a_database_or_filestore_nobody_can_prove_is_refused_and_kept(self):
        copy = self.names.database
        self.cluster.sql('postgres', f'CREATE DATABASE {copy} IS_TEMPLATE true')
        self.assertEqual(self.assert_refused(CopyUnprovenError).CODE, 'copy_unproven')
        self.assertTrue(self.cluster.exists(copy))
        self.drop_copy(copy)
        (self.host.filestore / copy).mkdir()
        self.assert_refused(CopyUnprovenError)
        self.assertTrue((self.host.filestore / copy).is_dir())
        (self.host.filestore / copy).rmdir()
        self.names.state_path(self.state).write_text('{"schema_version": 2}', encoding='utf-8')
        self.assert_refused(CopyUnprovenError)
        self.assertFalse({'drop', 'remove-files'} & set(self.host.stages()))

    def test_a_database_that_carries_another_restore_id_is_never_dropped(self):
        self.run_killed('restore-db', 'after')
        self.record_path.unlink()
        self.cluster.sql('postgres', f"COMMENT ON DATABASE {self.names.database} IS 'somebody else made this'")
        stages = len(self.host.stages())
        with self.assertRaises(CopyUnprovenError):
            self.prepare()
        self.assertTrue(self.cluster.exists(self.names.database))
        self.assertFalse({'drop', 'remove-files', 'create'} & set(self.host.stages()[stages:]))
        self.assertTrue(self.names.state_path(self.state).exists())

    def test_a_record_that_exists_or_a_reason_of_two_lines_is_refused(self):
        with self.assertRaisesRegex(BackupError, '--reason'):
            self.request(reason='two\nlines')
        with self.assertRaisesRegex(BackupError, '--operator'):
            self.request(operator='')
        self.record_path.touch()
        with self.assertRaisesRegex(BackupError, '--record'):
            self.request()

    # -- failures ----------------------------------------------------------------------------------------------------------

    def test_a_failure_at_each_stage_leaves_no_copy_no_files_and_no_state(self):
        for stage in BUILD_STAGES:
            for when in ('before', 'after'):
                if (stage, when) == ('create', 'after'):
                    continue  # psql that says "refused" after a CREATE that worked: see the next test
                with self.subTest(stage=stage, when=when):
                    self.host.fail = {stage: (when, 1, 'ERROR: could not extend file: No space left on device; password=hunter2')}
                    record = self.prepare()
                    self.assert_failed(record, stage)
                    self.assertEqual(record['rollback_incomplete'], [])
                    self.assertNotIn('hunter2', self.record_path.read_text(encoding='utf-8'))
                    self.record_path.unlink()

    def test_a_create_whose_answer_was_lost_is_removed_and_one_the_server_refused_is_not(self):
        self.host.fail = {'create': ('after', 137, '')}
        self.assert_failed(self.prepare(), 'create')
        self.record_path.unlink()
        # Somebody else made the name in the moment between the last look and the CREATE.
        self.host.fail = {}
        self.host.before['create'] = lambda: self.cluster.sql('postgres', f'CREATE DATABASE {self.names.database} IS_TEMPLATE true')
        record = self.prepare()
        self.assertEqual((record['failure'], record['rollback_incomplete']), ({'stage': 'create', 'reason': 'create_refused'}, ['database_unproven']))
        self.assertTrue(self.cluster.exists(self.names.database))
        self.assertEqual(list(self.state.iterdir()), [])

    def test_a_create_that_worked_behind_a_failure_of_the_client_is_removed_now_or_by_the_next_run(self):
        self.host.fail = {'create': ('after', 1, 'error during connect: the docker daemon went away')}
        record = self.prepare()
        self.assert_failed(record, 'create')
        self.assertEqual((record['failure']['reason'], record['rollback_incomplete']), ('exit_1', []))
        self.record_path.unlink()
        for finish in (self.prepare, self.discard):
            with self.subTest(finish=finish.__name__):
                self.host.fail = {'create': ('after', 1, 'error during connect'), 'drop': ('before', 1, 'error during connect')}
                self.assertEqual(self.prepare()['rollback_incomplete'], ['database'])
                self.assertEqual(self.copy().read_state().status, 'preparing')
                self.record_path.unlink()
                self.host.fail = {}
                finish()
                self.discard()
                self.assert_no_copy()

    def test_a_filestore_somebody_else_made_meanwhile_is_kept(self):
        theirs = self.host.filestore / self.names.database
        self.host.after['restore-db'] = theirs.mkdir
        record = self.prepare()
        self.assertEqual(record['failure'], {'stage': 'unpack', 'reason': 'target_exists'})
        self.assertTrue(theirs.is_dir())
        self.assertFalse(self.cluster.exists(self.names.database))

    def test_a_disk_that_fills_during_the_unpack_leaves_nothing(self):
        def full():
            shutil.rmtree(self.host.filestore / self.names.database / store_name(LOCAL_FILES[0])[:2])

        self.host.after['unpack'] = full
        self.host.fail = {'unpack': ('after', 1, 'OSError: [Errno 28] No space left on device')}
        self.assert_failed(self.prepare(), 'unpack')

    def test_a_state_directory_without_space_leaves_nothing(self):
        written = record_files.write_new_file

        def full(path, data, mode):
            if path.name.startswith('.restore-copy'):
                raise OSError(28, 'No space left on device')
            written(path, data, mode)

        with mock.patch.object(record_files, 'write_new_file', full):
            self.assert_refused('cannot write the state')

    def test_a_signal_ends_the_run_through_its_clean_up(self):
        for stage in ('inspect-modules', *BUILD_STAGES):
            with self.subTest(stage=stage):
                self.host.after = {stage: lambda: os.kill(os.getpid(), signal.SIGTERM), 'drop': lambda: os.kill(os.getpid(), signal.SIGHUP)}
                if stage == 'inspect-modules':
                    with self.assertRaises(RestoreTerminated):
                        self.prepare()
                    self.assertFalse(self.record_path.exists())
                    self.assert_no_copy()
                    continue
                record = self.prepare()
                self.assert_failed(record, 'terminated')
                self.assertEqual((record['failure']['reason'], record['rollback_incomplete']), ('SIGTERM', []))
                self.record_path.unlink()
        self.assertEqual(signal.getsignal(signal.SIGTERM), signal.SIG_DFL)

    def test_an_error_nobody_expected_is_cleaned_up_recorded_and_raised(self):
        with mock.patch.object(prepare, 'read_back', side_effect=RuntimeError('a defect')), self.assertRaisesRegex(RuntimeError, 'a defect'):
            self.prepare()
        self.assert_failed(json.loads(self.record_path.read_text(encoding='utf-8')), 'restore')

    def test_what_could_not_be_removed_is_named_and_the_next_run_removes_it(self):
        self.host.fail = {'restore-ai': ('before', 1, ''), 'drop': ('before', 1, ''), 'remove-files': ('before', 1, '')}
        record = self.prepare()
        self.assertEqual((record['status'], record['rollback_incomplete']), ('failed', ['database']))
        self.assertTrue(self.names.state_path(self.state).exists())
        self.record_path.unlink()
        self.host.fail = {}
        self.assert_ready(self.prepare())

    def test_a_record_that_cannot_be_written_does_not_undo_a_finished_copy(self):
        with mock.patch.object(record_files, 'replace_record', side_effect=OSError(28, 'No space left on device')):
            record = self.prepare()
        self.assertFalse(record['record_written'])
        self.assert_ready(record)
        self.assertEqual(json.loads(self.record_path.read_text(encoding='utf-8'))['status'], 'started')

    # -- a killed run --------------------------------------------------------------------------------------------------------

    def test_a_run_killed_at_any_stage_is_cleaned_by_the_next_one_which_succeeds(self):
        self.another_tenants_copy()
        for stage, when in (('inspect-modules', 'after'), ('create', 'before'), *((stage, 'after') for stage in BUILD_STAGES)):
            with self.subTest(stage=stage, when=when):
                self.assertEqual(self.run_killed(stage, when), -signal.SIGKILL)
                left = [row[0] for row in self.host.containers() if self.names.digest in row[0]]
                self.assertEqual(len(left), 1)
                self.assertTrue([path for path in self.state.iterdir() if path.name.startswith(self.names.work_prefix)])
                self.record_path.unlink(missing_ok=True)
                commands = len(self.host.commands())
                self.assert_ready(self.prepare())
                # The container that may still be writing goes before anything it could write to.
                later = self.host.commands()[commands:]
                removed = next(index for index, entry in enumerate(later) if entry['argv'][:4] == ['docker', 'rm', '--force', left[0]])
                self.assertFalse({'drop', 'remove-files', 'create'} & {entry['stage'] for entry in later[:removed]})
                self.assert_the_other_tenant_was_left_alone()
                self.discard()

    def test_a_run_killed_in_its_clean_up_is_cleaned_by_the_next_one(self):
        self.host.fail = {'check-files': ('after', 1, '')}
        for stage in ('drop', 'remove-files'):
            with self.subTest(stage=stage):
                self.assertEqual(self.run_killed(stage, 'after'), -signal.SIGKILL)
                self.record_path.unlink()
                with mock.patch.object(self.host, 'fail', {}):
                    self.assert_ready(self.prepare())
                self.discard()

    def test_a_container_that_cannot_be_removed_refuses_the_run_and_nothing_under_it_is_touched(self):
        self.run_killed('unpack', 'after')
        self.record_path.unlink()
        self.host.stuck = {row[0] for row in self.host.containers()}
        with mock.patch.object(workspace_copy, 'CONTAINER_REMOVAL_WAIT_SECONDS', 0), \
                self.assertRaisesRegex(BackupError, 'cannot be removed: containers, database, filestore'):
            self.prepare()
        self.assertTrue(self.cluster.exists(self.names.database))
        self.assertFalse({'drop', 'remove-files'} & set(self.host.stages()))

    def test_a_create_the_server_still_runs_for_a_killed_client_makes_no_database_after_the_drop(self):
        blocker = subprocess.Popen([*self.cluster.argv, '-X', '-q', '-At', '-d', 'postgres'], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.addCleanup(blocker.communicate)
        blocker.stdin.write('BEGIN; LOCK TABLE pg_database IN SHARE MODE; SELECT 1;\n')
        blocker.stdin.flush()
        self.assertEqual(blocker.stdout.readline().strip(), '1')
        running = f"SELECT count(*) FROM pg_stat_activity WHERE state = 'active' AND query LIKE 'CREATE DATABASE \"{self.names.database}\"%'"
        client = subprocess.Popen([*self.cluster.argv, '-X', '-d', 'postgres', '-c', f'CREATE DATABASE "{self.names.database}" IS_TEMPLATE true'],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.wait_for(running, '1')
        client.kill()
        client.wait()
        self.assertEqual(self.cluster.sql('postgres', running), '1')
        script = tenant_restore.drop_template_script(self.names.database, DB_SERVICE).replace('-h db ', f'-h {self.cluster.socket} ')
        drop = subprocess.Popen(['/bin/sh', '-c', script], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                text=True, env=cluster_environment(self.cluster))
        self.wait_for(running, '0')
        blocker.stdin.write('COMMIT;\n')
        blocker.stdin.flush()
        self.assertEqual(drop.communicate(timeout=60)[1].count('ERROR'), 0)
        self.assertEqual((drop.returncode, self.cluster.exists(self.names.database)), (0, False))

    def test_the_addons_path_is_the_one_the_image_starts_odoo_with(self):
        entrypoint = (REPO / 'deploy' / 'odoo' / 'entrypoint.sh').read_text(encoding='utf-8')
        for text in ('--addons-path=/opt/odoo/addons,/opt/liwan/addons,', '/opt/liwan/tools/oca_addons.py path --dest /opt/oca', '--odoo-root /opt/odoo'):
            self.assertIn(text, entrypoint)
        self.assertIn('--addons-path=/opt/odoo/addons,/opt/liwan/addons,', release_state.MODULES_SCRIPT)


class TestPrepareWithABucket(PrepareCase):
    external = EXTERNAL_KEYS
    MISSING = '77/invoice-47.pdf'

    def writes(self) -> list[str]:
        return [path.removeprefix(f'/{BUCKET_NAME}/') for method, path in self.requests if method not in ('GET', 'HEAD')]

    def test_a_bucket_that_holds_every_object_is_only_read_whatever_its_runtime_key_was(self):
        record = self.prepare()
        self.assert_ready(record)
        self.assertEqual(record['counts'], {'attachment_objects': 4, 'external_objects': 2, 'external_objects_put_back': 0})
        self.assertEqual(self.writes(), [])
        text = self.record_path.read_text(encoding='utf-8') + self.names.state_path(self.state).read_text(encoding='utf-8')
        for secret in (*EXTERNAL_KEYS, 'invoice-47', 'fixture-access-key', 'fixture-secret-key', 'a-key-rotated-since'):
            self.assertNotIn(secret, text)

    def test_missing_objects_are_put_back_last_and_nothing_else_is_written(self):
        for key in EXTERNAL_KEYS:
            del self.bucket.objects[key]
        self.host.after['check-files'] = lambda: self.assertEqual(self.writes(), [])
        record = self.prepare()
        self.assert_ready(record)
        self.assertEqual(record['counts']['external_objects_put_back'], 2)
        self.assertEqual(self.bucket.objects, {**EXTERNAL_KEYS, **LIVE_BUCKET_FILE})
        self.assertEqual(set(self.writes()), set(EXTERNAL_KEYS))
        self.assertEqual(self.host.stages()[-1], 'report-copy')

    def test_a_failed_copy_writes_nothing_to_the_bucket(self):
        del self.bucket.objects[self.MISSING]
        self.host.fail = {'check-files': ('before', 1, '')}
        self.assert_failed(self.prepare(), 'check-files')
        self.assertEqual(self.writes(), [])

    def test_a_tenant_retired_before_the_put_back_gets_no_object(self):
        del self.bucket.objects[self.MISSING]
        self.host.after['check-files'] = lambda: setattr(self, 'registry', lambda: {**self.binding, 'retired': True})
        self.assert_failed(self.prepare(), 'binding-check')
        self.assertEqual(self.writes(), [])

    def test_a_put_back_never_overwrites_and_its_failure_removes_the_copy_and_names_no_key(self):
        del self.bucket.objects[self.MISSING]
        self.host.after['check-files'] = lambda: self.bucket.objects.update({self.MISSING: b'written by the live workspace'})
        record = self.prepare()
        self.assert_failed(record, 'put-back')
        self.assertEqual(record['rollback_incomplete'], ['bucket_objects'])
        self.assertEqual(self.bucket.objects[self.MISSING], b'written by the live workspace')
        self.assertNotIn('invoice-47', self.record_path.read_text(encoding='utf-8'))

    def test_an_object_that_does_not_read_back_as_written_removes_the_copy(self):
        del self.bucket.objects[self.MISSING]
        send = self.bucket.__call__

        def corrupt(request):
            if request.method == 'GET' and request.download is not None and self.writes():
                request.download.write(b'!' * len(EXTERNAL_KEYS[self.MISSING]))
                return 200, {}, b''
            return send(request)

        with self.patched_transport(lambda request: self.requests.append((request.method, urlsplit(request.url).path)) or corrupt(request)):
            record = self.prepare()
        self.assert_failed(record, 'put-back')
        self.assertEqual(record['failure']['reason'], 'object_altered')

    def test_an_altered_or_unreadable_object_is_refused(self):
        for payload in (b'!' * len(EXTERNAL_KEYS[self.MISSING]), b'another size'):
            with self.subTest(payload=payload):
                self.bucket.objects[self.MISSING] = payload
                error = self.assert_refused(prepare.BucketObjectsAlteredError)
                self.assertNotIn('invoice-47', str(error))
        with self.patched_transport(lambda request: (500, {}, b'')):
            self.assert_refused(prepare.BucketObjectsAlteredError)

    def test_a_workspace_without_a_trusted_original_bucket_is_refused(self):
        for storage in (None, replace(self.storage(), original=None)):
            with self.subTest(storage=storage):
                self.assert_refused(ObjectStorageUnsupportedError, attachment_storage=storage)
        self.assertEqual(self.requests, [])

    def test_a_dump_that_names_another_bucket_or_endpoint_is_refused(self):
        self.assert_refused('storage binding disagrees', attachment_storage=self.storage(bucket='liwan-tenant-other'))
        self.assert_refused('storage binding disagrees', attachment_storage=self.storage(endpoint=ENDPOINT.replace('fixture', 'another')))
        self.assertEqual(self.requests, [])

    def test_a_storage_binding_of_another_database_is_refused_before_any_command(self):
        self.assert_refused('disagrees with the registry', attachment_storage=replace(self.storage(), database=OTHER))
        self.assertEqual(self.host.commands(), [])


# ---------------------------------------------------------------------------------------------------------------------
# The command line, with the registry, the keyring and the runtime configuration read from their files.
# ---------------------------------------------------------------------------------------------------------------------

HOSTILE_TENANTS = ('acme; rm -rf /', '$(id)', '`id`', 'acme*', "acme' OR '1'='1", 'acme"', '../acme', 'a/b', 'acme\n', '')


@unittest.skipUnless(shutil.which('node'), 'node reads the tenant registry')
class CommandCase(PrepareCase):
    def setUp(self) -> None:
        super().setUp()
        self.registry_path = self.root / 'registry.json'
        self.publish()
        self.runtime_path = self.root / 'shared-runtime.json'
        self.runtime_path.write_text(json.dumps({
            'schemaVersion': 1, 'projectName': PROJECT, 'composeFile': str(self.root / 'compose.yml'), 'envFile': str(self.root / 'env'),
            'stateDir': str(self.state), 'domainSuffix': 'example.test'}), encoding='utf-8')
        patcher = mock.patch.dict(os.environ, self.environment())
        patcher.start()
        self.addCleanup(patcher.stop)

    def environment(self) -> dict[str, str]:
        return {REGISTRY_ENVIRONMENT_VARIABLE: str(self.registry_path), KEYRING_ENVIRONMENT_VARIABLE: str(self.fixture / 'keyring'),
                KEY_ID_ENVIRONMENT_VARIABLE: 'k1',
                'NODE_COMPILE_CACHE': str(self.fixture / 'node-cache')}  # the registry reader strips its types on every start otherwise

    def publish(self, *, retired: tuple[str, ...] = (), closed: tuple[str, ...] = (), unbound: tuple[str, ...] = (), databases=None) -> None:
        """The registry as the control plane publishes it, with both tenants bound unless said otherwise; ``closed`` ones are under maintenance."""
        databases = {TENANT: LIVE, OTHER_TENANT: OTHER, **(databases or {})}
        targets = [{'host': f'{tenant}.example', 'tenantId': tenant, 'database': database, 'filestore': database,
                    'enabled': tenant not in (*retired, *closed), 'registryRevision': 1, **({'retired': True} if tenant in retired else {})}
                   for tenant, database in databases.items() if tenant not in unbound]
        self.registry_path.write_text(json.dumps({'schemaVersion': 1, 'snapshotRevision': 1, 'targets': targets}), encoding='utf-8')

    def command(self, *argv: str) -> tuple[int, dict | None, str]:
        """Exit code, the JSON on stdout and the text on stderr; every line of it is one this command line writes."""
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = cli.main([argv[0], '--runtime-config', str(self.runtime_path), *argv[1:]], runner=self.host)
        for line in stderr.getvalue().splitlines():
            self.assertTrue(line.startswith('workspace_restore: '), line)
        return code, json.loads(stdout.getvalue()) if stdout.getvalue() else None, stderr.getvalue()

    def audit(self, *extra: str) -> tuple[str, ...]:
        return ('--record', str(self.record_path), '--operator', 'operator-one', '--reason', 'the customer lost records', *extra)

    def run_prepare(self, *extra: str, tenant: str = TENANT):
        return self.command('prepare', '--tenant', tenant, '--captured-at', STAMP, '--store-root', str(self.root / 'store'), *self.audit(*extra))

    def run_discard(self, *extra: str, tenant: str = TENANT):
        return self.command('discard', '--copy', '--tenant', tenant, *self.audit(*extra))

    def run_status(self, tenant: str | None = TENANT) -> dict[str, object]:
        """The one entry ``status`` prints, which changes nothing."""
        before = self.snapshot()
        code, answer, _stderr = self.command('status', *(('--tenant', tenant) if tenant is not None else ()))
        self.assertEqual((code, self.snapshot()), (0, before))
        return answer['copies'][0] if tenant is not None else answer['copies']

    def snapshot(self) -> list:
        """Everything a command could change: the files with their bytes, the containers and the databases."""
        files = [(str(path), path.read_bytes() if path.is_file() else None) for path in sorted(self.root.rglob('*'))
                 if path != self.host.log and self.root / 'locks' not in (path, *path.parents)]
        databases = self.cluster.sql('postgres', "SELECT datname, datistemplate, datallowconn, datacl, shobj_description(oid, 'pg_database') FROM pg_database ORDER BY 1")
        return [files, databases]

    def make_copy(self) -> dict[str, object]:
        code, record, stderr = self.run_prepare()
        self.assertEqual((code, stderr), (0, ''))
        self.assert_ready(record)
        self.record_path.unlink()
        return record

    def assert_changes_nothing(self, run, code: int, reason: str | None = None, message: str = '') -> dict | None:
        before = self.snapshot()
        got, answer, stderr = run()
        self.assertEqual((got, self.snapshot()), (code, before), stderr)
        self.assertIn(message, stderr)
        if reason is not None:
            self.assertEqual(answer, {'status': 'refused', 'reason': reason})
        return answer

    def refuse_writes(self, code: int, *paths: Path, when=lambda payload: True):
        """Every new file for one of ``paths`` fails with the OS error ``code``, once ``when`` accepts what it would hold."""
        names = {name for path in paths for name in (path, record_files.replacement_path(path))}
        write = record_files.write_new_file

        def refuse(path, data, mode):
            if path in names and when(json.loads(data)):
                raise OSError(code, os.strerror(code))
            write(path, data, mode)

        return mock.patch.object(record_files, 'write_new_file', refuse)


class TestStatusReporting(unittest.TestCase):
    def test_retired_binding_is_rechecked_before_the_first_copy_claim(self):
        run = object.__new__(prepare._Prepare)
        run.copy = mock.Mock(names=CopyNames(LIVE))
        run.state = object()
        run.request = mock.Mock(tenant=TENANT)
        run.read_binding = lambda: {'database': LIVE, 'filestore': LIVE, 'retired': True}
        run.bound_databases = lambda: [LIVE]
        with self.assertRaises(BackupError):
            run.claim()
        run.copy.write_state.assert_not_called()

    def test_status_names_the_binding_state_without_claiming_a_moved_workspace_is_gone(self):
        for state in ('retired', 'unbound', 'bound_to_another_database'):
            with self.subTest(state=state), mock.patch.object(cli, 'load_runtime_config'), \
                    mock.patch.object(cli, 'workspace_status', return_value={'copies': [
                        {'orphan': True, 'tenant': 'acme', 'tenant_state': state, 'copy': 'liwan_copy_0123456789abcdef'},
                    ]}), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as stderr:
                code = cli.main(['status', '--runtime-config', '/unopened/runtime.json'])
                self.assertEqual(code, 0)
                self.assertIn(f'tenant acme is {state};', stderr.getvalue())
                self.assertNotIn('is gone', stderr.getvalue())
                self.assertIn('discard --copy', stderr.getvalue())


class TestCommands(CommandCase):
    def test_a_copy_is_prepared_shown_and_discarded_and_no_service_is_touched(self):
        code, record, stderr = self.run_prepare()
        self.assertEqual((code, stderr), (0, ''))
        self.assert_ready(record)
        self.assertEqual(json.loads(self.record_path.read_text(encoding='utf-8')), record)
        copy = self.run_status()
        state = self.copy().read_state()
        self.assertLess(0, copy.pop('age_seconds'))
        self.assertEqual(copy, {
            'tenant': TENANT, 'tenant_state': 'bound', 'orphan': False, 'database': LIVE, 'copy': self.names.database, 'state': 'ready',
            'source_backup': record['artifact'], 'captured_at': CAPTURED_AT.isoformat(), 'started_at': state.started_at, 'ready_at': state.ready_at,
            'upgrade_required': RELOAD, 'upgrade': None, 'upgraded': None, 'parts': {'database': True, 'filestore': True, 'containers': 0, 'work_directory': 0}})
        self.assertEqual(record['artifact']['captured_at'], STAMP)
        self.record_path.unlink()
        code, discarded, stderr = self.run_discard()
        self.assertEqual((code, stderr), (0, ''))
        self.assertEqual(json.loads(self.record_path.read_text(encoding='utf-8')), discarded)
        self.assertEqual({key: discarded[key] for key in ('status', 'tenant', 'tenant_state', 'database', 'copy', 'copy_status', 'artifact', 'operator', 'reason', 'not_removed', 'failure')}, {
            'status': 'discarded', 'tenant': TENANT, 'tenant_state': 'bound', 'database': LIVE, 'copy': self.names.database, 'copy_status': 'ready',
            'artifact': record['artifact'], 'operator': 'operator-one', 'reason': 'the customer lost records', 'not_removed': [], 'failure': None})
        self.assert_no_copy()
        self.assertEqual(self.run_status()['state'], 'none')
        docker = [entry['argv'] for entry in self.host.commands()]
        self.assertEqual({argv[argv.index('run')] if 'run' in argv else argv[1] for argv in docker if 'config' not in argv}, {'run', 'ps'})
        self.assertFalse({'stop', 'restart', 'up', 'down', 'start', 'kill', 'create', '--force-recreate'} & {word for argv in docker for word in argv})

    def test_the_age_of_a_copy_counts_from_when_it_was_ready(self):
        self.prepare()
        status = cli.workspace_status(self.runtime, tenant=TENANT, read_binding=lambda _tenant: self.binding, bound_databases=lambda: self.bound,
                                      runner=self.host, now=datetime(2026, 12, 20, 8, tzinfo=timezone.utc))
        self.assertEqual(status['copies'][0]['age_seconds'], 7200.0)

    # -- the report --------------------------------------------------------------------------------------------------------

    def test_the_report_counts_the_rows_of_both_sides_and_what_came_since_the_capture(self):
        self.addCleanup(self.cluster.sql, LIVE, "DELETE FROM sale_order WHERE name <> 'S0001'; DELETE FROM sale_order_tag_rel WHERE tag_id > 2; DROP TABLE made_since", ODOO_RUNTIME_ROLE)
        self.cluster.sql(LIVE, (
            "INSERT INTO sale_order (name, create_date) VALUES ('a private name', '2026-12-20 03:00'), ('S0003', '2026-12-20 04:00');"
            'INSERT INTO sale_order_tag_rel VALUES (2, 3); CREATE TABLE made_since (id integer); INSERT INTO made_since VALUES (1);'), role=ODOO_RUNTIME_ROLE)
        code, record, _stderr = self.run_prepare()
        self.assertEqual((code, record['report']['unavailable']), (0, {}))
        self.assertEqual(record['report']['tables'], {
            'ir_attachment': {'live': 3, 'copy': 3, 'created_since_capture': None},
            'ir_module_module': {'live': 5, 'copy': 5, 'created_since_capture': None},
            'liwan_tenant_profile': {'live': 1, 'copy': 1, 'created_since_capture': None},
            'made_since': {'live': 1, 'copy': None, 'created_since_capture': None},
            'sale_order': {'live': 3, 'copy': 1, 'created_since_capture': 2},
            'sale_order_tag_rel': {'live': 3, 'copy': 2, 'created_since_capture': None}})
        self.assertEqual((record['artifact_captured_at'], record['data_loss_window_seconds'] > 0), (CAPTURED_AT.isoformat(), True))
        self.assertNotIn('a private name', self.record_path.read_text(encoding='utf-8'))
        for stage in ('report-live', 'report-copy'):
            argv = next(entry['argv'] for entry in self.host.commands() if entry['stage'] == stage)
            self.assertTrue(argv[-1].startswith('SET TRANSACTION READ ONLY;'))
        with self.assertRaisesRegex(RestoreStageError, 'exit_1'):
            self.copy().stack.psql('write', ODOO_RUNTIME_ROLE, LIVE, 'SET TRANSACTION READ ONLY; CREATE TABLE never (id integer)')

    def test_a_live_database_that_cannot_be_read_does_not_cost_the_copy(self):
        self.host.fail = {'report-live': ('before', 2, 'password=hunter2')}
        code, record, stderr = self.run_prepare()
        self.assertEqual((code, record['report']['unavailable']), (0, {'live': 'exit_2'}))
        self.assertEqual(record['report']['tables']['sale_order'], {'live': None, 'copy': 1, 'created_since_capture': None})
        self.assertIn('could not be counted: live', stderr)
        self.assertNotIn('hunter2', stderr + json.dumps(record))
        self.assert_ready(record)

    # -- what each outcome exits with ------------------------------------------------------------------------------------

    def test_a_refusal_exits_2_and_leaves_nothing(self):
        self.assert_changes_nothing(lambda: self.run_prepare('--operator', 'two\nlines'), 2, message='--operator')
        self.assert_changes_nothing(lambda: self.run_discard('--reason', ''), 2, message='--reason')
        self.host.docker_free = [0]
        self.assert_changes_nothing(self.run_prepare, 2, 'storage_insufficient')
        self.host.docker_free = [1 << 50]
        self.publish(retired=(TENANT,))
        self.assert_changes_nothing(self.run_prepare, 2, message='is retired')
        self.publish(unbound=(TENANT,))
        self.assert_changes_nothing(self.run_prepare, 2, message='does not bind the tenant')
        self.registry_path.write_text('{', encoding='utf-8')
        for run in (self.run_prepare, self.run_discard, lambda: self.command('status', '--tenant', TENANT)):
            self.assert_changes_nothing(run, 2, message='could not read a valid tenant registry binding')
        self.publish()
        self.make_copy()
        self.assert_changes_nothing(self.run_prepare, 2, 'copy_exists')
        self.record_path.touch()
        self.assert_changes_nothing(self.run_discard, 2, message='--record')

    def test_a_store_that_does_not_answer_is_a_refusal(self):
        with mock.patch.object(FilesystemStore, 'list', side_effect=s3_client.TransientStorageError('storage transfer timed out')):
            self.assert_changes_nothing(self.run_prepare, 2, message='storage transfer timed out')

    def test_a_failure_exits_3_and_leaves_no_copy(self):
        self.host.fail = {'restore-db': ('after', 1, 'password=hunter2')}
        code, record, stderr = self.run_prepare()
        self.assertEqual((code, stderr), (3, 'workspace_restore: failed at stage restore-db: exit_1\n'))
        self.assert_failed(record, 'restore-db')
        self.record_path.unlink()
        self.host.fail = {'restore-db': ('before', 1, ''), 'drop': ('before', 1, '')}
        code, record, stderr = self.run_prepare()
        self.assertEqual((code, record['rollback_incomplete']), (3, ['database']))
        self.assertIn('could be removed or confirmed: database', stderr)

    def test_a_signal_before_anything_was_made_exits_3(self):
        self.host.after['inspect-modules'] = lambda: os.kill(os.getpid(), signal.SIGTERM)
        self.assert_changes_nothing(self.run_prepare, 3, message='terminated by SIGTERM')

    def test_a_defect_exits_3_and_shows_neither_its_text_nor_a_traceback(self):
        secret = RuntimeError('LIWAN_BACKUP_S3_SECRET_KEY=hunter2')
        for run, target in ((self.run_prepare, (prepare, 'read_back')), (self.run_discard, (WorkspaceCopy, 'survey')),
                            (lambda: self.command('status'), (cli, 'workspace_status'))):
            with self.subTest(target=target), mock.patch.object(*target, side_effect=secret):
                code, answer, stderr = run()
                self.assertEqual((code, answer), (3, None))
                self.assertRegex(stderr, r'^workspace_restore: \w+ failed on a defect: RuntimeError at \w+\.py:\d+\n$')
                self.assertNotIn('hunter2', stderr)
            self.record_path.unlink(missing_ok=True)
        self.assert_no_copy()

    def test_work_that_is_done_without_its_record_exits_4(self):
        def full(path, payload):
            if path == self.record_path:
                raise OSError(28, 'No space left on device')
            replace_file(path, payload)

        replace_file = record_files.replace_record
        with mock.patch.object(record_files, 'replace_record', full):
            code, record, stderr = self.run_prepare()
            self.assertEqual((code, record['status'], record['record_written']), (4, 'prepared', False))
            self.assertIn('the JSON on stdout is the record', stderr)
            self.assert_ready(record)
            self.record_path.unlink()
            code, record, _stderr = self.run_discard()
            self.assertEqual((code, record['status'], record['record_written']), (4, 'discarded', False))
        self.assert_no_copy()

    def test_a_held_database_and_another_run_on_the_copy_exit_75(self):
        self.make_copy()
        hold = ReleaseHold(lock_directory())
        self.assertEqual(hold.acquire([LIVE], wait_seconds=0), [])
        for run in (self.run_prepare, self.run_discard):
            self.assert_changes_nothing(run, 75, message='held by a release')
        hold.release()
        with restore_lock(LIVE):
            for run in (self.run_prepare, self.run_discard):
                self.assert_changes_nothing(run, 75, 'restore_in_progress')
            self.assertEqual(self.run_status()['state'], 'ready')

    def test_a_name_that_is_no_tenant_id_is_refused_by_every_command_before_anything_runs(self):
        for tenant in HOSTILE_TENANTS:
            for run in (self.run_prepare, self.run_discard, lambda tenant: self.command('status', '--tenant', tenant)):
                with self.subTest(tenant=tenant), mock.patch.object(subprocess, 'run', side_effect=AssertionError('nothing may run')):
                    code, answer, stderr = run(tenant=tenant)
                    self.assertEqual((code, answer), (2, None))
                    self.assertIn('tenant must match', stderr)
                    self.assertEqual(stderr.count('\n'), 1)
        self.assertEqual((self.host.commands(), list(self.state.iterdir()), self.record_path.exists()), ([], [], False))
        self.assertFalse((self.root / 'locks').exists())

    def test_the_copy_is_named_in_full_and_a_command_that_is_not_there_is_refused(self):
        for argv in (['discard', '--tenant', TENANT, *self.audit()], ['discard', '--cop', '--tenant', TENANT, *self.audit()],
                     ['prepare', '--tenant', TENANT, *self.audit()], ['switch'], []):
            with self.subTest(argv=argv), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as stopped:
                cli.main([*argv[:1], '--runtime-config', str(self.runtime_path), *argv[1:]], runner=self.host)
            self.assertEqual(stopped.exception.code, 2)
        self.assertEqual(self.host.commands(), [])

    # -- dry runs ------------------------------------------------------------------------------------------------------------

    def test_a_dry_run_of_either_command_changes_nothing_and_exits_as_the_run_would(self):
        record = self.assert_changes_nothing(lambda: self.run_prepare('--dry-run'), 0)
        self.assertEqual((record['status'], record['report'], record['record_written']), ('dry_run', None, False))
        self.assertEqual(self.assert_changes_nothing(lambda: self.run_discard('--dry-run'), 0)['status'], 'no_copy')
        self.make_copy()
        record = self.assert_changes_nothing(lambda: self.run_prepare('--dry-run'), 2, message='copy_exists')
        self.assertEqual(record['earlier_copy']['refusal'], 'copy_exists')
        record = self.assert_changes_nothing(lambda: self.run_discard('--dry-run'), 0)
        self.assertEqual((record['status'], record['copy_status'], record['found']),
                         ('dry_run', 'ready', {'database': True, 'filestore': True, 'containers': 0, 'work_directory': 0}))

    def test_a_dry_run_names_a_finished_copy_before_a_full_disk_as_the_run_does(self):
        self.make_copy()
        self.host.docker_free = [0]
        record = self.assert_changes_nothing(lambda: self.run_prepare('--dry-run'), 2, message='copy_exists')
        self.assertEqual((record['earlier_copy']['refusal'], record['storage']), ('copy_exists', None))
        self.assert_changes_nothing(self.run_prepare, 2, 'copy_exists')

    def test_a_dry_run_reports_a_full_disk_beside_remains_the_run_removes_first(self):
        self.host.docker_free = [0]
        self.assert_changes_nothing(lambda: self.run_prepare('--dry-run'), 2, 'storage_insufficient')
        self.host.docker_free = [1 << 50]
        self.assertEqual(self.assert_changes_nothing(lambda: self.run_prepare('--dry-run'), 0)['storage'], 'sufficient')
        self.run_killed('unpack', 'after', self.run_prepare)
        self.record_path.unlink()
        self.host.docker_free = [0]
        record = self.assert_changes_nothing(lambda: self.run_prepare('--dry-run'), 0, message='storage_insufficient')
        self.assertEqual((record['status'], record['earlier_copy']['status'], record['storage']), ('dry_run', 'preparing', 'storage_insufficient'))
        self.host.after['drop'] = lambda: self.host.docker_free.__setitem__(0, 1 << 50)
        code, record, _stderr = self.run_prepare()
        self.assertEqual(code, 0)
        self.assert_ready(record)

    # -- status --------------------------------------------------------------------------------------------------------------

    def test_status_tells_a_copy_that_is_being_built_from_one_that_is_being_removed(self):
        self.assertEqual(self.run_status()['state'], 'none')
        self.assertEqual(self.run_status(None), [])
        for stage, run, state in (('inspect-modules', self.run_prepare, 'preparing'), ('restore-db', self.run_prepare, 'preparing'),
                                  ('drop', self.run_discard, 'removing')):
            with self.subTest(stage=stage):
                if state == 'removing':
                    self.record_path.unlink()
                    self.host.before, self.host.after = {}, {}
                    self.make_copy()
                self.record_path.unlink(missing_ok=True)
                self.assertEqual(self.run_killed(stage, 'after', run), -signal.SIGKILL)
                self.host.after = {}
                copy = self.run_status()
                self.assertEqual((copy['state'], copy['tenant'], copy['source_backup']['captured_at']), (state, TENANT, STAMP))
                self.assertEqual([(entry['copy'], entry['state']) for entry in self.run_status(None)], [(self.names.database, state)])

    def test_status_of_the_host_shows_every_copy_and_names_what_nobody_can_prove(self):
        self.make_copy()
        self.another_tenants_copy()
        stranger = f'liwan_copy_{"0" * 16}'
        self.cluster.sql('postgres', f'CREATE DATABASE {stranger} IS_TEMPLATE true')
        self.addCleanup(self.drop_copy, stranger)
        (self.state / f'restore-copy-{"1" * 16}.json').write_text('{}', encoding='utf-8')
        copies = {copy['copy']: (copy['tenant'], copy['tenant_state'], copy['state'], copy['orphan']) for copy in self.run_status(None)}
        self.assertEqual(copies, {
            self.names.database: (TENANT, 'bound', 'ready', False), CopyNames(OTHER).database: (OTHER_TENANT, 'bound', 'ready', False),
            stranger: (None, None, 'unproven', False), f'liwan_copy_{"1" * 16}': (None, None, 'unproven', False)})

    def test_status_shows_the_copy_of_a_tenant_that_is_gone_and_discard_removes_it(self):
        cases = {'retired': {'retired': (TENANT,)}, 'unbound': {'unbound': (TENANT,)}, 'bound_to_another_database': {'databases': {TENANT: 'liwan_new'}}}
        for state, registry in cases.items():
            with self.subTest(state=state):
                self.publish()
                self.make_copy()
                self.publish(**registry)
                for tenant in (TENANT, None):
                    code, answer, stderr = self.command('status', *(('--tenant', tenant) if tenant else ()))
                    copy = answer['copies'][0]
                    self.assertEqual((code, copy['tenant'], copy['tenant_state'], copy['orphan'], copy['state'], copy['source_backup']['captured_at']),
                                     (0, TENANT, state, True, 'ready', STAMP))
                    self.assertIn(f'orphan copy: tenant {TENANT} is {state};', stderr)
                code, record, _stderr = self.run_discard()
                self.assertEqual((code, record['status'], record['tenant_state'], record['database']), (0, 'discarded', state, LIVE))
                self.assert_no_copy()
                self.assertTrue(self.cluster.exists(LIVE))
                self.record_path.unlink()
                self.assertFalse(self.run_status()['orphan'])

    # -- discard ---------------------------------------------------------------------------------------------------------------

    def test_discard_removes_that_copy_and_nothing_of_another_tenant_or_of_the_live_database(self):
        self.cluster.sql('postgres', tenant_create_database_sql(OTHER))
        self.addCleanup(self.drop_copy, OTHER)
        kept = f'liwan_kept_{self.names.digest}'
        self.cluster.sql('postgres', f'CREATE DATABASE {kept} IS_TEMPLATE true')
        self.addCleanup(self.drop_copy, kept)
        for database in (LIVE, OTHER, kept):
            (self.host.filestore / database).mkdir()
            (self.host.filestore / database / 'file').write_bytes(database.encode())
        self.another_tenants_copy()
        before = self.snapshot()
        self.make_copy()
        code, _record, _stderr = self.run_discard()
        self.assertEqual(code, 0)
        self.record_path.unlink()
        self.assertEqual(self.snapshot(), before)
        self.assert_the_other_tenant_was_left_alone()

    def test_a_discard_without_a_copy_says_so_and_changes_nothing(self):
        for registry in ({}, {'retired': (TENANT,)}, {'unbound': (TENANT,)}):
            with self.subTest(registry=registry):
                self.publish(**registry)
                self.assertEqual(self.assert_changes_nothing(self.run_discard, 0, message='has no copy')['status'], 'no_copy')

    def test_a_copy_nobody_can_prove_is_refused_and_left_as_it_is(self):
        copy = self.names.database
        self.cluster.sql('postgres', f'CREATE DATABASE {copy} IS_TEMPLATE true')
        self.assertEqual(self.run_status()['state'], 'unproven')
        for run in (self.run_discard, lambda: self.run_discard('--dry-run')):
            self.assert_changes_nothing(run, 2, 'copy_unproven')
        self.drop_copy(copy)
        (self.host.filestore / copy).mkdir()
        self.assert_changes_nothing(self.run_discard, 2, 'copy_unproven')
        (self.host.filestore / copy).rmdir()
        self.make_copy()
        self.cluster.sql('postgres', f"COMMENT ON DATABASE {copy} IS 'somebody else made this'")
        self.assertEqual(self.run_status()['state'], 'unproven')
        self.assert_changes_nothing(self.run_discard, 2, 'copy_unproven')
        self.names.state_path(self.state).write_text('{"schema_version": 2}', encoding='utf-8')
        self.assertEqual(self.run_status()['state'], 'unproven')
        for registry in ({}, {'unbound': (TENANT,)}):
            self.publish(**registry)
            self.assert_changes_nothing(self.run_discard, 2, 'copy_unproven')
        self.assertFalse(set(REMOVAL_STAGES) & set(self.host.stages()))

    def test_a_copy_name_that_a_tenant_is_bound_to_is_never_removed(self):
        self.make_copy()
        self.publish(databases={OTHER_TENANT: self.names.database})
        self.assert_changes_nothing(self.run_discard, 2, message='the name of this copy')

    def test_a_release_waits_for_a_discard_and_a_capture_does_not(self):
        self.make_copy()
        seen = {}

        def others():
            seen['release'] = ReleaseHold(lock_directory()).acquire([LIVE], wait_seconds=0)
            with database_lock(LIVE):
                seen['capture'] = True

        self.host.before['drop'] = others
        self.assertEqual(self.run_discard()[0], 0)
        self.assertEqual(seen, {'release': [LIVE], 'capture': True})

    def test_a_discard_killed_at_any_stage_is_finished_by_running_it_again(self):
        self.another_tenants_copy()
        for stage in REMOVAL_STAGES:
            for when in ('before', 'after'):
                for registry in ({}, {'unbound': (TENANT,)}):
                    with self.subTest(stage=stage, when=when, registry=registry):
                        self.publish()
                        self.make_copy()
                        self.publish(**registry)
                        self.assertEqual(self.run_killed(stage, when, self.run_discard), -signal.SIGKILL)
                        self.assertEqual(json.loads(self.record_path.read_text(encoding='utf-8'))['status'], 'started')
                        self.record_path.unlink()
                        code, record, _stderr = self.run_discard()
                        self.assertEqual((code, record['copy_status']), (0, 'removing'))
                        self.assert_no_copy()
                        self.assert_the_other_tenant_was_left_alone()
                        self.record_path.unlink()

    def test_a_discard_removes_what_a_killed_prepare_left(self):
        for stage in ('inspect-modules', 'create', 'unpack'):
            with self.subTest(stage=stage):
                self.assertEqual(self.run_killed(stage, 'after', self.run_prepare), -signal.SIGKILL)
                self.record_path.unlink(missing_ok=True)
                self.assertEqual(self.run_discard()[0], 0)
                self.assert_no_copy()
                self.record_path.unlink()

    # -- the state names the tenant before anything is decrypted, and goes last ----------------------------------------------

    def test_a_prepare_killed_while_it_fetched_is_found_and_removed_when_its_tenant_is_gone(self):
        cases = {'retired': {'retired': (TENANT,)}, 'unbound': {'unbound': (TENANT,)}, 'bound_to_another_database': {'databases': {TENANT: 'liwan_new'}}}
        for stage in ('inspect-modules', 'inspect-storage'):
            for state, registry in cases.items():
                with self.subTest(stage=stage, state=state):
                    self.publish()
                    self.assertEqual(self.run_killed(stage, 'after', self.run_prepare), -signal.SIGKILL)
                    self.assertTrue(list(self.state.rglob('database.dump')))
                    self.publish(**registry)
                    for tenant in (TENANT, None):
                        copy = self.command('status', *(('--tenant', tenant) if tenant else ()))[1]['copies'][0]
                        self.assertEqual((copy['tenant'], copy['tenant_state'], copy['orphan'], copy['state'], copy['database']), (TENANT, state, True, 'preparing', LIVE))
                    code, record, _stderr = self.run_discard()
                    self.assertEqual((code, record['status'], record['copy_status']), (0, 'discarded', 'fetching'))
                    self.assert_no_copy()
                    self.record_path.unlink()

    def test_a_prepare_killed_while_it_wrote_its_first_state_leaves_nothing_after_a_discard(self):
        def killed_before_the_rename():
            with mock.patch.object(record_files.os, 'replace', lambda *_paths: os.kill(os.getpid(), signal.SIGKILL)):
                self.run_prepare()

        self.assertEqual(self.run_killed('no stage', 'after', killed_before_the_rename), -signal.SIGKILL)
        self.assertEqual([path.name for path in self.state.iterdir()], [record_files.replacement_path(self.names.state_path(self.state)).name])
        self.assertEqual(self.assert_changes_nothing(lambda: self.run_discard('--dry-run'), 0)['status'], 'no_copy')
        self.assertEqual(self.run_discard()[1]['status'], 'no_copy')
        self.assertEqual(list(self.state.iterdir()), [])

    def test_a_run_that_only_fetched_proves_no_database_of_the_name(self):
        self.assertEqual(self.run_killed('inspect-modules', 'after', self.run_prepare), -signal.SIGKILL)
        self.cluster.sql('postgres', f'CREATE DATABASE {self.names.database} IS_TEMPLATE true')
        for run in (self.run_prepare, self.run_discard):
            self.assert_changes_nothing(run, 2, 'copy_unproven')

    def test_no_tenant_is_told_it_has_no_copy_beside_decrypted_files_nobody_can_place(self):
        self.worked_on.append('liwan_new')
        for remains in (f'.restore-copy-{"2" * 16}-abc', f'restore-copy-{"2" * 16}.json'):
            path = self.state / remains
            if remains.endswith('.json'):
                path.write_text('{}', encoding='utf-8')
            else:
                path.mkdir(mode=0o700)
            for registry in ({}, {'unbound': (TENANT,)}, {'databases': {TENANT: 'liwan_new'}}):
                with self.subTest(remains=remains, registry=registry):
                    self.publish(**registry)
                    self.assert_changes_nothing(self.run_discard, 2, 'copy_unproven', message=f'liwan_copy_{"2" * 16}')
                    copy = self.run_status()
                    self.assertEqual((copy['tenant'], copy['copy'], copy['state']), (None, f'liwan_copy_{"2" * 16}', 'unproven'))
            path.unlink() if path.is_file() else path.rmdir()
        self.another_tenants_copy()  # a readable state says whose these are
        self.assertEqual(self.assert_changes_nothing(self.run_discard, 0)['status'], 'no_copy')
        self.assertEqual(self.run_status()['state'], 'none')

    def test_the_state_stays_while_a_work_directory_does(self):
        self.assertEqual(self.run_killed('unpack', 'after', self.run_prepare), -signal.SIGKILL)
        self.record_path.unlink()
        with mock.patch.object(workspace_copy, 'remove_work_directories', side_effect=BackupError('cannot remove the stale work directory')):
            code, record, _stderr = self.run_discard()
        self.assertEqual((code, record['status'], record['not_removed']), (3, 'failed', ['work_directory']))
        self.assertEqual((self.copy().read_state().status, self.run_status()['state']), ('preparing', 'preparing'))
        self.record_path.unlink()
        self.assertEqual(self.run_discard()[0], 0)
        self.assert_no_copy()

    # -- a full disk ---------------------------------------------------------------------------------------------------------

    def test_a_disk_that_is_full_when_the_copy_is_marked_leaves_no_copy(self):
        for status in ('preparing', 'ready'):
            with self.subTest(status=status), self.refuse_writes(errno.ENOSPC, self.names.state_path(self.state), when=lambda payload, status=status: payload['status'] in (status, 'removing')):
                code, record, _stderr = self.run_prepare()
                self.assertEqual((code, record['failure'], record['rollback_incomplete']), (3, {'stage': 'restore', 'reason': 'OSError'}, []))
                self.assert_no_copy()
                self.record_path.unlink()

    def test_a_full_disk_does_not_stop_a_discard(self):
        state = self.names.state_path(self.state)
        for paths, when in (((state,), lambda payload: True), ((state, self.record_path), lambda payload: payload['status'] in ('started', 'removing'))):
            with self.subTest(paths=paths):
                self.make_copy()
                with self.refuse_writes(errno.ENOSPC, *paths, when=when):
                    code, record, _stderr = self.run_discard()
                self.assertEqual((code, record['status'], record['not_removed']), (0, 'discarded', []))
                self.assertEqual(json.loads(self.record_path.read_text(encoding='utf-8')), record)
                self.assert_no_copy()
                self.record_path.unlink()

    def test_a_discard_that_cannot_start_names_what_is_there(self):
        self.make_copy()
        with self.refuse_writes(errno.EACCES, self.names.state_path(self.state)):
            code, record, stderr = self.run_discard()
        self.assertEqual((code, record['status'], record['not_removed']), (3, 'failed', ['database', 'filestore']))
        self.assertIn('still there: database, filestore', stderr)
        self.assertTrue(self.cluster.exists(self.names.database))
        self.record_path.unlink()
        with self.refuse_writes(errno.EACCES, self.record_path):
            self.assert_changes_nothing(self.run_discard, 2, message='cannot write the record')

    def test_a_discard_killed_after_the_drop_on_a_full_disk_leaves_no_finished_copy(self):
        for finish in (self.run_discard, self.run_prepare):
            with self.subTest(finish=finish.__name__):
                self.make_copy()
                with self.refuse_writes(errno.ENOSPC, self.names.state_path(self.state)):
                    self.assertEqual(self.run_killed('drop', 'after', self.run_discard), -signal.SIGKILL)
                self.record_path.unlink()
                self.assertEqual((self.copy().read_state().status, self.run_status()['state']), ('ready', 'removing'))
                self.assertEqual(finish()[0], 0)
                self.record_path.unlink()
                self.run_discard()
                self.assert_no_copy()
                self.record_path.unlink(missing_ok=True)

    # -- who is kept out -----------------------------------------------------------------------------------------------------

    def test_no_release_starts_beside_a_run_whatever_the_registry_says_of_its_tenant(self):
        self.assertEqual(RELEASE_DATABASE, release.CONTROL_DB)
        seen = []

        def release_starts():
            """What `release.take_hold` asks for: every tenant of the `--list` output, and the control database."""
            listed = [row['database'] for row in json.loads(subprocess.run(
                ['node', str(REGISTRY_RESOLVER), '--list', str(self.registry_path)], capture_output=True, text=True, check=True).stdout)]
            hold = ReleaseHold(lock_directory())
            seen.append((LIVE in listed, hold.acquire([*listed, release.CONTROL_DB], wait_seconds=0)))
            hold.release()
            with database_lock(release.CONTROL_DB):  # its captures go on
                pass

        for registry in ({'retired': (TENANT,)}, {'unbound': (TENANT,)}):
            with self.subTest(registry=registry):
                self.publish()
                self.host.before = {'create': release_starts}
                self.make_copy()
                self.assertEqual(seen, [(True, [LIVE, RELEASE_DATABASE])])
                self.publish(**registry)
                self.host.before = {'drop': release_starts}
                self.assertEqual(self.run_discard()[0], 0)
                self.assertEqual(seen.pop(), (False, [RELEASE_DATABASE]))
                self.record_path.unlink()
                seen.clear()

    def test_a_release_that_does_not_hold_the_tenant_still_keeps_a_run_out(self):
        self.make_copy()
        self.publish(retired=(TENANT,))
        hold = ReleaseHold(lock_directory())
        self.addCleanup(hold.release)
        self.assertEqual(hold.acquire([release.CONTROL_DB], wait_seconds=0), [])
        self.assert_changes_nothing(self.run_discard, 75, message='held by a release')
        self.publish()
        self.assert_changes_nothing(self.run_prepare, 75, message='held by a release')

    def second_tenant(self) -> None:
        """Another live tenant with a backup of its own."""
        self.worked_on.append(OTHER)
        self.cluster.sql('postgres', f'CREATE DATABASE {OTHER} TEMPLATE {LIVE}')
        self.addCleanup(self.drop_copy, OTHER)
        self.addCleanup(self.drop_copy, CopyNames(OTHER).database)
        self.capture(self.store, CAPTURED_AT, tenant=OTHER_TENANT, database=OTHER)

    def assert_the_second_tenant_is_kept_out(self, kept_out: bool) -> None:
        """A `prepare` for the second tenant is refused, naming the first one's copy and changing nothing, or it would go on."""
        def run(*extra: str):
            return self.run_prepare('--record', str(self.root / 'records' / 'second.json'), *extra, tenant=OTHER_TENANT)

        if kept_out:
            for extra in ((), ('--dry-run',)):
                self.assert_changes_nothing(lambda extra=extra: run(*extra), 75, 'restore_in_progress', message=self.names.database)
        else:
            self.assertEqual(run('--dry-run')[0], 0)

    def test_what_a_run_killed_at_any_step_left_running_keeps_another_tenant_out_until_the_discard(self):
        self.second_tenant()
        for stage in ('inspect-modules', *BUILD_STAGES):
            for when in ('before', 'after'):
                with self.subTest(stage=stage, when=when):
                    self.assertEqual(self.run_killed(stage, when, self.run_prepare), -signal.SIGKILL)
                    self.host.before, self.host.after = {}, {}
                    self.assert_the_second_tenant_is_kept_out(True)
                    self.record_path.unlink(missing_ok=True)
                    self.assertEqual(self.run_discard()[0], 0)
                    self.record_path.unlink()
                    self.assert_the_second_tenant_is_kept_out(False)

    def test_a_client_that_outlives_its_run_before_any_container_exists_keeps_every_tenant_out(self):
        self.second_tenant()
        for stage in ('inspect-modules', 'create', 'unpack'):
            with self.subTest(stage=stage):
                orphan = self.run_orphaned(stage, self.run_prepare)
                self.assert_the_second_tenant_is_kept_out(True)
                self.assertNotEqual(self.run_status()['state'], 'none')
                again = ('--record', str(self.root / 'records' / 'again.json'))
                for extra in (again, (*again, '--dry-run')):
                    self.assert_changes_nothing(lambda extra=extra: self.run_prepare(*extra), 75, 'restore_in_progress', message='an earlier prepare or upgrade')
                self.end(orphan)
                self.wait_until_ended(orphan)
                self.assert_the_second_tenant_is_kept_out(False)
                self.assertEqual(self.run_prepare(*again, '--dry-run')[0], 0)
                self.record_path.unlink(missing_ok=True)
                self.assertEqual(self.run_discard()[0], 0)
                self.record_path.unlink()

    def test_a_container_of_another_copy_keeps_a_prepare_out_unless_it_is_proven_finished(self):
        services = self.host.containers()
        other = CopyNames(OTHER)
        for mark, state, kept_out in (*((other.container_mark, state, True) for state in ('created', 'running', 'paused', 'restarting', 'removing', 'a new state')),
                                      ('-restore-something-', 'running', False), *((other.container_mark, state, False) for state in ('exited', 'dead')),
                                      ('-restore-status-', 'running', False), (self.names.container_mark, 'running', False)):
            with self.subTest(mark=mark, state=state):
                self.host.save_containers([*services, [f'{PROJECT}{mark}0a1b2c3d-unpack', 'db', state]])
                if kept_out:
                    self.assert_changes_nothing(self.run_prepare, 75, 'restore_in_progress', message=f'liwan_copy_{mark.split("-")[2]}')
                    self.assertEqual(self.run_discard('--dry-run')[0], 0)
                else:
                    self.assertEqual(self.run_prepare('--dry-run')[0], 0)
        self.host.save_containers([row for row in services if row[1] != 'db'])
        self.assert_changes_nothing(self.run_prepare, 2, message='incomplete_list')
        self.host.save_containers(services)

    def test_the_restore_services_of_the_stack_are_no_helper_of_another_copy(self):
        """A restore from the console leaves both running, and only an operator ends them."""
        services = self.host.containers()
        restoring = [*services, *([f'{PROJECT}-{service}-1', service, 'running'] for service in ('restore-db', 'restore-odoo'))]
        self.host.save_containers([*restoring, [f'{PROJECT}{CopyNames(OTHER).container_mark}0a1b2c3d-unpack', 'db', 'running']])
        self.assert_changes_nothing(self.run_prepare, 75, 'restore_in_progress', message=CopyNames(OTHER).database)
        self.host.save_containers(restoring)
        self.assertEqual(self.run_prepare()[0], 0)
        self.record_path.unlink()
        self.assertEqual(self.run_discard()[0], 0)
        self.assertEqual(self.host.containers(), restoring)
        self.host.save_containers(services)

    def test_a_server_process_that_works_in_another_copy_keeps_a_prepare_out(self):
        self.another_tenants_copy()
        copy = CopyNames(OTHER).database
        busy = f"SELECT count(*) FROM pg_stat_activity WHERE datname = '{copy}' AND state = "
        session = subprocess.Popen([*self.cluster.argv, '-X', '-q', '-At', '-d', copy], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, text=True)
        self.addCleanup(session.communicate)
        session.stdin.write('BEGIN; SELECT 1;\n')
        session.stdin.flush()
        self.wait_for(busy + "'idle in transaction'", '1')
        self.assertEqual(self.run_prepare('--dry-run')[0], 0)
        session.stdin.write('SELECT pg_sleep(60);\n')
        session.stdin.flush()
        self.wait_for(busy + "'active'", '1')
        self.assert_changes_nothing(self.run_prepare, 75, 'restore_in_progress', message=copy)
        self.cluster.sql('postgres', f"SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '{copy}'")
        self.wait_for(busy + "'active'", '0')
        self.assertEqual(self.run_prepare('--dry-run')[0], 0)

    def test_a_server_process_that_still_makes_another_copy_keeps_a_prepare_out(self):
        copy = CopyNames(OTHER).database
        self.addCleanup(self.drop_copy, copy)
        blocker = subprocess.Popen([*self.cluster.argv, '-X', '-q', '-At', '-d', 'postgres'], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.addCleanup(blocker.communicate)
        blocker.stdin.write('BEGIN; LOCK TABLE pg_database IN SHARE MODE; SELECT 1;\n')
        blocker.stdin.flush()
        self.assertEqual(blocker.stdout.readline().strip(), '1')
        client = subprocess.Popen([*self.cluster.argv, '-X', '-d', 'postgres', '-c', f'CREATE DATABASE "{copy}" IS_TEMPLATE true'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.wait_for("SELECT count(*) FROM pg_stat_activity WHERE state = 'active' AND query LIKE 'CREATE DATABASE \"liwan_copy%'", '1')
        client.kill()  # the server goes on without it
        client.wait()
        self.assert_changes_nothing(self.run_prepare, 75, 'restore_in_progress', message=copy)
        blocker.stdin.write('ROLLBACK;\n')
        blocker.stdin.flush()
        self.wait_for("SELECT count(*) FROM pg_stat_activity WHERE state = 'active' AND query LIKE 'CREATE DATABASE \"liwan_copy%'", '0')
        self.assertEqual(self.run_prepare('--dry-run')[0], 0)

    def test_an_answer_about_the_server_processes_that_cannot_be_read_refuses(self):
        execute = self.host.execute
        for answer in ('', '[', '{}', '[1]'):
            def lying(argv, stage, kwargs, answer=answer):
                return subprocess.CompletedProcess(argv, 0, answer, '') if stage == 'writer-check' else execute(argv, stage, kwargs)

            with self.subTest(answer=answer), mock.patch.object(self.host, 'execute', lying):
                self.assert_changes_nothing(self.run_prepare, 2, message='writer-check failed')

    def test_two_tenants_are_never_prepared_at_once_and_a_discard_goes_on(self):
        self.second_tenant()
        second = ('--record', str(self.root / 'records' / 'second.json'))
        seen = []

        def others():
            commands, state = len(self.host.commands()), sorted(self.state.iterdir())
            seen.append((self.run_prepare(*second, tenant=OTHER_TENANT), len(self.host.commands()) - commands, sorted(self.state.iterdir()) == state,
                         Path(second[1]).exists()))
            seen.append(self.run_discard(*second, tenant=OTHER_TENANT)[1]['status'])

        self.host.before['create'] = others
        self.make_copy()
        ((code, answer, stderr), commands, state_kept, recorded), discarded = seen
        self.assertEqual((code, answer, commands, state_kept, recorded), (75, {'status': 'refused', 'reason': 'restore_in_progress'}, 0, True, False))
        self.assertIn('another prepare or upgrade is running on this host', stderr)
        self.assertEqual(discarded, 'no_copy')
        self.host.before = {}
        self.assertEqual(self.run_prepare(*second, tenant=OTHER_TENANT)[0], 0)
        self.assertEqual({copy['tenant'] for copy in self.run_status(None)}, {TENANT, OTHER_TENANT})

    def release_records(self, **records: dict | str) -> None:
        """The served release of this host, with these records beside it in the state of its one pool."""
        self.serve()
        for name, record in records.items():
            (self.pool / 'state' / f'{name}.json').write_text(record if isinstance(record, str) else json.dumps(record), encoding='utf-8')

    def test_a_release_that_is_unfinished_or_halted_keeps_a_prepare_out_and_no_discard(self):
        run = {'commit': 'c' * 40, 'ref': 'main', 'phase': 'upgrading', 'updatedAt': NOW.isoformat()}
        halted = {'commit': 'c' * 40, 'phase': 'upgrading', 'reason': 'upgrade_failed', 'at': NOW.isoformat()}
        for records, said in (({'run': run}, 'staging (default: unfinished in phase upgrading)'), ({'halted': halted}, 'halted, upgrade_failed'),
                              ({'run': run, 'halted': halted}, 'halted, upgrade_failed')):
            with self.subTest(records=sorted(records)):
                self.release_records(**records)
                self.assert_changes_nothing(self.run_prepare, 75, 'release_in_progress', message=said)
                self.assert_changes_nothing(lambda: self.run_prepare('--dry-run'), 75, 'release_in_progress')
        self.release_records()
        self.make_copy()
        self.release_records(run=run)
        self.assertEqual(self.run_discard()[0], 0)

    def test_a_release_record_that_says_nothing_is_still_a_record(self):
        for records, name in (({'run': 'null'}, 'run'), ({'halted': '{}'}, 'halted')):
            with self.subTest(records=records):
                self.release_records(**records)
                self.assert_changes_nothing(self.run_prepare, 75, 'release_in_progress', message=f'a {name} record that says nothing')
        for name in ('run', 'halted'):
            with self.subTest(link=name):
                self.release_records(**{name: '{}'})
                (path,) = self.release_paths.state_root.rglob(f'{name}.json')
                path.unlink()
                path.symlink_to(self.root / 'nowhere')
                self.assert_changes_nothing(self.run_prepare, 2, message='cannot be read: state_file_unreadable')

    def test_a_release_whose_state_cannot_be_read_keeps_a_prepare_out(self):
        for text in ('{', ''):
            self.release_records(run=text)
            self.assert_changes_nothing(self.run_prepare, 2, message='cannot be read: JSONDecodeError')
        self.release_records()
        (self.release_paths.config_root / 'staging.env').chmod(0o644)
        self.assert_changes_nothing(self.run_prepare, 2, message='cannot be read: config_not_private')

    def test_a_status_beside_a_run_uses_containers_no_removal_matches(self):
        self.make_copy()
        names = []
        run = self.host.compose_run

        def beside(argv, kwargs):
            names.append(argv[argv.index('--name') + 1])
            return run(argv, kwargs)

        with mock.patch.object(self.host, 'compose_run', beside):
            self.run_status()
            self.run_status(None)
        self.assertTrue(names)
        self.assertEqual({name for name in names if not name.startswith(f'{PROJECT}-restore-status-')}, set())
        looking = [[name, '', 'running'] for name in names]
        self.host.save_containers([*self.host.containers(), *looking])
        self.assertEqual(self.run_discard()[1]['found']['containers'], 0)
        self.assertEqual([row for row in self.host.containers() if not row[1]], looking)
        self.record_path.unlink()
        self.assertEqual(self.assert_changes_nothing(self.run_discard, 0)['status'], 'no_copy')

    # -- what is somebody else's ---------------------------------------------------------------------------------------------

    def test_the_filestore_of_a_database_that_is_not_dropped_stays(self):
        self.assertEqual(self.run_killed('create', 'before', self.run_prepare), -signal.SIGKILL)
        self.record_path.unlink()
        self.cluster.sql('postgres', f'CREATE DATABASE {self.names.database}')  # open and no template: the drop refuses it
        self.addCleanup(self.host.log.write_text, '')  # the listing shows this database, as it must
        theirs = self.host.filestore / self.names.database
        theirs.mkdir()
        self.assertEqual(self.run_prepare()[0], 2)
        code, record, _stderr = self.run_discard()
        self.assertEqual((code, record['not_removed']), (3, ['database', 'filestore']))
        self.assertTrue(theirs.is_dir() and self.cluster.exists(self.names.database))
        self.assertNotIn('remove-files', self.host.stages())

    def test_a_filestore_beside_a_database_somebody_else_made_meanwhile_stays(self):
        theirs = self.host.filestore / self.names.database

        def made_meanwhile():
            self.cluster.sql('postgres', f'CREATE DATABASE {self.names.database} IS_TEMPLATE true')
            theirs.mkdir()

        self.host.before['create'] = made_meanwhile
        code, record, _stderr = self.run_prepare()
        self.assertEqual((code, record['rollback_incomplete']), (3, ['database_unproven']))
        self.assertTrue(theirs.is_dir())

    def test_a_copy_of_another_tenant_on_the_same_database_name_is_refused(self):
        self.make_copy()
        self.publish(databases={'newco': LIVE}, unbound=(TENANT,))
        self.assert_changes_nothing(lambda: self.run_discard(tenant='newco'), 2, 'copy_of_another_tenant')
        copy = self.run_status('newco')
        self.assertEqual((copy['tenant'], copy['tenant_state'], copy['orphan'], copy['state']), (TENANT, 'unbound', True, 'ready'))
        with self.assertRaises(CopyOfAnotherTenantError):
            WorkspaceCopy(self.names, Stack(self.runtime, self.host, container_mark=self.names.container_mark), tenant='newco').read_state()
        self.assertEqual(self.run_discard()[0], 0)
        self.assert_no_copy()

    def test_a_record_among_the_files_of_the_stack_is_refused(self):
        lock_directory()
        (self.state / 'classifications').mkdir()
        (self.root / 'link').symlink_to(self.state)
        state_name = self.names.state_path(self.state).name
        for path in (self.state / state_name, self.state / f'.{state_name}.tmp', self.state / 'classifications' / 'new.json', self.root / 'link' / state_name,
                     self.root / 'records' / '..' / 'state' / state_name, self.root / 'locks' / f'{OTHER}.hold'):
            for run in (self.run_prepare, self.run_discard):
                with self.subTest(path=path, run=run.__name__):
                    self.assert_changes_nothing(lambda run=run, path=path: run('--record', str(path)), 2, message='--record must not be in')

    def test_a_signal_does_not_cut_a_removal_short(self):
        self.make_copy()
        self.host.after['drop'] = lambda: os.kill(os.getpid(), signal.SIGTERM)
        self.assertEqual(self.run_discard()[0], 0)
        self.assert_no_copy()

    def test_what_could_not_be_removed_is_named_and_the_next_discard_removes_it(self):
        self.make_copy()
        self.host.fail = {'drop': ('before', 1, 'password=hunter2')}
        code, record, stderr = self.run_discard()
        self.assertEqual((code, record['status'], record['not_removed'], record['failure']),
                         (3, 'failed', ['database', 'filestore'], {'stage': discard.REMOVE, 'reason': 'incomplete'}))
        self.assertIn('still there: database, filestore; run discard --copy again', stderr)
        self.assertNotIn('hunter2', stderr + self.record_path.read_text(encoding='utf-8'))
        self.record_path.unlink()
        self.host.fail = {}
        self.assertEqual(self.run_discard()[0], 0)
        self.assert_no_copy()


class BucketCommandCase(CommandCase):
    external = EXTERNAL_KEYS

    def environment(self) -> dict[str, str]:
        config = self.root / 'tenant-storage.json'
        config.write_text(json.dumps({'schema_version': 1, 'tenants': {
            TENANT: {'database': LIVE, 'source': location(BUCKET_NAME), 'original': location(BUCKET_NAME)}}}), encoding='utf-8')
        config.chmod(0o600)
        return {**super().environment(), tenant_storage.CONFIG_ENV: str(config)}


class TestCommandsWithABucket(BucketCommandCase):
    def test_prepare_reads_the_bucket_of_the_trusted_binding_and_a_discard_never_touches_it(self):
        record = self.make_copy()
        self.assertEqual(record['counts']['external_objects'], 2)
        reads = len(self.requests)
        self.assertEqual(self.run_discard()[0], 0)
        self.assert_no_copy()
        self.assertEqual((len(self.requests), {method for method, _path in self.requests} <= {'GET', 'HEAD'}), (reads, True))


if __name__ == '__main__':
    unittest.main()
