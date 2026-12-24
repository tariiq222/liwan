# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""What the restore of one workspace beside its live database stands on: its locks, its containers and its copy database.

The scripts that create and drop the copy run through ``/bin/sh`` against a throwaway PostgreSQL server, and after each of
their statements the listing the shared Odoo uses (``odoo-addons/liwan_shared_dbselect``) is asked, as the role it uses,
whether it sees the copy. Compose is faked, so nothing here starts a container.
"""
from __future__ import annotations

import importlib.util
import shlex
import signal
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from contextlib import suppress
from pathlib import Path

from deploy import test_backup
from deploy.backup import tenant_restore
from deploy.backup.errors import (
    BackupError,
    BackupHeldError,
    NamedRefusalError,
    RestoreBusyError,
)
from deploy.backup.lock import (
    ReleaseHold,
    database_lock,
    lock_directory,
    restore_lock,
    shared_hold,
)
from deploy.release.tenant_postgres import (
    ODOO_RUNTIME_ROLE,
    tenant_isolation_statements,
)
from deploy.restore.stack import DB_SERVICE, RestoreStageError, RuntimeConfig, Stack
from tools.shared_saas_lifecycle.test_runtime_role_postgres import cluster_environment
from tools.shared_saas_lifecycle.test_tenant_drop_effect import (
    POSTGRES,
    POSTGRES_AVAILABLE,
    PostgresCluster,
)

REPO = Path(__file__).resolve().parents[1]
DATABASE = 'customerdb'
PROJECT = 'liwan-shared-test'


def shared_dbselect():
    """The server-wide module of the shared Odoo, by path: it imports Odoo only inside the server."""
    spec = importlib.util.spec_from_file_location('liwan_shared_dbselect_prepare', REPO / 'odoo-addons/liwan_shared_dbselect/__init__.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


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
        cls.cluster = PostgresCluster()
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


if __name__ == '__main__':
    unittest.main()
