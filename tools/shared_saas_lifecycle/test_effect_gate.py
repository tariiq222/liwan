"""Tests for the effect gate: refusals, trust rule, config injection, relay, deletion switch and kill escalation."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import select
import socket
import stat
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from pathlib import Path

from tools.shared_saas_lifecycle import deletion_ledger as ledger
from tools.shared_saas_lifecycle import effect_gate as gate
from tools.shared_saas_lifecycle import effect_schema as schema

FAKE_EFFECT = textwrap.dedent('''
    import hashlib, json, os, signal, sys, time
    mode = sys.argv[1]
    line = sys.stdin.readline()
    request = json.loads(line)
    def say(value):
        print(json.dumps(value), flush=True)
    if mode == 'echo':
        say({'request': request})
        say({'permit': 'stage'})
        say({'got': json.loads(sys.stdin.readline())})
        sys.exit(3)
    if mode == 'touch':
        open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'started'), 'a').close()
        say({'request': request})
    if mode == 'measure':
        request.pop('config', None)
        say({'size': len(line), 'request': hashlib.sha256(json.dumps(request, sort_keys=True).encode()).hexdigest()})
    if mode == 'env':
        say({'env': dict(os.environ)})
    if mode == 'ignoreterm':
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        say({'ready': os.getpid()})
        time.sleep(60)
    if mode == 'termexit':
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
        say({'ready': os.getpid()})
        time.sleep(60)
    if mode == 'chatter':
        say({'ready': os.getpid()})
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        while True:
            say({'tick': 1})
            time.sleep(0.05)
    if mode == 'partial':
        sys.stdout.write('{"tail": 1}')
        sys.stdout.flush()
''')


def stat_of(mode, uid):
    return os.stat_result((mode, 0, 0, 1, uid, 0, 0, 0, 0, 0))


class GateCase(unittest.TestCase):
    def setUp(self):
        self.root = Path(os.path.realpath(tempfile.mkdtemp()))
        self.addCleanup(lambda: __import__('shutil').rmtree(self.root, ignore_errors=True))
        self.euid = os.geteuid()
        self.now = 1_800_000_000  # the gate's clock in tests: a test moves it by changing this
        os.chmod(self.root, 0o755)
        self.script = self.root / 'fake_effect.py'
        self.script.write_text(FAKE_EFFECT)
        self.compose = self.write('shared.compose.json', '{}')
        self.envfile = self.write('shared.env', '')
        self.state = self.root / 'state'
        self.state.mkdir(mode=0o755)
        os.chmod(self.state, 0o755)
        self.config = {'schemaVersion': 1, 'projectName': 'liwan-shared-x', 'composeFile': str(self.compose),
                       'envFile': str(self.envfile), 'stateDir': str(self.state), 'domainSuffix': 'x.test'}
        self.config_file = self.write('shared-runtime.json', json.dumps(self.config))
        self.env = {gate.CONFIG_ENV: str(self.config_file), 'PATH': '/usr/bin:/bin'}
        self.effects = {name: name for name in ('echo', 'env', 'ignoreterm', 'termexit', 'partial', 'chatter', 'tenant_drop_effect')}

    def write(self, name, text):
        path = self.root / name
        path.write_text(text)
        os.chmod(path, 0o644)
        return path

    def lstat(self, path):
        """Real stat below the temp root; directories above it count as root-owned and closed."""
        if path == '/' or str(self.root).startswith(path.rstrip('/') + '/'):
            return stat_of(stat.S_IFDIR | 0o755, 0)
        return os.lstat(path)

    def argv(self, module):
        return [sys.executable, str(self.script), module]

    def arm(self, hours_ago=80, **over):
        """The tenant's entry in the deletion ledger, written the way the gate's own account writes it (the default is matured)."""
        entry = {'requestId': UUID_A, 'controlTenantId': UUID_C, 'tenantId': 'acme', 'database': 'liwan_acme', 'offsitePrefix': 'acme', **over}
        (self.state / ledger.LEDGER_DIRECTORY).mkdir(mode=0o700, exist_ok=True)
        ledger.write(str(self.state), ledger.new_entry(entry, self.now - hours_ago * 3600))
        return entry

    def connect(self, head, request, env=None, grace=0.3, stop=None, **kwargs):
        """Runs one gate connection in a thread; returns an object to talk to it."""
        return Connection(self, head, request, self.env if env is None else env, grace, stop, kwargs)

    def converse(self, head, request, **kwargs):
        # The input stays open: stdin EOF is the peer hanging up.
        return self.connect(head, request, **kwargs).finish()


class Connection:
    def __init__(self, case, head, request, env, grace, stop, kwargs):
        self.case = case
        self.in_r, self.in_w = os.pipe()
        self.out_r, self.out_w = os.pipe()
        self.stop = stop or threading.Event()
        self.result = []
        self.buffer = b''
        self.thread = threading.Thread(target=lambda: self.result.append(gate.run(
            self.in_r, self.out_w, env, stop=self.stop, effects=case.effects, grace=grace,
            head_timeout=2, silence=kwargs.get('silence', gate.SILENCE_LIMIT), euid=kwargs.get('euid', case.euid), argv=kwargs.get('argv', case.argv), lstat=kwargs.get('lstat', case.lstat), clock=kwargs.get('clock', lambda: case.now), validator=kwargs.get('validator', lambda _effect, request: request), scope=kwargs.get('scope', gate.LOCAL_SCOPE))))
        self.thread.start()
        if head is not None:
            os.write(self.in_w, head if isinstance(head, bytes) else (json.dumps(head) + '\n').encode())
        if request is not None:
            os.write(self.in_w, request if isinstance(request, bytes) else (json.dumps(request) + '\n').encode())

    def read_line(self, timeout=5):
        deadline = time.monotonic() + timeout
        while b'\n' not in self.buffer:
            if not select.select([self.out_r], [], [], max(0, deadline - time.monotonic()))[0]:
                raise AssertionError('no output line')
            chunk = os.read(self.out_r, 65536)
            if not chunk:
                raise AssertionError('output closed')
            self.buffer += chunk
        line, self.buffer = self.buffer.split(b'\n', 1)
        return json.loads(line)

    def send(self, value):
        os.write(self.in_w, (json.dumps(value) + '\n').encode())

    def feed(self, data):
        """Writes more than a pipe holds without blocking the test: a gate that refuses early leaves the rest unread."""
        def write():
            view = memoryview(data)
            try:
                while view:
                    view = view[os.write(self.in_w, view):]
            except OSError:
                pass  # `finish` closed the pipe the gate stopped reading
        threading.Thread(target=write, daemon=True).start()

    def close_input(self):
        if self.in_w is not None:
            os.close(self.in_w)
            self.in_w = None

    def finish(self):
        """Joins the gate and returns (all output lines, exit code of run)."""
        self.thread.join(10)
        assert not self.thread.is_alive(), 'gate did not finish'
        os.close(self.out_w)
        data = self.buffer
        while self.out_r is not None:
            chunk = os.read(self.out_r, 65536)
            if not chunk:
                break
            data += chunk
        if self.out_r is not None:
            os.close(self.out_r)
        os.close(self.in_r)
        if self.in_w is not None:
            os.close(self.in_w)
        return [json.loads(line) for line in data.splitlines()], self.result[0]


class RefusalTests(GateCase):
    def refused(self, head, request, code, **kwargs):
        lines, status = self.converse(head, request, **kwargs)
        self.assertEqual(lines, [{'error_code': code}, {'exit': 2}])
        self.assertEqual(status, 2)

    def test_unknown_effect_and_bad_head(self):
        self.refused({'effect': 'rm'}, {}, 'effect_unknown')
        self.refused({'effect': 'echo', 'x': 1}, {}, 'request_invalid')
        self.refused({'effect': ['echo']}, {}, 'request_invalid')
        self.refused(b'not json\n', {}, 'request_invalid')

    def test_missing_or_bad_request(self):
        self.refused({'effect': 'echo'}, None, 'request_invalid')
        self.refused({'effect': 'echo'}, b'[1]\n', 'request_invalid')
        self.refused({'effect': 'echo'}, b'{broken\n', 'request_invalid')

    def test_oversize_request(self):
        big = b'{"a":"' + b'x' * gate.MAX_REQUEST + b'"}\n'
        self.refused({'effect': 'echo'}, big, 'request_invalid')

    def test_request_at_the_limit_is_accepted(self):
        pad = gate.MAX_REQUEST - len(b'{"a":""}')
        lines, status = self.converse({'effect': 'partial'}, b'{"a":"' + b'x' * pad + b'"}\n', grace=0.1)
        self.assertNotEqual(lines[0].get('error_code'), 'request_invalid')

    def test_request_with_config_is_refused_without_echo(self):
        lines, _ = self.converse({'effect': 'echo'}, {'config': {'composeFile': '/evil'}, 'secret': 'S3CRET'})
        self.assertEqual(lines, [{'error_code': 'config_forbidden'}, {'exit': 2}])
        self.assertNotIn('S3CRET', json.dumps(lines))

    def test_runtime_unconfigured_and_invalid(self):
        self.refused({'effect': 'echo'}, {}, 'runtime_unconfigured', env={})
        self.config_file.write_text('[1]')
        self.refused({'effect': 'echo'}, {}, 'runtime_invalid')
        self.config_file.write_text(json.dumps({'composeFile': 1}))
        self.refused({'effect': 'echo'}, {}, 'runtime_invalid')
        self.config_file.write_text('{broken')
        self.refused({'effect': 'echo'}, {}, 'runtime_invalid')

    def test_untrusted_files_and_directories(self):
        os.chmod(self.config_file, 0o664)
        self.refused({'effect': 'echo'}, {}, 'runtime_untrusted')
        os.chmod(self.config_file, 0o644)
        os.chmod(self.compose, 0o646)
        self.refused({'effect': 'echo'}, {}, 'runtime_untrusted')
        os.chmod(self.compose, 0o644)
        os.chmod(self.envfile, 0o660)
        self.refused({'effect': 'echo'}, {}, 'runtime_untrusted')
        os.chmod(self.envfile, 0o644)
        os.chmod(self.root, 0o775)  # an ancestor of every path
        self.refused({'effect': 'echo'}, {}, 'runtime_untrusted')

    def test_untrusted_owner_and_missing_file_and_symlink(self):
        self.refused({'effect': 'echo'}, {}, 'runtime_untrusted', euid=self.euid + 1)  # files owned by another account
        link = self.root / 'link.json'
        link.symlink_to(self.config_file)
        self.refused({'effect': 'echo'}, {}, 'runtime_untrusted', env={gate.CONFIG_ENV: str(link)})
        self.refused({'effect': 'echo'}, {}, 'runtime_untrusted', env={gate.CONFIG_ENV: str(self.root / 'absent.json')})
        self.refused({'effect': 'echo'}, {}, 'runtime_untrusted', env={gate.CONFIG_ENV: 'relative.json'})

    def test_refusal_never_echoes_environment(self):
        env = dict(self.env, SECRET_TOKEN='S3CRET')
        lines, _ = self.converse({'effect': 'echo'}, {}, env=env, euid=self.euid + 1)
        self.assertNotIn('S3CRET', json.dumps(lines))

    def test_effect_start_failure(self):
        self.argv = lambda module: ['/nonexistent/python']
        self.refused({'effect': 'echo'}, {}, 'effect_start_failed')


class TrustRuleTests(unittest.TestCase):
    """The root-or-euid ownership branch, with injected stat results."""

    def fs(self, entries):
        def lstat(path):
            if path in entries:
                return stat_of(*entries[path])
            raise FileNotFoundError(path)
        return lstat

    DIR = stat.S_IFDIR | 0o755
    FILE = stat.S_IFREG | 0o640

    def test_root_and_euid_owners_pass(self):
        base = {'/': (self.DIR, 0), '/srv': (self.DIR, 0), '/srv/c': (self.DIR, 700), '/srv/c/f.json': (self.FILE, 700)}
        gate.check_file('/srv/c/f.json', 700, self.fs(base))
        base['/srv/c/f.json'] = (self.FILE, 0)
        gate.check_file('/srv/c/f.json', 700, self.fs(base))

    def test_other_owner_fails_for_file_and_ancestor(self):
        base = {'/': (self.DIR, 0), '/srv': (self.DIR, 0), '/srv/c': (self.DIR, 700), '/srv/c/f.json': (self.FILE, 700)}
        for path, entry in (('/srv/c/f.json', (self.FILE, 999)), ('/srv/c', (self.DIR, 999)), ('/srv', (self.DIR, 999))):
            broken = dict(base, **{path: entry})
            with self.assertRaises(gate.Refusal) as caught:
                gate.check_file('/srv/c/f.json', 700, self.fs(broken))
            self.assertEqual(caught.exception.code, 'runtime_untrusted')

    def test_state_dir_group_writable_needs_sticky(self):
        chain = {'/': (self.DIR, 0), '/srv': (self.DIR, 0)}
        gate.check_state_dir('/srv/s', 700, self.fs(dict(chain, **{'/srv/s': (stat.S_IFDIR | 0o3770, 0)})))
        for mode in (stat.S_IFDIR | 0o770, stat.S_IFDIR | 0o1777, stat.S_IFDIR | 0o3777):
            with self.assertRaises(gate.Refusal):
                gate.check_state_dir('/srv/s', 700, self.fs(dict(chain, **{'/srv/s': (mode, 0)})))

    def test_effect_subdirectories_must_belong_to_the_gate_account(self):
        chain = {'/': (self.DIR, 0), '/srv': (self.DIR, 0), '/srv/s': (stat.S_IFDIR | 0o3770, 0)}
        gate.check_state_dir('/srv/s', 700, self.fs(chain))  # none created yet
        good = dict(chain, **{'/srv/s/' + name: (self.DIR, 700) for name in gate.EFFECT_STATE_DIRS})
        gate.check_state_dir('/srv/s', 700, self.fs(good))
        for owner in (0, 999):
            bad = dict(good, **{'/srv/s/backups': (self.DIR, owner)})
            with self.assertRaises(gate.Refusal):
                gate.check_state_dir('/srv/s', 700, self.fs(bad))
        # restore-registry and demo-registry: real directories owned by the gate's account, group-writable for the worker (see RestoreRegistryTests)
        gate.check_state_dir('/srv/s', 700, self.fs(dict(good, **{
            '/srv/s/restore-registry': (stat.S_IFDIR | 0o775, 700),
            '/srv/s/demo-registry': (stat.S_IFDIR | 0o775, 700),
        })))

    def test_the_network_scope_trusts_only_the_state_directory_it_uses(self):
        with tempfile.TemporaryDirectory() as directory:
            config = os.path.join(directory, 'runtime.json')
            with open(config, 'w') as handle:
                json.dump({'composeFile': '/srv/c/compose.yml', 'envFile': '/srv/c/stack.env', 'stateDir': '/srv/s'}, handle)
            entries = {'/': (self.DIR, 0), '/srv': (self.DIR, 0), '/srv/c': (self.DIR, 700), '/srv/c/compose.yml': (self.FILE, 700),
                       '/srv/c/stack.env': (self.FILE, 700), '/srv/s': (stat.S_IFDIR | 0o3770, 0),
                       '/srv/s/tenant-telephony': (self.DIR, 700), '/srv/s/offsite-drill': (self.DIR, 700)}
            for name in gate.EFFECT_STATE_DIRS:
                entries.setdefault('/srv/s/' + name, (self.DIR, 700))
            # the files are root-owned here, so the check on the real config path itself is the fake one's
            entries[config] = (self.FILE, 0)
            for part in (directory, os.path.dirname(directory)):
                entries[part] = (self.DIR, 0)
            env = {gate.CONFIG_ENV: config}
            hidden = dict(entries, **{'/srv/s/credentials': (stat.S_IFDIR, 0), '/srv/s/restore-registry': (stat.S_IFDIR, 0),
                                      '/srv/s/demo-registry': (stat.S_IFDIR, 0)})  # inaccessible nodes: root-owned, mode 0
            ancestors = {}
            current = os.path.dirname(config)
            while current != '/':
                ancestors[current] = (self.DIR, 0)
                current = os.path.dirname(current)
            for scope, expected in ((gate.NETWORK_SCOPE, None), (gate.LOCAL_SCOPE, 'runtime_untrusted')):
                with self.subTest(scope=scope):
                    lstat = self.fs(dict(hidden, **ancestors))
                    if expected is None:
                        self.assertEqual('/srv/s', gate.load_config(env, 700, lstat, scope)['stateDir'])
                    else:
                        with self.assertRaises(gate.Refusal) as caught:
                            gate.load_config(env, 700, lstat, scope)
                        self.assertEqual(expected, caught.exception.code)
            # the directories the network instance uses are still held to the rule
            bad = self.fs(dict(hidden, **ancestors, **{'/srv/s/tenant-telephony': (self.DIR, 999)}))
            with self.assertRaises(gate.Refusal):
                gate.load_config(env, 700, bad, gate.NETWORK_SCOPE)

    def test_a_planted_link_or_foreign_owner_on_the_drill_directory_is_refused_in_the_network_scope(self):
        # `offsite-drill` is a ReadWritePaths= of the network unit and systemd follows a link there: the worker can create entries in the
        # state directory, so the gate refuses a link, a file or a directory another account owns, and accepts a missing one.
        good = {'/': (self.DIR, 0), '/srv': (self.DIR, 0), '/srv/s': (stat.S_IFDIR | 0o3770, 0), '/srv/s/tenant-telephony': (self.DIR, 700)}
        gate.check_state_dir('/srv/s', 700, self.fs(good), gate.NETWORK_STATE_DIRS, registry_checked=False)
        gate.check_state_dir('/srv/s', 700, self.fs(dict(good, **{'/srv/s/offsite-drill': (self.DIR, 700)})), gate.NETWORK_STATE_DIRS, registry_checked=False)
        for name, entry in (('a link', (stat.S_IFLNK | 0o777, 700)), ('a file', (self.FILE, 700)), ('a foreign owner', (self.DIR, 999)),
                            ('group-writable', (stat.S_IFDIR | 0o770, 700))):
            with self.subTest(drill=name):
                with self.assertRaises(gate.Refusal) as caught:
                    gate.check_state_dir('/srv/s', 700, self.fs(dict(good, **{'/srv/s/offsite-drill': entry})), gate.NETWORK_STATE_DIRS, registry_checked=False)
                self.assertEqual('runtime_untrusted', caught.exception.code)


class RestoreRegistryTests(unittest.TestCase):
    """restore-registry and demo-registry are bind-mounted into containers; the worker must not be able to swap either for a link."""
    NAMES = ('restore-registry', 'demo-registry')

    def check(self, name, kind, mode, owner):
        chain = {'/': (stat.S_IFDIR, 0), '/srv': (stat.S_IFDIR, 0), '/srv/s': (stat.S_IFDIR | 0o3770, 0),
                 '/srv/s/' + name: (kind | mode, owner)}
        gate.check_state_dir('/srv/s', 700, lambda path: stat_of(*chain[path]) if path in chain else (_ for _ in ()).throw(FileNotFoundError(path)))

    def test_a_real_directory_of_the_gate_account_is_accepted(self):
        for name in self.NAMES:
            with self.subTest(name=name):
                self.check(name, stat.S_IFDIR, 0o775, 700)
                self.check(name, stat.S_IFDIR, 0o770, 700)

    def test_a_symlink_a_file_or_a_directory_the_worker_owns_is_refused(self):
        for name in self.NAMES:
            for kind, owner in ((stat.S_IFLNK, 700), (stat.S_IFREG, 700), (stat.S_IFDIR, 999)):
                with self.subTest(name=name, kind=kind, owner=owner), self.assertRaises(gate.Refusal) as caught:
                    self.check(name, kind, 0o775, owner)
                self.assertEqual('runtime_untrusted', caught.exception.code)

    def test_a_directory_writable_by_other_is_refused(self):
        for name in self.NAMES:
            with self.subTest(name=name), self.assertRaises(gate.Refusal):
                self.check(name, stat.S_IFDIR, 0o777, 700)


class EffectSubdirectoryModeTests(unittest.TestCase):
    DIR = stat.S_IFDIR

    def check(self, name, mode, owner=700):
        chain = {'/': (self.DIR, 0), '/srv': (self.DIR, 0), '/srv/s': (stat.S_IFDIR | 0o3770, 0), '/srv/s/' + name: (stat.S_IFDIR | mode, owner)}
        gate.check_state_dir('/srv/s', 700, lambda path: stat_of(*chain[path]) if path in chain else (_ for _ in ()).throw(FileNotFoundError(path)))

    def test_no_effect_subdirectory_may_be_writable_by_group_or_other(self):
        for name in gate.EFFECT_STATE_DIRS:
            for mode in (0o770, 0o720, 0o702, 0o777, 0o3770):
                with self.subTest(name=name, mode=oct(mode)), self.assertRaises(gate.Refusal) as caught:
                    self.check(name, mode)
                self.assertEqual('runtime_untrusted', caught.exception.code)

    def test_the_backup_lock_directory_must_belong_to_the_gate_account(self):
        # The worker can create entries in the state directory: one made there first is refused here, not trusted for the locks.
        self.assertIn('backup-locks', gate.EFFECT_STATE_DIRS)
        with self.assertRaises(gate.Refusal) as caught:
            self.check('backup-locks', 0o700, owner=701)
        self.assertEqual('runtime_untrusted', caught.exception.code)
        self.check('backup-locks', 0o700)

    def test_the_documented_read_bits_are_accepted(self):
        self.check('backups', 0o750)  # the worker reads manifests and cannot write
        self.check('classifications', 0o755)  # containers read it as another uid
        for name in gate.EFFECT_STATE_DIRS:
            self.check(name, 0o700)

    def test_a_symlink_or_file_in_place_of_a_subdirectory_is_refused(self):
        for kind in (stat.S_IFLNK, stat.S_IFREG):
            chain = {'/': (self.DIR, 0), '/srv': (self.DIR, 0), '/srv/s': (stat.S_IFDIR | 0o3770, 0), '/srv/s/backups': (kind | 0o700, 700)}
            with self.assertRaises(gate.Refusal):
                gate.check_state_dir('/srv/s', 700, lambda path: stat_of(*chain[path]) if path in chain else (_ for _ in ()).throw(FileNotFoundError(path)))


class StateDirectoryTests(GateCase):
    def test_group_writable_state_dir_without_sticky_is_refused(self):
        os.chmod(self.state, 0o775)
        lines, _ = self.converse({'effect': 'echo'}, {})
        self.assertEqual(lines[0], {'error_code': 'runtime_untrusted'})

    def test_sticky_group_writable_state_dir_is_accepted(self):
        os.chmod(self.state, 0o3770)
        conn = self.connect({'effect': 'echo'}, {})
        self.assertIn('request', conn.read_line())
        conn.send({'proceed': True})
        conn.finish()

    def test_effect_subdirectory_of_another_owner_is_refused(self):
        (self.state / 'backups').mkdir()
        real = self.lstat
        self.lstat = lambda path: stat_of(stat.S_IFDIR | 0o700, self.euid + 1) if path.endswith('/backups') else real(path)
        lines, _ = self.converse({'effect': 'echo'}, {})
        self.assertEqual(lines[0], {'error_code': 'runtime_untrusted'})


class RelayTests(GateCase):
    def test_config_injected_and_relay_both_ways_with_exit_line(self):
        conn = self.connect({'effect': 'echo'}, {'action': 'observe'})
        first = conn.read_line()
        self.assertEqual(first['request']['action'], 'observe')
        self.assertEqual(first['request']['config']['composeFile'], str(self.compose))
        self.assertEqual(conn.read_line(), {'permit': 'stage'})
        conn.send({'proceed': True})
        lines, status = conn.finish()
        self.assertEqual(lines, [{'got': {'proceed': True}}, {'exit': 3}])
        self.assertEqual(status, 3)

    def test_bytes_sent_with_the_request_reach_the_effect(self):
        lines, _ = self.converse({'effect': 'echo'}, json.dumps({'a': 1}).encode() + b'\n{"proceed":true}\n')
        self.assertEqual(lines[-2:], [{'got': {'proceed': True}}, {'exit': 3}])

    def test_partial_last_line_is_completed_before_the_exit_line(self):
        lines, status = self.converse({'effect': 'partial'}, {})
        self.assertEqual(lines, [{'tail': 1}, {'exit': 0}])
        self.assertEqual(status, 0)

    def test_child_environment_is_explicit(self):
        env = dict(self.env, SECRET_TOKEN='S3CRET', CONTROL_DATABASE_URL='postgres://x', LIWAN_TENANT_DELETION_ENABLED='true',
                   DOCKER_HOST='unix:///run/docker.sock', DOCKER_CONFIG='/etc/liwan/docker', HOME='/nonexistent',
                   LIWAN_RELEASE_ROUTES_DIR='/r', LIWAN_RELEASE_HELPER_POOL_ID='p', PYTHONPATH='/evil',
                   LIWAN_BACKUP_KEYRING_DIR='/run/liwan-backup-keys', LIWAN_BACKUP_KEY_ID='k2',
                   LIWAN_BACKUP_LOCK_DIR='/tmp/evil-locks')
        lines, _ = self.converse({'effect': 'env'}, {}, env=env)
        child = lines[0]['env']
        self.assertNotIn('SECRET_TOKEN', child)
        self.assertNotIn('CONTROL_DATABASE_URL', child)
        self.assertNotIn(gate.CONFIG_ENV, child)
        self.assertNotIn(gate.DELETION_ENV, child)
        self.assertNotIn('PYTHONPATH', child)
        self.assertEqual(child['DOCKER_HOST'], 'unix:///run/docker.sock')
        self.assertNotIn('LIWAN_RELEASE_ROUTES_DIR', child)
        self.assertNotIn('LIWAN_RELEASE_HELPER_POOL_ID', child)
        # The operator's backup keyring path and key id reach the backup effect: the artifacts are encrypted per file.
        self.assertEqual((child['LIWAN_BACKUP_KEYRING_DIR'], child['LIWAN_BACKUP_KEY_ID']), ('/run/liwan-backup-keys', 'k2'))
        # A console backup locks in a directory the gate derives from the state directory it checked, never one the caller's
        # environment names (the gate's own account is no root party, so root's /run default would refuse every backup).
        self.assertEqual(child['LIWAN_BACKUP_LOCK_DIR'], f'{self.state}/backup-locks')
        self.assertEqual(child['PYTHONUNBUFFERED'], '1')
        self.assertEqual(child['PATH'], '/usr/bin:/bin')


    def test_the_backup_lock_directory_never_reaches_a_network_effect(self):
        # The network instance does not check that directory and its unit hides it, so no path to it is handed down, not even the caller's.
        self.effects['tenant_offsite_purge_effect'] = 'env'
        for caller in ({}, {'LIWAN_BACKUP_LOCK_DIR': '/tmp/evil-locks'}):
            with self.subTest(caller=caller):
                lines, _ = self.converse({'effect': 'tenant_offsite_purge_effect'}, {'dryRun': True}, env=dict(self.env, **caller),
                                         scope=gate.NETWORK_SCOPE)
                self.assertNotIn('LIWAN_BACKUP_LOCK_DIR', lines[0]['env'])
        self.assertEqual({'PATH': '/usr/bin:/bin', 'PYTHONUNBUFFERED': '1'}, gate.child_env({'LIWAN_BACKUP_LOCK_DIR': '/x'}, 'env', '/s', gate.NETWORK_SCOPE))
        self.assertEqual('/s/backup-locks', gate.child_env({}, 'env', '/s', gate.LOCAL_SCOPE)['LIWAN_BACKUP_LOCK_DIR'])


    def test_the_off_site_and_telephony_secrets_reach_only_their_own_effect(self):
        secrets = {'LIWAN_BACKUP_S3_PRUNE_ACCESS_KEY': 'pa', 'LIWAN_BACKUP_S3_PRUNE_SECRET_KEY': 'ps', 'LIWAN_BACKUP_S3_BUCKET': 'b',
                   'LIWAN_BACKUP_S3_ENDPOINT': 'https://b.invalid', 'LIWAN_BACKUP_S3_REGION': 'r',
                   'LIWAN_TENANT_DELETION_OFFSITE_STORE_ROOT': '/drill', 'LIWAN_TELEPHONY_AGENT_URL': 'http://127.0.0.1:8601',
                   'LIWAN_TELEPHONY_ADMIN_TOKEN': 'tok', 'LIWAN_BACKUP_S3_ACCESS_KEY': 'capture', 'LIWAN_BACKUP_S3_SECRET_KEY': 'capture-secret'}
        env = dict(self.env, **secrets)
        self.effects.update({'tenant_offsite_purge_effect': 'env', 'tenant_telephony_effect': 'env', 'tenant_storage_effect': 'env'})
        expected = {
            'tenant_offsite_purge_effect': {name for name in secrets if name.startswith(('LIWAN_BACKUP_S3_PRUNE', 'LIWAN_TENANT_DELETION'))
                                            or name in ('LIWAN_BACKUP_S3_BUCKET', 'LIWAN_BACKUP_S3_ENDPOINT', 'LIWAN_BACKUP_S3_REGION')},
            'tenant_telephony_effect': {'LIWAN_TELEPHONY_AGENT_URL', 'LIWAN_TELEPHONY_ADMIN_TOKEN'},
            'tenant_storage_effect': set(),
        }
        # The two purges run in the network instance; any other effect runs in the local one, which cannot even start holding a purge's secret.
        runs = {'tenant_offsite_purge_effect': ({'dryRun': True}, 'network', env),
                'tenant_telephony_effect': ({'operation': 'purge', 'dryRun': True}, 'network', env),
                'tenant_storage_effect': ({'dryRun': True}, 'local', {k: v for k, v in env.items() if k not in gate.NETWORK_ONLY_ENV})}
        for effect, names in expected.items():
            with self.subTest(effect=effect):
                request, scope, effect_env = runs[effect]
                lines, _ = self.converse({'effect': effect}, request, env=effect_env, scope=scope)
                child = lines[0]['env']
                self.assertEqual(names, set(child) & set(secrets))
        # The capture key can only put and get: it never reaches the purge, and the prune key never reaches another effect.
        self.assertNotIn('LIWAN_BACKUP_S3_ACCESS_KEY', set(gate.EFFECT_ENV['tenant_offsite_purge_effect']))
        self.assertEqual({'tenant_offsite_purge_effect', 'tenant_telephony_effect', 'tenant_deletion_arm_effect', 'tenant_backup_effect'},
                         set(gate.EFFECT_ENV))
        # the arm effect gets its three settings and nothing of the purges
        self.assertEqual(set(ledger.SETTINGS_ENV), set(gate.EFFECT_ENV['tenant_deletion_arm_effect']))
        # the on-demand backup holds the capture key and never a secret of the network purges
        self.assertFalse(set(gate.NETWORK_ONLY_ENV) & set(gate.EFFECT_ENV['tenant_backup_effect']))


class DeletionSwitchTests(GateCase):
    def setUp(self):
        super().setUp()
        self.effects['tenant_drop_effect'] = 'echo'
        self.effects['tenant_storage_effect'] = 'echo'
        self.effects['tenant_telephony_effect'] = 'echo'
        self.effects['tenant_offsite_purge_effect'] = 'echo'
        self.arm()  # a matured entry for the tenant of every request below: these tests are about the flag and the scope

    def flagged(self):
        return dict(self.env, **{gate.DELETION_ENV: 'true'})

    def reaches_the_effect(self, effect, request, env=None, **kwargs):
        conn = self.connect({'effect': effect}, request, env=env, **kwargs)
        self.assertIn('request', conn.read_line())
        conn.send({'proceed': True})
        conn.finish()

    def test_an_off_site_purge_is_a_deletion_and_needs_the_flag(self):
        for request in (offsite_request(), offsite_request(dryRun=False)):
            lines, _ = self.converse({'effect': 'tenant_offsite_purge_effect'}, request, scope='network')
            self.assertEqual([{'error_code': 'deletion_disabled'}, {'exit': 2}], lines, request)

    def test_an_off_site_dry_run_needs_no_flag_and_a_real_purge_passes_with_it(self):
        self.reaches_the_effect('tenant_offsite_purge_effect', offsite_request(dryRun=True), scope='network')
        self.reaches_the_effect('tenant_offsite_purge_effect', offsite_request(), env=self.flagged(), scope='network')

    def test_a_telephony_purge_is_a_deletion_and_needs_the_flag(self):
        for request in (telephony_purge_request(), telephony_purge_request(dryRun=False)):
            lines, _ = self.converse({'effect': 'tenant_telephony_effect'}, request, scope='network')
            self.assertEqual([{'error_code': 'deletion_disabled'}, {'exit': 2}], lines, request)

    def test_a_telephony_purge_dry_run_needs_no_flag_and_a_real_purge_passes_with_it(self):
        self.reaches_the_effect('tenant_telephony_effect', telephony_purge_request(dryRun=True), scope='network')
        self.reaches_the_effect('tenant_telephony_effect', telephony_purge_request(), env=self.flagged(), scope='network')

    def refused_as(self, code, effect, request, **kwargs):
        lines, _ = self.converse({'effect': effect}, request, **kwargs)
        self.assertEqual([{'error_code': code}, {'exit': 2}], lines, (effect, request))

    def test_the_network_scope_serves_only_the_two_purges(self):
        for effect, request in (('tenant_offsite_purge_effect', offsite_request()),
                                ('tenant_telephony_effect', telephony_purge_request())):
            with self.subTest(effect=effect):
                self.reaches_the_effect(effect, request, env=self.flagged(), scope='network')
        refused = [('tenant_telephony_effect', telephony_request(operation=operation)) for operation in ('ensure', 'verify', 'suspend', 'resume', 'drop')]
        refused += [('tenant_drop_effect', drop_request()), ('tenant_storage_effect', storage_request()), ('echo', {'action': 'x'})]
        for effect, request in refused:
            with self.subTest(effect=effect, request=request):
                self.refused_as('effect_scope_refused', effect, request, env=self.flagged(), scope='network')

    def test_the_local_scope_refuses_exactly_the_two_purges(self):
        for effect, request in (('tenant_offsite_purge_effect', offsite_request()), ('tenant_offsite_purge_effect', offsite_request(dryRun=True)),
                                ('tenant_telephony_effect', telephony_purge_request()), ('tenant_telephony_effect', telephony_purge_request(dryRun=True))):
            with self.subTest(effect=effect, request=request):
                self.refused_as('effect_scope_refused', effect, request, env=self.flagged(), scope='local')
        for effect, request in (('tenant_drop_effect', drop_request()), ('tenant_storage_effect', storage_request(operation='drop')),
                                ('tenant_telephony_effect', telephony_request(operation='drop')), ('tenant_telephony_effect', telephony_request(operation='verify')),
                                ('echo', {'action': 'x'})):
            with self.subTest(effect=effect, request=request):
                self.reaches_the_effect(effect, request, env=self.flagged(), scope='local')

    def test_the_local_scope_refuses_to_run_while_its_environment_holds_a_network_secret(self):
        for name in gate.NETWORK_ONLY_ENV:
            env = dict(self.flagged(), **{name: 'x'})
            with self.subTest(name=name):
                # before any effect, whatever the effect is
                for effect, request in (('echo', {'action': 'x'}), ('tenant_drop_effect', drop_request()), ('tenant_offsite_purge_effect', offsite_request())):
                    self.refused_as('network_secrets_present', effect, request, env=env, scope='local')
                # the network instance holds them by design
                self.reaches_the_effect('tenant_offsite_purge_effect', offsite_request(), env=env, scope='network')

    def test_the_backup_scope_serves_only_the_on_demand_backup_and_no_other_scope_does(self):
        self.effects.update({**{name: 'echo' for name in gate.EFFECTS}, 'tenant_backup_effect': 'touch'})
        env = {'PATH': '/usr/bin:/bin'}  # no runtime config: this instance reads none and hands none to its effect
        lines, _ = self.converse({'effect': 'tenant_backup_effect'}, tenant_backup_request(), env=env, scope='backup', validator=schema.validate)
        self.assertEqual([{'request': tenant_backup_request()}, {'exit': 0}], lines)
        for scope in ('local', 'network', gate.INVALID_SCOPE):
            with self.subTest(scope=scope):
                self.refused_as('effect_scope_refused', 'tenant_backup_effect', tenant_backup_request(), env=self.flagged(), scope=scope)
        for effect in sorted(set(gate.EFFECTS) - {'tenant_backup_effect'}):
            with self.subTest(effect=effect):
                self.refused_as('effect_scope_refused', effect, {'action': 'x'}, env=self.flagged(), scope='backup')

    def test_the_backup_scope_refuses_to_run_while_its_environment_holds_the_prune_key(self):
        self.effects['tenant_backup_effect'] = 'echo'
        for name in gate.NETWORK_ONLY_ENV:
            with self.subTest(name=name):
                self.refused_as('network_secrets_present', 'tenant_backup_effect', tenant_backup_request(), env=dict(self.env, **{name: 'x'}), scope='backup')

    def test_an_empty_network_secret_line_is_not_a_secret(self):
        # `NAME=` in effect.env sets the variable to an empty string; the control-plane worker's own check (config.ts) needs a value too
        for name in gate.NETWORK_ONLY_ENV:
            with self.subTest(name=name):
                env = dict(self.flagged(), **{name: ''})
                self.reaches_the_effect('tenant_drop_effect', drop_request(), env=env, scope='local')
                self.refused_as('effect_scope_refused', 'tenant_offsite_purge_effect', offsite_request(), env=env, scope='local')

    def test_an_unknown_scope_refuses_everything(self):
        for value in ('', 'Network', 'all', 'docker', gate.INVALID_SCOPE):
            with self.subTest(scope=value):
                self.refused_as('effect_scope_refused', 'echo', {}, scope=value)

    def test_the_environment_never_sets_the_scope(self):
        # an `EnvironmentFile=` line cannot widen or narrow a gate: the variable is not read at all
        self.assertFalse(hasattr(gate, 'SCOPE_ENV'))
        env = dict(self.flagged(), LIWAN_EFFECT_SCOPE='network')
        self.reaches_the_effect('tenant_drop_effect', drop_request(), env=env, scope='local')
        self.refused_as('effect_scope_refused', 'tenant_offsite_purge_effect', offsite_request(), env=env, scope='local')
        self.refused_as('effect_scope_refused', 'tenant_drop_effect', drop_request(), env=dict(self.flagged(), LIWAN_EFFECT_SCOPE='local'), scope='network')

    def test_the_command_line_gives_the_scope_and_no_argument_is_local(self):
        # no argument is the unit installed before the scopes existed (the docker instance); the type of stdin never matters
        self.assertEqual(gate.LOCAL_SCOPE, gate.scope_from([]))
        for argv in (['--scope', 'local'], ['--scope', 'network'], ['--scope', 'backup']):
            self.assertEqual(argv[1], gate.scope_from(argv))
        for argv in (['--scope'], ['--scope', 'docker'], ['--scope', ''], ['local'], ['--scope', 'local', 'x'], ['--scope=local'], ['-x']):
            with self.subTest(argv=argv):
                self.assertEqual(gate.INVALID_SCOPE, gate.scope_from(argv))

    def test_the_deletion_flag_still_guards_a_purge_in_the_network_scope(self):
        for effect, request in (('tenant_offsite_purge_effect', offsite_request()), ('tenant_offsite_purge_effect', offsite_request(dryRun=False)),
                                ('tenant_telephony_effect', telephony_purge_request())):
            self.refused_as('deletion_disabled', effect, request, scope='network')
        self.reaches_the_effect('tenant_offsite_purge_effect', offsite_request(dryRun=True), scope='network')
        self.reaches_the_effect('tenant_telephony_effect', telephony_purge_request(dryRun=True), scope='network')

    def test_the_scope_check_runs_after_the_schema_and_before_the_flag(self):
        # a schema-invalid request is request_invalid whatever the scope; a valid one in the wrong scope never reaches the flag check
        self.effects.update({name: 'echo' for name in gate.EFFECTS})
        self.refused_as('request_invalid', 'tenant_offsite_purge_effect', {**offsite_request(), 'x': 1}, scope='local', validator=schema.validate)
        self.refused_as('effect_scope_refused', 'tenant_offsite_purge_effect', offsite_request(), scope='local', validator=schema.validate)

    def test_a_telephony_drop_needs_the_flag_and_the_other_operations_do_not(self):
        lines, _ = self.converse({'effect': 'tenant_telephony_effect'}, telephony_request(operation='drop'))
        self.assertEqual([{'error_code': 'deletion_disabled'}, {'exit': 2}], lines)
        for operation in ('verify', 'suspend', 'resume'):
            self.reaches_the_effect('tenant_telephony_effect', telephony_request(operation=operation))

    def test_real_drop_refused_without_the_flag(self):
        for request in ({'action': 'drop_database'}, {'action': 'drop_database', 'dryRun': False}, {'action': 'x', 'dryRun': 'true'},
                        {'action': 'x', 'dryRun': 1}):
            lines, _ = self.converse({'effect': 'tenant_drop_effect'}, request)
            self.assertEqual(lines, [{'error_code': 'deletion_disabled'}, {'exit': 2}], request)

    def test_flag_must_be_exactly_true(self):
        for value in ('1', 'True', 'yes', ''):
            lines, _ = self.converse({'effect': 'tenant_drop_effect'}, {'action': 'x'}, env=dict(self.env, **{gate.DELETION_ENV: value}))
            self.assertEqual(lines[0], {'error_code': 'deletion_disabled'}, value)

    def test_dry_run_passes_without_the_flag(self):
        conn = self.connect({'effect': 'tenant_drop_effect'}, {'action': 'verify', 'dryRun': True})
        self.assertIn('request', conn.read_line())
        conn.send({'proceed': True})
        conn.finish()

    def test_real_drop_passes_with_the_flag(self):
        conn = self.connect({'effect': 'tenant_drop_effect'}, drop_request(action='drop_database'), env=dict(self.env, **{gate.DELETION_ENV: 'true'}))
        self.assertIn('request', conn.read_line())
        conn.send({'proceed': True})
        conn.finish()

    def test_other_effects_ignore_the_switch(self):
        conn = self.connect({'effect': 'echo'}, {'action': 'x'})
        self.assertIn('request', conn.read_line())
        conn.send({'proceed': True})
        conn.finish()

    def test_a_storage_drop_is_a_deletion_and_needs_the_flag(self):
        # the storage effect removes a bucket and an IAM user: the same switch guards it
        lines, _ = self.converse({'effect': 'tenant_storage_effect'},
                                 {'schemaVersion': 1, 'operation': 'drop', 'tenantId': 'acme',
                                  'database': 'liwan_scratch_' + 'a' * 32, 'requestId': '687674dc-5789-4a99-b151-12d69f010cc3'})
        self.assertEqual([{'error_code': 'deletion_disabled'}, {'exit': 2}], lines)

    def test_a_storage_drop_passes_with_the_flag(self):
        conn = self.connect({'effect': 'tenant_storage_effect'}, storage_request(operation='drop'), env=dict(self.env, **{gate.DELETION_ENV: 'true'}))
        self.assertIn('request', conn.read_line())
        conn.send({'proceed': True})
        conn.finish()

    def test_the_storage_operations_that_change_nothing_need_no_flag(self):
        for operation in ('ensure', 'verify', 'rotate'):
            conn = self.connect({'effect': 'tenant_storage_effect'},
                                {'schemaVersion': 1, 'operation': operation, 'tenantId': 'acme',
                                 'database': 'liwan_scratch_' + 'a' * 32, 'requestId': '687674dc-5789-4a99-b151-12d69f010cc3'})
            self.assertIn('request', conn.read_line(), operation)
            conn.send({'proceed': True})
            conn.finish()


class DeletionArmedTests(GateCase):
    """A real destructive request also needs the gate's own ledger entry for its tenant: bound to it, matured and not dead."""
    HOUR = 3600

    def setUp(self):
        super().setUp()
        for name in ('tenant_drop_effect', 'tenant_storage_effect', 'tenant_telephony_effect', 'tenant_offsite_purge_effect', 'tenant_deletion_arm_effect'):
            self.effects[name] = 'touch'
        self.flagged = dict(self.env, **{gate.DELETION_ENV: 'true'})
        self.started = self.root / 'started'

    def destructive(self, **drop_plan):
        """Every real destructive request the control plane or a forger can send, with the scope that serves it."""
        plan = {**drop_request()['plan'], **drop_plan}
        stages = [('tenant_drop_effect', drop_request(action=stage, plan=plan), 'local') for stage in schema.DROP_STAGES]
        return stages + [('tenant_storage_effect', storage_request(operation='drop'), 'local'),
                         ('tenant_telephony_effect', telephony_request(operation='drop'), 'local'),
                         ('tenant_telephony_effect', telephony_purge_request(), 'network'),
                         ('tenant_offsite_purge_effect', offsite_request(), 'network')]

    def refused_as(self, code, effect, request, scope='local', env=None, **kwargs):
        lines, _ = self.converse({'effect': effect}, request, env=env or self.flagged, scope=scope, **kwargs)
        self.assertEqual([{'error_code': code}, {'exit': 2}], lines, (effect, request))
        self.assertFalse(self.started.exists(), (effect, request))  # the effect was never started

    def reaches(self, effect, request, scope='local', env=None, **kwargs):
        conn = self.connect({'effect': effect}, request, env=env or self.flagged, scope=scope, **kwargs)
        self.assertIn('request', conn.read_line(), (effect, request))
        conn.send({'proceed': True})
        conn.finish()
        self.assertTrue(self.started.exists())
        self.started.unlink()

    def test_without_an_entry_every_real_destructive_request_is_refused_and_nothing_starts(self):
        for effect, request, scope in self.destructive():
            with self.subTest(effect=effect, request=request):
                self.refused_as('deletion_unarmed', effect, request, scope)

    def test_a_forged_request_for_a_tenant_nobody_armed_is_refused(self):
        self.arm()
        forged = {'tenant_drop_effect': lambda r: {**r, 'plan': {**r['plan'], 'tenantId': 'victim'}},
                  'tenant_storage_effect': lambda r: {**r, 'tenantId': 'victim'},
                  'tenant_telephony_effect': lambda r: {**r, 'tenantId': 'victim'},
                  'tenant_offsite_purge_effect': lambda r: {**r, 'tenantId': 'victim'}}
        for effect, request, scope in self.destructive():
            with self.subTest(effect=effect, request=request):
                self.refused_as('deletion_unarmed', effect, forged[effect](request), scope)

    def test_an_armed_matured_tenant_passes_every_destructive_request(self):
        self.arm()
        for effect, request, scope in self.destructive():
            with self.subTest(effect=effect, request=request):
                self.reaches(effect, request, scope)

    def test_a_binding_that_differs_from_the_entry_is_refused(self):
        self.arm()
        drop = lambda **plan: [(e, r, s) for e, r, s in self.destructive(**plan) if e == 'tenant_drop_effect']
        cases = [(e, r, s) for key, value in (('database', 'liwan_victim'), ('requestId', UUID_B), ('controlTenantId', UUID_B)) for e, r, s in drop(**{key: value})]
        cases += [('tenant_storage_effect', storage_request(operation='drop', database='liwan_victim'), 'local'),
                  ('tenant_telephony_effect', telephony_purge_request(database='liwan_victim'), 'network'),
                  ('tenant_telephony_effect', telephony_purge_request(requestId=UUID_B), 'network'),
                  ('tenant_offsite_purge_effect', offsite_request(requestId=UUID_B), 'network')]
        for effect, request, scope in cases:
            with self.subTest(effect=effect, request=request):
                self.refused_as('deletion_binding_mismatch', effect, request, scope)

    def test_an_off_site_prefix_that_is_not_the_armed_one_is_refused(self):
        self.arm(offsitePrefix='other')
        self.refused_as('deletion_binding_mismatch', 'tenant_offsite_purge_effect', offsite_request(), 'network')
        self.reaches('tenant_storage_effect', storage_request(operation='drop'))  # the other bindings still match

    def test_the_storage_and_telephony_drop_request_ids_are_not_bound(self):
        # a storage drop's requestId is a storage claim id, and the telephony drop has no deletion request id
        self.arm()
        self.reaches('tenant_storage_effect', storage_request(operation='drop', requestId=UUID_B))
        self.reaches('tenant_telephony_effect', telephony_request(operation='drop', requestId=UUID_B))

    def test_an_entry_is_not_usable_before_its_delay_and_is_exactly_usable_after_it(self):
        for hours_ago, code in ((0, 'deletion_arm_maturing'), (71, 'deletion_arm_maturing')):
            self.arm(hours_ago=hours_ago)
            for effect, request, scope in self.destructive():
                with self.subTest(hours_ago=hours_ago, effect=effect):
                    self.refused_as(code, effect, request, scope)
        self.arm(hours_ago=72)
        self.reaches('tenant_storage_effect', storage_request(operation='drop'))
        self.arm(hours_ago=-1)  # a clock that went backwards: the entry is in the future, so it has not matured
        self.refused_as('deletion_arm_maturing', 'tenant_storage_effect', storage_request(operation='drop'))

    def test_the_delay_and_the_ttl_are_the_gates_own_settings(self):
        self.arm(hours_ago=3)
        self.refused_as('deletion_arm_maturing', 'tenant_storage_effect', storage_request(operation='drop'))
        self.reaches('tenant_storage_effect', storage_request(operation='drop'), env=dict(self.flagged, LIWAN_TENANT_DELETION_ARM_HOURS='2'))
        self.arm(hours_ago=11)  # past a 10 h TTL
        self.refused_as('deletion_unarmed', 'tenant_storage_effect', storage_request(operation='drop'),
                        env=dict(self.flagged, LIWAN_TENANT_DELETION_ARM_HOURS='2', LIWAN_TENANT_DELETION_ARM_TTL_HOURS='10'))

    def test_an_entry_past_its_ttl_is_dead_and_the_default_ttl_is_the_delay_plus_fourteen_days(self):
        self.arm(hours_ago=72 + 14 * 24 - 1)
        self.reaches('tenant_storage_effect', storage_request(operation='drop'))
        self.arm(hours_ago=72 + 14 * 24)
        for effect, request, scope in self.destructive():
            with self.subTest(effect=effect):
                self.refused_as('deletion_unarmed', effect, request, scope)
        self.now += 1  # time passing is what kills an entry, not the entry itself
        self.arm(hours_ago=100)
        self.reaches('tenant_storage_effect', storage_request(operation='drop'))
        self.now += 400 * self.HOUR
        self.refused_as('deletion_unarmed', 'tenant_storage_effect', storage_request(operation='drop'))

    def test_a_replayed_request_after_disarm_or_with_another_request_id_is_refused(self):
        self.arm()
        self.reaches('tenant_offsite_purge_effect', offsite_request(), 'network')
        (self.state / ledger.LEDGER_DIRECTORY / 'acme.json').unlink()  # disarm
        self.refused_as('deletion_unarmed', 'tenant_offsite_purge_effect', offsite_request(), 'network')
        self.arm(requestId=UUID_B, hours_ago=80)  # re-armed for a new deletion request
        self.refused_as('deletion_binding_mismatch', 'tenant_offsite_purge_effect', offsite_request(requestId=UUID_A), 'network')
        self.reaches('tenant_offsite_purge_effect', offsite_request(requestId=UUID_B), 'network')

    def test_the_flag_is_checked_before_the_ledger_is_consulted(self):
        # a tampered ledger and no entry both stay hidden behind deletion_disabled
        (self.state / ledger.LEDGER_DIRECTORY).mkdir(mode=0o700)
        (self.state / ledger.LEDGER_DIRECTORY / 'acme.json').write_text('not json')
        os.chmod(self.state / ledger.LEDGER_DIRECTORY / 'acme.json', 0o666)
        for effect, request, scope in self.destructive():
            with self.subTest(effect=effect):
                self.refused_as('deletion_disabled', effect, request, scope, env=self.env)
        for effect, request, scope in self.destructive():
            with self.subTest(effect=effect, armed='malformed settings'):
                self.refused_as('deletion_disabled', effect, request, scope, env=dict(self.env, LIWAN_TENANT_DELETION_ARM_HOURS='x'))

    def test_dry_runs_never_consult_the_ledger(self):
        for effect, request, scope in self.destructive():
            if effect == 'tenant_telephony_effect' and request['operation'] == 'drop':
                continue  # a telephony drop has no dry run
            with self.subTest(effect=effect, request=request):
                self.reaches(effect, {**request, 'dryRun': True}, scope, env=self.env)
        (self.state / ledger.LEDGER_DIRECTORY).mkdir(mode=0o700)
        os.symlink('/etc/passwd', self.state / ledger.LEDGER_DIRECTORY / 'acme.json')
        self.reaches('tenant_offsite_purge_effect', offsite_request(dryRun=True), 'network', env=self.env)

    def test_the_effects_that_delete_nothing_never_consult_the_ledger(self):
        for effect, request in (('tenant_storage_effect', storage_request(operation='verify')), ('tenant_telephony_effect', telephony_request(operation='suspend')),
                                ('tenant_deletion_arm_effect', arm_request())):
            with self.subTest(effect=effect):
                self.reaches(effect, request, env=self.env)  # no flag, no entry

    def test_arming_works_with_the_flag_off_and_only_in_the_local_scope(self):
        for operation in ('arm', 'disarm', 'status'):
            with self.subTest(operation=operation):
                self.reaches('tenant_deletion_arm_effect', arm_request(operation=operation), env=self.env)
                self.refused_as('effect_scope_refused', 'tenant_deletion_arm_effect', arm_request(operation=operation), 'network', env=self.flagged)

    def test_the_arm_effect_gets_its_settings_and_no_other_gate_variable(self):
        self.effects['tenant_deletion_arm_effect'] = 'env'
        settings = {'LIWAN_TENANT_DELETION_ARM_HOURS': '5', 'LIWAN_TENANT_DELETION_ARM_TTL_HOURS': '50', 'LIWAN_TENANT_DELETION_MAX_ARMED': '2'}
        lines, _ = self.converse({'effect': 'tenant_deletion_arm_effect'}, arm_request(), env=dict(self.flagged, **settings, SECRET_TOKEN='x'))
        child = lines[0]['env']
        self.assertEqual(settings, {name: child[name] for name in settings})
        self.assertNotIn('SECRET_TOKEN', child)
        self.assertNotIn(gate.DELETION_ENV, child)

    def test_malformed_settings_are_a_named_refusal_and_never_a_default(self):
        self.arm()
        for name, value in (('LIWAN_TENANT_DELETION_ARM_HOURS', 'x'), ('LIWAN_TENANT_DELETION_ARM_HOURS', '0'), ('LIWAN_TENANT_DELETION_ARM_HOURS', '-1'),
                            ('LIWAN_TENANT_DELETION_ARM_HOURS', ''), ('LIWAN_TENANT_DELETION_ARM_HOURS', '1.5'), ('LIWAN_TENANT_DELETION_ARM_HOURS', ' 72'),
                            ('LIWAN_TENANT_DELETION_ARM_TTL_HOURS', 'x'), ('LIWAN_TENANT_DELETION_ARM_TTL_HOURS', '72'),
                            ('LIWAN_TENANT_DELETION_MAX_ARMED', '0'), ('LIWAN_TENANT_DELETION_MAX_ARMED', 'many')):
            with self.subTest(name=name, value=value):
                self.refused_as('deletion_arm_settings_invalid', 'tenant_storage_effect', storage_request(operation='drop'), env=dict(self.flagged, **{name: value}))

    def test_a_tampered_ledger_is_untrusted(self):
        directory = self.state / ledger.LEDGER_DIRECTORY
        entry = directory / 'acme.json'
        request = storage_request(operation='drop')

        def fresh():
            if directory.is_symlink():
                directory.unlink()
            elif directory.exists():
                __import__('shutil').rmtree(directory)
            self.arm()

        fresh()
        os.chmod(entry, 0o620)  # group-writable
        self.refused_as('runtime_untrusted', 'tenant_storage_effect', request)
        fresh()
        os.chmod(entry, 0o602)  # writable by other
        self.refused_as('runtime_untrusted', 'tenant_storage_effect', request)
        fresh()
        entry.unlink()
        os.symlink(self.root / 'elsewhere.json', entry)  # a link, even to a good body
        (self.root / 'elsewhere.json').write_text(json.dumps(ledger.new_entry({'requestId': UUID_A, 'controlTenantId': UUID_C, 'tenantId': 'acme',
                                                                                'database': 'liwan_acme', 'offsitePrefix': 'acme'}, 1)))
        self.refused_as('runtime_untrusted', 'tenant_storage_effect', request)
        fresh()
        entry.write_text('{"requestId": "x"}')  # a body that does not fit
        os.chmod(entry, 0o600)
        self.refused_as('runtime_untrusted', 'tenant_storage_effect', request)
        fresh()
        (directory / 'victim.json').write_text(entry.read_text())  # acme's entry filed under another tenant's name
        os.chmod(directory / 'victim.json', 0o600)
        self.refused_as('runtime_untrusted', 'tenant_storage_effect', storage_request(operation='drop', tenantId='victim'))
        fresh()
        os.chmod(directory, 0o770)  # the directory itself is group-writable
        self.refused_as('runtime_untrusted', 'tenant_storage_effect', request)
        fresh()
        os.rename(directory, self.root / 'real-ledger')
        os.symlink(self.root / 'real-ledger', directory)  # the directory is a link to a good one
        self.refused_as('runtime_untrusted', 'tenant_storage_effect', request)

    def test_the_network_scope_checks_and_reads_the_ledger_too(self):
        self.arm()
        self.reaches('tenant_offsite_purge_effect', offsite_request(), 'network')
        self.assertIn(ledger.LEDGER_DIRECTORY, gate.NETWORK_STATE_DIRS)
        os.chmod(self.state / ledger.LEDGER_DIRECTORY, 0o770)
        self.refused_as('runtime_untrusted', 'tenant_offsite_purge_effect', offsite_request(), 'network')

    def test_the_legitimate_path_arm_then_wait_then_every_step_runs(self):
        # the real arm effect writes the entry; the gate's clock (the test's) then passes the delay
        self.effects['tenant_deletion_arm_effect'] = gate.EFFECTS['tenant_deletion_arm_effect']
        lines, status = self.converse({'effect': 'tenant_deletion_arm_effect'}, arm_request(), env=self.env, argv=gate.child_argv)
        self.assertEqual(0, status)
        self.assertEqual('armed', lines[0]['result']['state'])
        armed_at = lines[0]['result']['armedAt']
        self.now = armed_at + 72 * self.HOUR - 1
        for effect, request, scope in self.destructive():
            self.refused_as('deletion_arm_maturing', effect, request, scope)
        lines, _ = self.converse({'effect': 'tenant_deletion_arm_effect'}, arm_request(operation='status'), env=self.env, argv=gate.child_argv)
        self.assertEqual(('maturing', armed_at), (lines[0]['result']['state'], lines[0]['result']['armedAt']))
        self.now += 1
        for effect, request, scope in self.destructive():
            with self.subTest(effect=effect, request=request):
                self.reaches(effect, request, scope)
        # a disarm closes it again
        lines, _ = self.converse({'effect': 'tenant_deletion_arm_effect'}, arm_request(operation='disarm'), env=self.env, argv=gate.child_argv)
        self.assertEqual({'result': {'state': 'disarmed'}}, lines[0])
        for effect, request, scope in self.destructive():
            self.refused_as('deletion_unarmed', effect, request, scope)

    def test_a_missing_tenant_name_is_refused_as_unarmed(self):
        # a request that names no tenant cannot match any entry (the schema refuses it first in a real gate)
        self.arm()
        for effect, request in (('tenant_drop_effect', {'action': 'drop_database'}), ('tenant_drop_effect', {'action': 'drop_database', 'plan': 'x'}),
                                ('tenant_storage_effect', {'operation': 'drop'}), ('tenant_storage_effect', {'operation': 'drop', 'tenantId': '../acme'})):
            with self.subTest(effect=effect, request=request):
                self.refused_as('deletion_unarmed', effect, request)


class DestructiveClassificationTests(GateCase):
    """Every effect and every operation is classified on purpose: the destructive set is what is left after the listed safe ones."""
    # `demo_effect` stays separate from `tenant_drop_effect`'s 72h deletion ledger and `LIWAN_TENANT_DELETION_ENABLED`:
    # its schema regex-locks every request to `^liwan_demo_[a-f0-9]{12}$` (impossible to name a customer tenant) and
    # `drop` additionally verifies `liwan_tenant_profile.is_demo = true` as the non-superuser `odoo` role before dropping.
    # `provision_cleanup_effect` removes the leftovers of a provision that never completed. The name pattern excludes nobody, because every
    # customer database is a `liwan_scratch_<32 hex>` too. What excludes a delivered workspace is its `.complete` file: a provision writes it
    # before its result can be verified, no effect removes it, and the cleanup refuses when it is there or cannot be examined. What ties the
    # rest to the failed attempt is the reservation. Both live in `reservations/`, which the gate requires to belong to its own account and
    # to be writable by it alone, so the worker can forge neither. Nothing was delivered, so there is no tenant deletion to arm.
    NOT_A_DELETION = {'odoo_effect', 'odoo_backup', 'subscription_effect', 'admin_password_effect',
                      'tenant_status_effect', 'tenant_deletion_arm_effect', 'demo_effect', 'tenant_backup_effect', 'provision_cleanup_effect'}

    def test_every_effect_the_gate_serves_is_classified_exactly_once(self):
        classes = [set(gate.ALWAYS_DESTRUCTIVE), set(gate.SAFE_OPERATIONS), self.NOT_A_DELETION]
        self.assertEqual(set(gate.EFFECTS), set().union(*classes))
        self.assertEqual(sum(len(group) for group in classes), len(set(gate.EFFECTS)))

    def test_every_operation_the_schema_accepts_is_either_listed_as_safe_or_a_deletion(self):
        accepted = {gate.STORAGE_EFFECT: schema.STORAGE_OPERATIONS, gate.TELEPHONY_EFFECT: schema.TELEPHONY_OPERATIONS}
        self.assertEqual(set(accepted), set(gate.SAFE_OPERATIONS))
        for effect, operations in accepted.items():
            self.assertLessEqual(set(gate.SAFE_OPERATIONS[effect]), set(operations))  # a safe name the schema never accepts is a typo
            for operation in operations:
                with self.subTest(effect=effect, operation=operation):
                    expected = operation not in gate.SAFE_OPERATIONS[effect]
                    self.assertEqual(expected, gate.is_real_deletion(effect, {'operation': operation}))
        self.assertEqual({'drop'}, set(schema.STORAGE_OPERATIONS) - set(gate.SAFE_OPERATIONS[gate.STORAGE_EFFECT]))
        self.assertEqual({'drop', 'purge'}, set(schema.TELEPHONY_OPERATIONS) - set(gate.SAFE_OPERATIONS[gate.TELEPHONY_EFFECT]))

    def test_the_schema_accepts_exactly_the_operations_it_lists(self):
        for effect, build, operations in (('tenant_storage_effect', storage_request, schema.STORAGE_OPERATIONS),
                                          ('tenant_telephony_effect', telephony_request, schema.TELEPHONY_OPERATIONS)):
            for operation in operations:
                request = telephony_purge_request() if operation == 'purge' else build(operation=operation)
                schema.validate(effect, request)
            with self.assertRaises(schema.SchemaError):
                schema.validate(effect, build(operation='wipe'))

    def test_an_operation_nobody_classified_is_a_deletion_that_needs_the_flag_and_the_ledger(self):
        # a future operation the schema starts to accept: no flag, no entry, no pass
        for effect, request in (('tenant_storage_effect', storage_request(operation='wipe')), ('tenant_telephony_effect', telephony_request(operation='wipe'))):
            self.effects[effect] = 'echo'
            with self.subTest(effect=effect):
                lines, _ = self.converse({'effect': effect}, request)
                self.assertEqual([{'error_code': 'deletion_disabled'}, {'exit': 2}], lines)
                lines, _ = self.converse({'effect': effect}, request, env=dict(self.env, **{gate.DELETION_ENV: 'true'}))
                self.assertEqual([{'error_code': 'deletion_unarmed'}, {'exit': 2}], lines)
                self.assertTrue(gate.is_real_deletion(effect, request))
                self.assertFalse(gate.is_real_deletion(effect, {**request, 'dryRun': True}))  # dry runs stay exempt
        self.assertTrue(gate.is_real_deletion('tenant_storage_effect', {}))  # no operation at all is not a safe one


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


class KillTests(GateCase):
    def start_ignoring(self, **kwargs):
        conn = self.connect({'effect': 'ignoreterm'}, {}, **kwargs)
        pid = conn.read_line()['ready']
        self.addCleanup(lambda: alive(pid) and os.kill(pid, 9))
        return conn, pid

    def test_hang_up_terminates_then_kills_the_group_after_the_grace(self):
        conn, pid = self.start_ignoring(grace=0.4)
        started = time.monotonic()
        conn.close_input()
        conn.thread.join(10)
        self.assertGreaterEqual(time.monotonic() - started, 0.35)  # TERM was ignored, so the grace elapsed
        self.assertFalse(alive(pid))
        conn.finish()

    def test_hang_up_ends_quickly_when_the_effect_obeys_term(self):
        conn = self.connect({'effect': 'termexit'}, {}, grace=5)
        pid = conn.read_line()['ready']
        started = time.monotonic()
        conn.close_input()
        conn.thread.join(10)
        self.assertLess(time.monotonic() - started, 3)
        self.assertFalse(alive(pid))
        conn.finish()

    def test_input_after_a_backup_request_never_blocks_the_hang_up_or_the_stop(self):
        self.effects['tenant_backup_effect'] = 'termexit'  # it never reads again, so anything passed on would fill its pipe
        for end in ('hang up', 'stop'):
            with self.subTest(end=end):
                conn = self.connect({'effect': 'tenant_backup_effect'}, tenant_backup_request(), env={'PATH': '/usr/bin:/bin'}, scope='backup', grace=5)
                pid = conn.read_line()['ready']
                self.addCleanup(lambda pid=pid: alive(pid) and os.kill(pid, 9))
                flood = threading.Thread(target=lambda: [os.write(conn.in_w, b'x' * 65536) for _ in range(16)], daemon=True)
                flood.start()
                flood.join(5)
                self.assertFalse(flood.is_alive(), 'the gate stopped reading')
                conn.close_input() if end == 'hang up' else conn.stop.set()
                conn.finish()
                self.assertFalse(alive(pid))

    def test_an_effect_that_says_nothing_is_stopped_and_named_whatever_the_worker_does(self):
        conn = self.connect({'effect': 'termexit'}, {}, grace=5, silence=0.5)
        pid = conn.read_line()['ready']
        lines, status = conn.finish()
        self.assertEqual((lines, status), ([{'error_code': 'shared_effect_timeout'}, {'exit': 0}], 0))
        self.assertFalse(alive(pid))

    def test_an_effect_that_speaks_outlasts_the_silence_limit(self):
        conn = self.connect({'effect': 'chatter'}, {}, grace=0.2, silence=0.5)
        pid = conn.read_line()['ready']
        self.addCleanup(lambda: alive(pid) and os.kill(pid, 9))
        for _ in range(20):  # a second of ticks, 0.05 s apart
            self.assertEqual(conn.read_line(), {'tick': 1})
        conn.close_input()
        conn.finish()

    def test_the_gates_silence_limit_stands_above_the_workers_and_the_stages(self):
        self.assertGreater(gate.SILENCE_LIMIT, 30 * 60)  # EFFECT_SILENCE_MS of odoo-adapter.ts

    def test_output_write_failure_counts_as_hang_up(self):
        conn = self.connect({'effect': 'chatter'}, {}, grace=0.2)
        pid = conn.read_line()['ready']
        self.addCleanup(lambda: alive(pid) and os.kill(pid, 9))
        os.close(conn.out_r)
        conn.out_r = None
        conn.thread.join(10)
        self.assertFalse(conn.thread.is_alive())
        self.assertFalse(alive(pid))
        conn.finish()

    def test_stop_flag_kills_the_group_and_reports_the_exit(self):
        conn, pid = self.start_ignoring(grace=0.2)
        conn.stop.set()
        lines, status = conn.finish()
        self.assertFalse(alive(pid))
        self.assertEqual(lines[-1], {'exit': 128 + 9})
        self.assertEqual(status, 137)

    def test_grandchild_in_the_group_is_killed_too(self):
        script = self.root / 'spawner.py'
        script.write_text(textwrap.dedent('''
            import json, os, signal, subprocess, sys, time
            sys.stdin.readline()
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
            kid = subprocess.Popen([sys.executable, '-c', 'import signal,time;signal.signal(signal.SIGTERM, signal.SIG_IGN);time.sleep(60)'])
            print(json.dumps({'ready': kid.pid}), flush=True)
            time.sleep(60)
        '''))
        self.script = script
        conn = self.connect({'effect': 'echo'}, {}, grace=0.3)
        kid = conn.read_line()['ready']
        self.addCleanup(lambda: alive(kid) and os.kill(kid, 9))
        conn.close_input()
        conn.finish()
        time.sleep(0.1)
        self.assertFalse(alive(kid))


UUID_A = '687674dc-5789-4a99-b151-12d69f010cc3'
UUID_B = '1b4e28ba-2fa1-41d2-883f-0016d3cca427'
UUID_C = '3f2b8c1e-5d4a-4e6f-9a7b-0c1d2e3f4a5b'
DIGEST = 'a' * 64
SCRATCH = 'liwan_scratch_' + 'b' * 32
BINDING = {'tenantId': 'acme', 'database': SCRATCH, 'filestore': SCRATCH, 'registryRevision': 2}
CATALOG = {'version': '19.0.1', 'tier': 'standard', 'sourceSha256': DIGEST}
POLICY = {'schema_version': 1, 'channel': 'control_plane', 'modules': ['liwan_core', 'liwan_platform'],
          'features': {'users.limit': 10, 'storage.limit_mb': 100, 'pmo.enabled': True, 'x.y': None}}
ACTOR = {'issuer': 'commercial-fulfillment', 'actorUid': 1}


def business_key(operation, request_id=UUID_A):
    return json.dumps(['shared-v1', 'acme', operation, 'initial' if operation == 'provision' else request_id], separators=(',', ':'))


def provision_request(**over):
    request = {'action': 'apply', 'job': {'schemaVersion': 1, 'requestId': UUID_A, 'binding': BINDING, 'operation': 'provision',
                                          'catalog': CATALOG, 'policy': POLICY},
               'businessKey': business_key('provision'), 'payloadDigest': DIGEST,
               'admin': {'name': 'Customer Administrator', 'login': 'admin@example.test'},
               'companyName': 'Acme Trading', 'host': 'tacme.example.test', 'controlTenantId': UUID_C,
               'attemptId': UUID_B, 'fence': 7}
    request.update(over)
    return request


def founding_request(**over):
    """The provision request with a founding payload; the effect, not the schema, compares the digest."""
    request = provision_request(founding={
        'supportAccount': {'name': 'فريق ليوان', 'login': 'team@liwan.test'},
        'profile': {'legalName': 'شركة المدار', 'taxNumber': '300000000000003', 'commercialRegistration': '1010123456', 'street': 'A/B \\ C',
                    'street2': '2', 'city': 'الرياض', 'zip': '12211', 'phone': '+966500000000', 'website': 'https://almadar.test',
                    'email': 'info@almadar.test'},
        'logo': {'contentType': 'image/png', 'dataBase64': 'iVBORw0KGgo='}})
    request['job'] = {**request['job'], 'foundingSha256': DIGEST}
    request.update(over)
    if request['action'] == 'apply':
        request['foundingExecution'] = {
            'binding': {'subscription_id': 1, 'source_revision': 1, 'job_id': UUID_A, 'request_id': request['job']['requestId'],
                        'control_tenant_id': request['controlTenantId'], 'attempt_id': request['attemptId'], 'fence': request['fence'],
                        'payload_digest': request['payloadDigest'], 'founding_digest': request['job']['foundingSha256'],
                        'database': request['job']['binding']['database'], 'filestore': request['job']['binding']['filestore'], 'host': request['host']},
            'grant': {'execution_id': UUID_B, 'generation': 1, 'deadline_at': None}}
    return request


def largest_provision_request():
    """Every bounded part of a founding request at its limit; the wide character takes the most room on both sides of the gate."""
    wide = '\U0001f3e2'
    request = founding_request(
        admin={'name': wide * 256, 'login': wide * 256}, companyName=wide * 512, host='.'.join(['h' * 61] * 4),
        founding={'supportAccount': {'name': wide * 120, 'login': wide * 88 + '@liwan.test'},
                  'profile': {**dict.fromkeys(founding_request()['founding']['profile'], wide * 255), 'email': wide * 243 + '@liwan.test'},
                  'logo': {'contentType': 'image/jpeg', 'dataBase64': base64.b64encode(b'\xff' * schema.MAX_FOUNDING_LOGO_BYTES).decode()}})
    request['job'] = {**request['job'], 'policy': {
        **POLICY, 'modules': ['m' + str(n).zfill(127) for n in range(1024)],
        'features': {'f' + str(n).zfill(127): schema.MAX_SAFE_INTEGER for n in range(1024)}}}
    return request


def cleanup_request(**over):
    request = {key: value for key, value in provision_request(action='clean_up').items() if key not in ('admin', 'companyName')}
    request.update(over)
    return request


def founded_cleanup_request(**over):
    request = {key: value for key, value in founding_request().items() if key not in ('admin', 'companyName', 'founding')}
    request.update({'action': 'clean_up', **over})
    return request


def backup_request(**over):
    request = {'action': 'apply', 'job': {'schemaVersion': 1, 'requestId': UUID_A, 'binding': BINDING, 'operation': 'backup'},
               'businessKey': business_key('backup'), 'payloadDigest': DIGEST,
               'authority': {'controlTenantId': UUID_C, 'actor': ACTOR, 'backupId': UUID_A, 'manifestSha256': DIGEST},
               'attemptId': UUID_B, 'fence': 3}
    request.update(over)
    return request


def restore_request(**over):
    request = {'action': 'observe', 'job': {'schemaVersion': 1, 'requestId': UUID_A, 'binding': BINDING, 'operation': 'restore', 'approvalId': UUID_B,
                                            'backup': {'schemaVersion': 1, 'backupId': UUID_C, 'binding': BINDING, 'databaseSha256': DIGEST,
                                                       'filestoreSha256': DIGEST, 'consistency': 'verified'}},
               'businessKey': business_key('restore'), 'payloadDigest': DIGEST,
               'authority': {'controlTenantId': UUID_C, 'actor': ACTOR, 'backupId': UUID_C, 'approvalId': UUID_B, 'targetDatabase': SCRATCH,
                             'manifestSha256': DIGEST, 'databaseSha256': DIGEST, 'filestoreSha256': DIGEST},
               'commercial': {'revisionId': UUID_B, 'digest': DIGEST}}
    request.update(over)
    return request


def subscription_request(**over):
    request = {'action': 'reconfigure', 'tenant': {'database': SCRATCH, 'host': 'tacme.example.test'},
               'order_id': UUID_A, 'operation_id': UUID_B, 'previous_revision_id': None, 'target_revision_id': UUID_C,
               'entitlement': {'modules': ['liwan_core', 'liwan_pmo'], 'features': {'users.limit': 10, 'pmo.enabled': True}, 'digest': DIGEST,
                               'compiler_version': 1},
               'branches': {'apply': [{'branch_id': UUID_A, 'name': 'Main branch'}], 'archive': [UUID_B], 'restore': [UUID_C]},
               'commercial_valid_until': '2027-01-01', 'commercial_valid_until_revision': 4, 'trial_ends_at': '2026-12-01T00:00:00.000Z',
               'post_trial_features': {'users.limit': 3}, 'post_trial_modules': ['liwan_core'], 'post_trial_digest': DIGEST,
               'excess_settle': True, 'accept_application_excess': True, 'admin_login': 'admin@example.test', 'attemptId': UUID_B, 'fence': 1,
               'restore': {'requestId': UUID_A, 'approvalId': UUID_B, 'backupId': UUID_C, 'digest': DIGEST, 'manifestSha256': DIGEST}}
    request.update(over)
    return request


def subscription_observe(**over):
    request = {'action': 'observe', 'tenant': {'database': SCRATCH, 'host': 'tacme.example.test'},
               'attemptId': UUID_A, 'fence': 0}
    request.update(over)
    return request


def password_request(**over):
    request = {'action': 'set_admin_password', 'tenant': {'database': SCRATCH, 'host': 'tacme.example.test'},
               'login': 'admin@example.test', 'password': 'a long Passw0rd / with symbols'}
    request.update(over)
    return request


def status_request(**over):
    request = {'action': 'set_tenant_status', 'tenant': {'database': SCRATCH, 'host': 'tacme.example.test'},
               'status': 'suspended', 'reason': 'non_payment'}
    request.update(over)
    return request


def drop_request(**over):
    request = {'action': 'verify', 'dryRun': False, 'planDigest': DIGEST,
               'plan': {'schemaVersion': 1, 'requestId': UUID_A, 'controlTenantId': UUID_C, 'tenantId': 'acme', 'database': 'liwan_acme',
                        'filestore': 'liwan_acme', 'host': 'tacme.example.test', 'customerName': 'Acme / Trading', 'controlPlaneDatabase': 'liwan_control',
                        'restoreCopies': [SCRATCH], 'backupIds': [UUID_A, UUID_B]}}
    request.update(over)
    return request


def storage_request(**over):
    request = {'schemaVersion': 1, 'operation': 'ensure', 'tenantId': 'acme', 'database': 'liwan_acme', 'requestId': UUID_A}
    request.update(over)
    return request


def telephony_request(**over):
    operation = over.get('operation', 'ensure')
    request = {'schemaVersion': 1, 'operation': operation, 'tenantId': 'acme', 'requestId': UUID_A}
    if operation == 'ensure' and 'allocation' not in over:
        request['allocation'] = {'cellId': 'cell-1', 'cellHost': 'cell-1.pbx.example.test', 'domain': 'sip.acme.example.test'}
    request.update(over)
    return request


def telephony_purge_request(**over):
    return telephony_request(**{'operation': 'purge', 'database': 'liwan_acme', **over})


def offsite_request(**over):
    return {'action': 'purge', 'tenantId': 'acme', 'requestId': UUID_A, 'settleSeconds': 60, **over}


def arm_request(**over):
    operation = over.get('operation', 'arm')
    request = {'schemaVersion': 1, 'operation': operation, 'tenantId': 'acme', 'requestId': UUID_A}
    if operation != 'disarm':
        request.update({'controlTenantId': UUID_C, 'database': 'liwan_acme', 'offsitePrefix': 'acme'})
    request.update(over)
    return request


def tenant_backup_request(**over):
    return {'schemaVersion': 1, 'tenantId': 'acme', 'requestId': UUID_A, **over}


DEMO_HEX = '0123456789ab'
DEMO_DB = f'liwan_demo_{DEMO_HEX}'
DEMO_HOST = f'demo-{DEMO_HEX}.example.test'
DEMO_EXPIRY = '2026-12-22T01:00:00Z'


def demo_clone_request(**over):
    request = {'action': 'clone', 'database': DEMO_DB, 'host': DEMO_HOST, 'expires_at': DEMO_EXPIRY}
    request.update(over)
    return request


def demo_rotate_request(**over):
    return {'action': 'rotate_credentials', 'database': DEMO_DB, **over}


def demo_extend_request(**over):
    return {'action': 'extend', 'database': DEMO_DB, 'expires_at': DEMO_EXPIRY, **over}


def demo_drop_request(**over):
    return {'action': 'drop', 'database': DEMO_DB, **over}


def at(request, path, value):
    """A deep copy of the request with the value at `path` replaced (a key of None removes it)."""
    copy = json.loads(json.dumps(request))
    node = copy
    for key in path[:-1]:
        node = node[key]
    if value is DELETE:
        del node[path[-1]]
    else:
        node[path[-1]] = value
    return copy


DELETE = object()
TRAVERSAL = ('../x', 'a/b', 'a\\b', 'a\x00b', '..', '.', '/etc/passwd', 'x/../../y', '')

# (effect, request builder, path to an identifier field): every one is refused for each traversal value
IDENTIFIER_FIELDS = [
    ('odoo_effect', provision_request, path) for path in (
        ('job', 'requestId'), ('job', 'binding', 'tenantId'), ('job', 'binding', 'database'), ('job', 'binding', 'filestore'),
        ('job', 'catalog', 'version'), ('job', 'catalog', 'tier'), ('job', 'catalog', 'sourceSha256'), ('job', 'policy', 'modules', 0),
        ('businessKey',), ('payloadDigest',), ('host',), ('controlTenantId',), ('attemptId',))
] + [
    ('odoo_backup', backup_request, path) for path in (
        ('job', 'requestId'), ('job', 'binding', 'database'), ('businessKey',), ('payloadDigest',), ('attemptId',),
        ('authority', 'controlTenantId'), ('authority', 'backupId'), ('authority', 'manifestSha256'))
] + [
    ('odoo_backup', restore_request, path) for path in (
        ('job', 'approvalId'), ('job', 'backup', 'backupId'), ('job', 'backup', 'databaseSha256'), ('authority', 'targetDatabase'),
        ('authority', 'approvalId'), ('authority', 'backupId'), ('commercial', 'revisionId'), ('commercial', 'digest'))
] + [
    ('subscription_effect', subscription_request, path) for path in (
        ('tenant', 'database'), ('tenant', 'host'), ('order_id',), ('operation_id',), ('target_revision_id',),
        ('entitlement', 'digest'), ('entitlement', 'modules', 0), ('branches', 'archive', 0), ('branches', 'apply', 0, 'branch_id'),
        ('post_trial_digest',), ('post_trial_modules', 0), ('attemptId',), ('commercial_valid_until',),
        ('restore', 'requestId'), ('restore', 'backupId'), ('restore', 'approvalId'), ('restore', 'digest'), ('restore', 'manifestSha256'))
] + [
    ('admin_password_effect', password_request, path) for path in (('tenant', 'database'), ('tenant', 'host'))
] + [
    ('tenant_status_effect', status_request, path) for path in (('tenant', 'database'), ('tenant', 'host'))
] + [
    ('tenant_drop_effect', drop_request, path) for path in (
        ('planDigest',), ('plan', 'requestId'), ('plan', 'controlTenantId'), ('plan', 'tenantId'), ('plan', 'database'), ('plan', 'filestore'),
        ('plan', 'host'), ('plan', 'controlPlaneDatabase'), ('plan', 'restoreCopies', 0), ('plan', 'backupIds', 0), ('action',))
] + [
    ('tenant_storage_effect', storage_request, path) for path in (('tenantId',), ('database',), ('requestId',), ('operation',), ('schemaVersion',))
] + [
    ('tenant_telephony_effect', telephony_request, path) for path in (
        ('tenantId',), ('requestId',), ('operation',), ('schemaVersion',),
        ('allocation', 'cellId'), ('allocation', 'cellHost'), ('allocation', 'domain'), ('allocation', 'staticIp'))
] + [
    ('tenant_telephony_effect', telephony_purge_request, path) for path in (('tenantId',), ('requestId',), ('database',))
] + [
    ('tenant_offsite_purge_effect', offsite_request, path) for path in (('tenantId',), ('requestId',), ('action',))
] + [
    ('tenant_deletion_arm_effect', arm_request, path) for path in (
        ('tenantId',), ('requestId',), ('operation',), ('schemaVersion',), ('controlTenantId',), ('database',), ('offsitePrefix',))
] + [
    ('tenant_deletion_arm_effect', lambda: arm_request(operation='disarm'), path) for path in (('tenantId',), ('requestId',), ('operation',), ('schemaVersion',))
] + [
    ('tenant_backup_effect', tenant_backup_request, path) for path in (('tenantId',), ('requestId',), ('schemaVersion',))
] + [
    ('provision_cleanup_effect', cleanup_request, path) for path in (
        ('action',), ('job', 'requestId'), ('job', 'binding', 'tenantId'), ('job', 'binding', 'database'), ('job', 'binding', 'filestore'),
        ('businessKey',), ('payloadDigest',), ('host',), ('controlTenantId',), ('attemptId',))
] + [
    ('demo_effect', demo_clone_request, path) for path in (('action',), ('database',), ('host',), ('expires_at',))
] + [
    ('demo_effect', demo_rotate_request, path) for path in (('action',), ('database',))
] + [
    ('demo_effect', demo_extend_request, path) for path in (('action',), ('database',), ('expires_at',))
] + [
    ('demo_effect', demo_drop_request, path) for path in (('action',), ('database',))
]

VALID = [
    ('odoo_effect', provision_request()),
    ('odoo_effect', provision_request(action='observe', attemptId=DELETE, fence=DELETE)),
    ('odoo_effect', at(provision_request(), ('admin',), {'name': 'A', 'login': 'a@b.test'})),
    ('odoo_effect', founding_request()),
    ('odoo_effect', founding_request(action='observe')),
    ('odoo_effect', at(founding_request(), ('founding', 'profile'), {})),
    ('odoo_effect', at(at(founding_request(), ('founding', 'profile'), DELETE), ('founding', 'logo'), DELETE)),
    ('odoo_effect', largest_provision_request()),
    ('odoo_backup', backup_request()),
    ('odoo_backup', at(backup_request(action='observe'), ('authority', 'manifestSha256'), DELETE)),
    ('odoo_backup', backup_request(action='reconcile')),
    ('odoo_backup', restore_request()),
    ('odoo_backup', restore_request(action='reconcile')),
    ('odoo_backup', at(restore_request(), ('commercial',), DELETE)),
    ('subscription_effect', subscription_request()),
    ('subscription_effect', subscription_request(previous_revision_id=UUID_A, trial_ends_at=None, ai_push=True, ai_expected_post_trial_digest=DIGEST,
                                                 recoverable_predecessors=[{'revision_id': UUID_A, 'digest': DIGEST}])),
    ('subscription_effect', subscription_observe()),
    ('subscription_effect', subscription_observe(quiet=True)),
    ('subscription_effect', subscription_observe(restore=subscription_request()['restore'])),
    ('admin_password_effect', password_request()),
    ('tenant_status_effect', status_request()),
    ('tenant_status_effect', status_request(status='active', reason=None)),
] + [('tenant_drop_effect', drop_request(action=stage)) for stage in schema.DROP_STAGES] + [
    ('tenant_drop_effect', drop_request(action='drop_database', dryRun=True)),
    ('tenant_drop_effect', at(drop_request(), ('dryRun',), DELETE)),
] + [('tenant_storage_effect', storage_request(operation=operation)) for operation in ('ensure', 'verify', 'rotate')] + [
    ('tenant_telephony_effect', telephony_request()),
    ('tenant_telephony_effect', telephony_request(allocation={'cellId': 'cell-1', 'cellHost': 'cell-1.pbx.example.test',
                                                              'domain': 'sip.acme.example.test', 'staticIp': None})),
    ('tenant_telephony_effect', telephony_request(allocation={'cellId': 'cell-1', 'cellHost': 'cell-1.pbx.example.test',
                                                              'domain': 'sip.acme.example.test', 'staticIp': '198.51.100.24'})),
] + [('tenant_telephony_effect', telephony_request(operation=operation)) for operation in ('verify', 'suspend', 'resume', 'drop')] + [
    ('tenant_telephony_effect', telephony_purge_request()),
    ('tenant_telephony_effect', telephony_purge_request(dryRun=True)),
    ('tenant_offsite_purge_effect', offsite_request()),
    ('tenant_offsite_purge_effect', offsite_request(dryRun=True, settleSeconds=0)),
    ('tenant_deletion_arm_effect', arm_request()),
    ('tenant_deletion_arm_effect', arm_request(operation='status')),
    ('tenant_deletion_arm_effect', arm_request(operation='disarm')),
    ('tenant_backup_effect', tenant_backup_request()),
    ('provision_cleanup_effect', cleanup_request()),
    ('provision_cleanup_effect', cleanup_request(dryRun=True)),
    ('provision_cleanup_effect', founded_cleanup_request()),
    ('demo_effect', demo_clone_request()),
    ('demo_effect', demo_clone_request(login='visitor@company.sa', admin_name='أحمد', company_name='شركة المدار')),
    ('demo_effect', demo_clone_request(expires_at='2026-12-22T01:00:00.123456Z')),
    ('demo_effect', demo_rotate_request()),
    ('demo_effect', demo_extend_request()),
    ('demo_effect', demo_drop_request()),
]


def drop_marked(request):
    """Fixtures mark a key to remove with the DELETE sentinel; the JSON round trip of `at` cannot carry it."""
    if not isinstance(request, dict):
        return request
    return {key: drop_marked(value) for key, value in request.items() if value is not DELETE}


class RequestSchemaTests(unittest.TestCase):
    def accepts(self, effect, request):
        schema.validate(effect, drop_marked(request))

    def refuses(self, effect, request):
        with self.assertRaises(schema.SchemaError):
            schema.validate(effect, drop_marked(request))

    def test_every_request_shape_the_control_plane_sends_passes(self):
        for index, (effect, request) in enumerate(VALID):
            with self.subTest(effect=effect, index=index):
                self.accepts(effect, request)

    def test_subscription_compiler_version_accepts_data_labels_and_integers(self):
        for value in ('commercial-compiler/5', 'commercial-compiler/2', 'commercial-compiler/4',
                      '1', 'test', 'a' * 64, 'a' * 62 + '/5', 0, 1, schema.MAX_SAFE_INTEGER):
            with self.subTest(value=value):
                self.accepts('subscription_effect', at(subscription_request(), ('entitlement', 'compiler_version'), value))

    def test_subscription_compiler_version_accepts_current_contract_version(self):
        root = Path(__file__).resolve().parents[2]
        source = (root / 'packages/commercial-contracts/src/commercial/entitlements.ts').read_text(encoding='utf-8')
        match = re.search(r"^export const COMPILER_VERSION = '([^']+)'", source, re.MULTILINE)
        self.assertIsNotNone(match, 'COMPILER_VERSION export not found in entitlements.ts')
        self.accepts('subscription_effect', at(subscription_request(), ('entitlement', 'compiler_version'), match.group(1)))

    def test_subscription_compiler_version_refuses_invalid_labels_and_types(self):
        for value in ('../x', 'a/..', 'commercial-compiler/..', '/commercial-compiler/5',
                      'commercial-compiler/', 'commercial-compiler/5/extra', 'a//b',
                      '-a', '_a', '.a', 'a\\b', 'a\x00b',
                      'a\nb', 'a\rb', 'a\tb', 'a\x1fb', 'a\x7fb',
                      '', '.', '..', 'a' * 65, -1, True, False, None, 1.0, 1.5,
                      'commercial-compiler/٥', schema.MAX_SAFE_INTEGER + 1):
            with self.subTest(value=value):
                self.refuses('subscription_effect', at(subscription_request(), ('entitlement', 'compiler_version'), value))

    def test_the_effects_are_exactly_the_gates(self):
        self.assertEqual(set(gate.EFFECTS), set(schema.SCHEMAS))

    def test_the_drop_stages_are_the_effects_own(self):
        from tools.shared_saas_lifecycle import tenant_drop_effect
        self.assertEqual(tuple(tenant_drop_effect.STAGES), schema.DROP_STAGES)

    def test_traversal_and_separators_are_refused_in_every_identifier_field(self):
        for effect, build, path in IDENTIFIER_FIELDS:
            for value in TRAVERSAL:
                with self.subTest(effect=effect, path=path, value=value):
                    self.refuses(effect, at(build(), path, value))

    def test_a_double_dot_component_or_slash_hidden_inside_a_longer_value_is_refused(self):
        for value in (UUID_A + '/..', '../' + UUID_A, UUID_A + '\\', 'liwan_scratch_' + 'b' * 31 + '/'):
            self.refuses('odoo_backup', at(restore_request(), ('authority', 'targetDatabase'), value))
            self.refuses('odoo_backup', at(restore_request(), ('authority', 'backupId'), value))

    def test_an_unknown_top_level_or_nested_key_is_refused(self):
        for effect, build in (('odoo_effect', provision_request), ('odoo_backup', backup_request), ('odoo_backup', restore_request),
                              ('subscription_effect', subscription_request), ('admin_password_effect', password_request),
                              ('tenant_status_effect', status_request), ('tenant_drop_effect', drop_request),
                              ('tenant_storage_effect', storage_request), ('tenant_telephony_effect', telephony_purge_request),
                              ('tenant_offsite_purge_effect', offsite_request), ('tenant_backup_effect', tenant_backup_request),
                              ('demo_effect', demo_clone_request), ('demo_effect', demo_drop_request),
                              ('provision_cleanup_effect', cleanup_request)):
            with self.subTest(effect=effect):
                self.refuses(effect, {**build(), 'extra': 1})
                self.refuses(effect, {**build(), 'config': {}})
        self.refuses('odoo_effect', at(provision_request(), ('job', 'extra'), 1))
        self.refuses('odoo_effect', at(provision_request(), ('job', 'binding', 'extra'), 1))
        self.refuses('odoo_effect', at(provision_request(), ('admin', 'extra'), 1))
        self.refuses('odoo_backup', at(backup_request(), ('authority', 'actor', 'extra'), 1))
        self.refuses('subscription_effect', at(subscription_request(), ('tenant', 'extra'), 1))
        self.refuses('subscription_effect', at(subscription_request(), ('entitlement', 'extra'), 1))
        self.refuses('subscription_effect', at(subscription_request(), ('branches', 'extra'), 1))
        self.refuses('tenant_drop_effect', at(drop_request(), ('plan', 'extra'), 1))

    def test_a_missing_required_key_is_refused(self):
        for effect, build, path in (('odoo_effect', provision_request, ('host',)), ('odoo_effect', provision_request, ('job', 'policy')),
                                    ('odoo_backup', backup_request, ('authority',)), ('odoo_backup', restore_request, ('authority', 'targetDatabase')),
                                    ('subscription_effect', subscription_request, ('tenant',)), ('subscription_effect', subscription_request, ('attemptId',)),
                                    ('admin_password_effect', password_request, ('password',)), ('tenant_status_effect', status_request, ('reason',)),
                                    ('tenant_drop_effect', drop_request, ('plan',)), ('tenant_storage_effect', storage_request, ('operation',)),
                                    ('tenant_storage_effect', storage_request, ('requestId',)),
                                    ('tenant_telephony_effect', telephony_purge_request, ('database',)),
                                    ('tenant_offsite_purge_effect', offsite_request, ('tenantId',)),
                                    ('tenant_offsite_purge_effect', offsite_request, ('requestId',)),
                                    ('tenant_offsite_purge_effect', offsite_request, ('settleSeconds',)),
                                    ('tenant_backup_effect', tenant_backup_request, ('tenantId',)),
                                    ('tenant_backup_effect', tenant_backup_request, ('requestId',)),
                                    ('demo_effect', demo_clone_request, ('host',)),
                                    ('demo_effect', demo_clone_request, ('expires_at',)),
                                    ('demo_effect', demo_extend_request, ('expires_at',)),
                                    ('demo_effect', demo_drop_request, ('database',)),
                                    *(('provision_cleanup_effect', cleanup_request, (key,)) for key in cleanup_request())):
            with self.subTest(effect=effect, path=path):
                self.refuses(effect, at(build(), path, DELETE))
        reconfigure = subscription_request()
        for key in ('order_id', 'entitlement', 'branches', 'target_revision_id', 'operation_id', 'previous_revision_id'):
            self.refuses('subscription_effect', at(reconfigure, (key,), DELETE))

    def test_wrong_types_are_refused(self):
        for effect, build, path, value in (
                ('odoo_effect', provision_request, ('fence',), '7'), ('odoo_effect', provision_request, ('fence',), True),
                ('odoo_effect', provision_request, ('fence',), -1), ('odoo_effect', provision_request, ('fence',), 1.5),
                ('odoo_effect', provision_request, ('job', 'binding', 'registryRevision'), 0),
                ('odoo_effect', provision_request, ('job', 'policy', 'features'), []), ('odoo_effect', provision_request, ('job', 'policy', 'modules'), []),
                ('odoo_effect', provision_request, ('job', 'policy', 'features', 'x.y'), 'yes'),
                ('odoo_effect', provision_request, ('action',), 'drop'), ('odoo_effect', provision_request, ('admin',), 'root'),
                ('odoo_backup', backup_request, ('authority', 'actor', 'actorUid'), '1'), ('odoo_backup', backup_request, ('authority', 'actor', 'actorUid'), 0),
                ('odoo_backup', backup_request, ('job', 'operation'), 'drop'), ('odoo_backup', restore_request, ('job', 'backup', 'consistency'), 'maybe'),
                ('subscription_effect', subscription_request, ('excess_settle',), False),
                ('subscription_effect', subscription_request, ('accept_application_excess',), False), ('subscription_effect', subscription_request, ('trial_ends_at',), 'tomorrow'),
                ('subscription_effect', subscription_request, ('branches', 'apply'), {}), ('subscription_effect', subscription_request, ('entitlement', 'features'), []),
                ('subscription_effect', subscription_request, ('entitlement', 'compiler_version'), True),
                ('subscription_effect', subscription_request, ('commercial_valid_until_revision',), -1),
                ('admin_password_effect', password_request, ('password',), 123), ('admin_password_effect', password_request, ('password',), 'x\x00y' * 6),
                ('tenant_status_effect', status_request, ('status',), 'deleted'), ('tenant_status_effect', status_request, ('reason',), 'because'),
                ('tenant_drop_effect', drop_request, ('dryRun',), 'false'), ('tenant_drop_effect', drop_request, ('dryRun',), 0),
                ('tenant_drop_effect', drop_request, ('plan', 'schemaVersion'), 2), ('tenant_drop_effect', drop_request, ('plan', 'restoreCopies'), 'x'),
                ('tenant_drop_effect', drop_request, ('action',), 'drop_everything'),
                ('tenant_storage_effect', storage_request, ('operation',), 'destroy'), ('tenant_storage_effect', storage_request, ('schemaVersion',), 2),
                ('tenant_storage_effect', storage_request, ('tenantId',), '../acme'), ('tenant_storage_effect', storage_request, ('tenantId',), 'Acme'),
                ('tenant_storage_effect', storage_request, ('requestId',), 'not-a-uuid'),
                ('tenant_telephony_effect', telephony_purge_request, ('dryRun',), 'true'),
                ('tenant_telephony_effect', telephony_purge_request, ('database',), 'Liwan_Acme'),
                ('tenant_offsite_purge_effect', offsite_request, ('requestId',), 'not-a-uuid'),
                ('tenant_offsite_purge_effect', offsite_request, ('requestId',), UUID_A.upper()),
                ('tenant_deletion_arm_effect', arm_request, ('operation',), 'drop'),
                ('tenant_deletion_arm_effect', arm_request, ('schemaVersion',), 2),
                ('tenant_deletion_arm_effect', arm_request, ('tenantId',), '../acme'),
                ('tenant_deletion_arm_effect', arm_request, ('offsitePrefix',), 'a/b'),
                ('tenant_deletion_arm_effect', arm_request, ('database',), 'Liwan_Acme'),
                ('tenant_deletion_arm_effect', arm_request, ('controlTenantId',), 'not-a-uuid'),
                ('tenant_deletion_arm_effect', arm_request, ('requestId',), 'not-a-uuid'),
                ('tenant_offsite_purge_effect', offsite_request, ('settleSeconds',), -1),
                ('tenant_offsite_purge_effect', offsite_request, ('settleSeconds',), 3601),
                ('tenant_offsite_purge_effect', offsite_request, ('settleSeconds',), True),
                ('tenant_offsite_purge_effect', offsite_request, ('settleSeconds',), 1.5),
                ('tenant_offsite_purge_effect', offsite_request, ('dryRun',), 'false'),
                ('tenant_offsite_purge_effect', offsite_request, ('action',), 'drop'),
                ('demo_effect', demo_clone_request, ('action',), 'wipe'),
                ('demo_effect', demo_clone_request, ('database',), SCRATCH),
                ('demo_effect', demo_clone_request, ('host',), 'demo-fedcba987654.example.test'),
                ('demo_effect', demo_clone_request, ('expires_at',), '2026-02-31T00:00:00Z'),
                ('demo_effect', demo_clone_request, ('login',), 'not-an-email'),
                ('demo_effect', demo_clone_request, ('admin_name',), '   '),
                ('demo_effect', demo_drop_request, ('database',), 'liwan_acme'),
                ('demo_effect', demo_drop_request, ('database',), 'liwan_demo_template_' + 'a' * 16 + '_' + 'b' * 16)):
            with self.subTest(effect=effect, path=path, value=value):
                self.refuses(effect, at(build(), path, value))
        self.refuses('odoo_effect', [])
        self.refuses('odoo_effect', 'x')
        self.refuses('odoo_backup', {})

    def test_the_provision_cleanup_accepts_only_the_scratch_workspace_of_its_own_job(self):
        for name in ('liwan_acme', DEMO_DB, 'odoo19', 'liwan_dev', 'postgres', SCRATCH[:-1], SCRATCH + '0', SCRATCH.upper()):
            binding = {**BINDING, 'database': name, 'filestore': name}
            with self.subTest(name=name):
                self.refuses('provision_cleanup_effect', cleanup_request(job={**cleanup_request()['job'], 'binding': binding}))
        self.refuses('provision_cleanup_effect', at(cleanup_request(), ('job', 'binding', 'filestore'), 'liwan_scratch_' + 'c' * 32))
        for key, value in (('database', SCRATCH), ('admin', provision_request()['admin']), ('companyName', 'Acme'), ('founding', {}), ('dryRun', 1)):
            with self.subTest(key=key):
                self.refuses('provision_cleanup_effect', cleanup_request(**{key: value}))
        for operation in ('backup', 'restore'):
            self.refuses('provision_cleanup_effect', at(cleanup_request(), ('job', 'operation'), operation))

    def test_a_founded_cleanup_carries_the_proof_of_its_own_attempt(self):
        self.refuses('provision_cleanup_effect', at(founded_cleanup_request(), ('foundingExecution',), DELETE))
        self.refuses('provision_cleanup_effect', at(founded_cleanup_request(), ('foundingExecution', 'binding', 'attempt_id'), UUID_C))
        self.refuses('provision_cleanup_effect', founded_cleanup_request(fence=8))
        self.refuses('provision_cleanup_effect', cleanup_request(foundingExecution=founded_cleanup_request()['foundingExecution']))

    def test_tenant_storage_request_cannot_name_a_resource(self):
        for key in ('bucket', 'bucketName', 'user', 'policy', 'endpointUrl', 'keyId'):
            with self.subTest(key=key):
                self.refuses('tenant_storage_effect', {**storage_request(), key: 'lw-0123456789abcdef01234567'})

    def test_tenant_telephony_allocation_accepts_cell_assignment_and_refuses_legacy_ports_or_bad_ips(self):
        base_alloc = telephony_request()['allocation']
        self.accepts('tenant_telephony_effect', telephony_request(allocation={**base_alloc, 'staticIp': '203.0.113.10'}))
        self.accepts('tenant_telephony_effect', telephony_request(allocation={**base_alloc, 'staticIp': None}))
        self.refuses('tenant_telephony_effect', at(telephony_request(), ('allocation',), DELETE))
        self.refuses('tenant_telephony_effect', telephony_request(operation='verify', allocation=base_alloc))
        self.refuses('tenant_telephony_effect', {**telephony_request(), 'extra': 1})
        self.refuses('tenant_telephony_effect', telephony_request(allocation={'host': 'acme.example.test', 'sipPort': 5060,
                                                                              'rtpStart': 40100, 'rtpEnd': 40200}))
        for legacy in ({'sipPort': 5060}, {'rtpStart': 40100}, {'rtpEnd': 40200}, {'host': 'acme.example.test'}):
            with self.subTest(legacy=legacy):
                self.refuses('tenant_telephony_effect', telephony_request(allocation={**base_alloc, **legacy}))
        for bad_cell_id in ('Cell-1', '1cell', 'cell_1', 'a' * 33, ''):
            with self.subTest(cellId=bad_cell_id):
                self.refuses('tenant_telephony_effect', telephony_request(allocation={**base_alloc, 'cellId': bad_cell_id}))
        for bad_ip in ('127.0.0.1', '127.10.0.1', '0.0.0.0', '::1', '2001:db8::1', '256.1.1.1',
                       '198.51.100.24/32', '198.51.100.024', '198.51.100.24 ', '', 123, True):
            with self.subTest(staticIp=bad_ip):
                self.refuses('tenant_telephony_effect', telephony_request(allocation={**base_alloc, 'staticIp': bad_ip}))

    def test_the_telephony_purge_always_names_a_database_and_no_other_operation_may(self):
        self.accepts('tenant_telephony_effect', telephony_purge_request())
        self.refuses('tenant_telephony_effect', at(telephony_purge_request(), ('database',), DELETE))
        self.refuses('tenant_telephony_effect', telephony_purge_request(allocation=telephony_request()['allocation']))
        for operation in ('ensure', 'verify', 'suspend', 'resume', 'drop'):
            with self.subTest(operation=operation):
                self.refuses('tenant_telephony_effect', telephony_request(operation=operation, database='liwan_acme'))
                self.refuses('tenant_telephony_effect', telephony_request(operation=operation, dryRun=True))

    def test_the_arm_request_carries_exactly_the_keys_of_its_operation(self):
        # `disarm` names the tenant and the request only; `arm` and `status` carry the whole binding; nothing else, and no config
        self.refuses('tenant_deletion_arm_effect', {**arm_request(operation='disarm'), 'database': 'liwan_acme'})
        self.refuses('tenant_deletion_arm_effect', {**arm_request(), 'armedAt': 1})
        self.refuses('tenant_deletion_arm_effect', {**arm_request(), 'config': {}})
        self.refuses('tenant_deletion_arm_effect', {**arm_request(operation='status'), 'dryRun': True})

    def test_the_offsite_purge_request_cannot_name_a_bucket_or_a_key(self):
        for key in ('bucket', 'endpoint', 'accessKey', 'secretKey', 'storeRoot', 'prefix'):
            with self.subTest(key=key):
                self.refuses('tenant_offsite_purge_effect', {**offsite_request(), key: 'x'})

    def test_oversize_values_are_refused(self):
        for effect, build, path, value in (
                ('odoo_effect', provision_request, ('host',), 'a' * 300), ('odoo_effect', provision_request, ('companyName',), 'c' * 513),
                ('odoo_effect', provision_request, ('admin', 'login'), 'l' * 257), ('odoo_effect', provision_request, ('job', 'policy', 'modules'), ['liwan_core'] * 2),
                ('odoo_effect', provision_request, ('job', 'policy', 'modules'), ['liwan_m%d' % n for n in range(1025)]),
                ('odoo_backup', backup_request, ('authority', 'actor', 'issuer'), 'i' * 257),
                ('subscription_effect', subscription_request, ('branches', 'archive'), [UUID_A] * 257),
                ('subscription_effect', subscription_request, ('entitlement', 'features'), {'k%d.x' % n: 1 for n in range(257)}),
                ('subscription_effect', subscription_request, ('admin_login',), 'l' * 255),
                ('subscription_effect', subscription_request, ('branches', 'apply', 0, 'name'), 'n' * 121),
                ('admin_password_effect', password_request, ('password',), 'p' * 257), ('admin_password_effect', password_request, ('login',), 'l' * 257),
                ('tenant_drop_effect', drop_request, ('plan', 'customerName'), 'c' * 201),
                ('tenant_drop_effect', drop_request, ('plan', 'backupIds'), [UUID_A] * 2)):
            with self.subTest(effect=effect, path=path):
                self.refuses(effect, at(build(), path, value))

    def test_free_text_fields_may_hold_a_slash_but_not_a_control_character(self):
        self.accepts('odoo_backup', at(backup_request(), ('authority', 'actor', 'issuer'), 'https://issuer.example.test/realm'))
        self.accepts('tenant_drop_effect', at(drop_request(), ('plan', 'customerName'), 'A/B \\ C'))
        self.accepts('odoo_effect', at(provision_request(), ('companyName',), 'Acme / Trading'))
        for effect, build, path in (('odoo_backup', backup_request, ('authority', 'actor', 'issuer')), ('tenant_drop_effect', drop_request, ('plan', 'customerName')),
                                    ('odoo_effect', provision_request, ('companyName',)), ('odoo_effect', provision_request, ('admin', 'login')),
                                    ('subscription_effect', subscription_request, ('admin_login',))):
            for value in ('a\x00b', 'a\nb', 'a\x1bb'):
                with self.subTest(path=path, value=value):
                    self.refuses(effect, at(build(), path, value))

    def test_the_business_key_must_be_the_exact_shape_the_control_plane_builds(self):
        for value in ('["shared-v1","acme","provision","initial"] ', '["shared-v1","a/b","provision","initial"]', '["shared-v1","acme","drop","initial"]',
                      '["shared-v1","acme","provision","../x"]', 'shared-v1', '["shared-v1","acme","backup","' + UUID_A + '"],1'):
            with self.subTest(value=value):
                self.refuses('odoo_effect', at(provision_request(), ('businessKey',), value))

    def test_the_job_decides_the_authority_shape_of_the_backup_effect(self):
        self.refuses('odoo_backup', {**backup_request(), 'authority': restore_request()['authority']})
        self.refuses('odoo_backup', {**restore_request(), 'authority': backup_request()['authority']})
        self.refuses('odoo_backup', at(backup_request(), ('job', 'operation'), 'provision'))
        self.refuses('odoo_backup', {**backup_request(), 'commercial': restore_request()['commercial']})

    def test_demo_effect_schema_enforces_regex_lock_hex_match_and_no_input_secrets(self):
        for bad_db in (SCRATCH, 'liwan_acme', 'postgres', 'liwan_demo_' + 'a' * 11, 'liwan_demo_' + 'A' * 12,
                       'liwan_demo_template_' + 'a' * 16 + '_' + 'b' * 16):
            self.refuses('demo_effect', demo_drop_request(database=bad_db))
            self.refuses('demo_effect', demo_rotate_request(database=bad_db))
        self.refuses('demo_effect', demo_clone_request(host='demo-fedcba987654.example.test'))
        self.refuses('demo_effect', demo_clone_request(host=f'demo-{DEMO_HEX}.localhost'))
        self.refuses('demo_effect', demo_clone_request(password='not-allowed'))
        self.refuses('demo_effect', demo_clone_request(device_token='not-allowed'))
        self.refuses('demo_effect', demo_rotate_request(host=DEMO_HOST))
        self.refuses('demo_effect', demo_drop_request(expires_at=DEMO_EXPIRY))
        self.refuses('demo_effect', demo_extend_request(expires_at='2026-12-22T01:00:00+00:00'))


# (path in the founding request, values refused there)
FOUNDING_REFUSALS = [
    (('founding',), (None, [], 'x', {}, {'profile': {}})),
    (('founding', 'supportAccount'), (DELETE, None, [], {}, {'name': 'Team'}, {'login': 'team@liwan.test'})),
    (('founding', 'supportAccount', 'name'), ('', '   ', 'n' * 121, 'a\nb', 7, None)),
    (('founding', 'supportAccount', 'login'), (
        '', 'team', 'Team@liwan.test', 'team@LIWAN.test', 'team@liwan', '@liwan.test', 'team@', 'a@b@liwan.test', 'a b@liwan.test',
        ' team@liwan.test', 'team@liwan..test', 'team@liwan.test\n', 't' * 90 + '@liwan.test', 7, None)),
    (('founding', 'profile'), (None, [], 'x')),
    (('founding', 'profile', 'email'), ('', 'info', 'info@almadar', 'a b@almadar.test', 'i' * 244 + '@almadar.test', 7, None)),
    *((('founding', 'profile', name), ('', 'x' * 256, 'a\nb', 'a\x00b', 7, True, None, ['x'], {'x': 1})) for name in (
        'legalName', 'taxNumber', 'commercialRegistration', 'street', 'street2', 'city', 'zip', 'phone', 'website')),
    (('founding', 'logo'), (None, [], {}, {'contentType': 'image/png'}, {'dataBase64': 'iVBORw0KGgo='})),
    (('founding', 'logo', 'contentType'), ('image/svg+xml', 'image/PNG', 'png', '', None)),
    (('founding', 'logo', 'dataBase64'), (
        '', 'iVBORw0KGgo', 'iVBORw0KGgp=', 'iVBORw0K Ggo=', 'iVBORw0KGgo=\n', 'iVBORw0K-_o=', 'صورة', '=', 7, None,
        # one byte over 512 KiB decoded, in exactly the allowed number of characters; then one group of characters more
        'A' * schema.MAX_FOUNDING_LOGO_ENCODED, 'A' * (schema.MAX_FOUNDING_LOGO_ENCODED + 4))),
    (('job', 'foundingSha256'), (DELETE, None, 'A' * 64, 'a' * 63, 7)),
]


class FoundingSchemaTests(GateCase):
    """The founding payload of a provision: refused by the schema, so by the gate, before the effect starts."""

    def setUp(self):
        super().setUp()
        self.effects = {name: 'measure' for name in gate.EFFECTS}

    def refuses(self, request):
        with self.assertRaises(schema.SchemaError):
            schema.validate('odoo_effect', request)

    def test_cleaned_observation_requires_exact_proof_and_never_allows_apply(self):
        request = founding_request()
        del request['founding']
        self.refuses(request)
        request['action'] = 'observe'
        schema.validate('odoo_effect', request)
        self.refuses(at(request, ('foundingExecution',), DELETE))
        self.refuses(at(request, ('foundingExecution', 'binding', 'attempt_id'), UUID_C))

    def test_every_malformed_or_oversized_value_is_refused(self):
        for path, values in FOUNDING_REFUSALS:
            for index, value in enumerate(values):
                with self.subTest(path=path, index=index):
                    self.refuses(at(founding_request(), path, value))

    def test_an_unknown_key_is_refused_at_every_level(self):
        for path in ((), ('supportAccount',), ('profile',), ('logo',)):
            for key in ('groups', 'group_ids', 'role', 'password', 'vatRegistered', 'companyName', 'country'):
                with self.subTest(path=path, key=key):
                    self.refuses(at(founding_request(), ('founding', *path, key), 'x'))

    def test_the_payload_and_its_digest_travel_together(self):
        self.refuses(at(founding_request(), ('founding',), DELETE))
        self.refuses(at(provision_request(), ('job', 'foundingSha256'), DIGEST))
        self.refuses(provision_request(foundingSha256=DIGEST))

    def test_the_team_login_is_never_the_administrators_whatever_the_case(self):
        for login in ('team@liwan.test', 'TEAM@Liwan.test', ' team@liwan.test '):
            with self.subTest(login=login):
                self.refuses(at(founding_request(), ('admin', 'login'), login))

    def test_only_a_provision_carries_founding(self):
        founding = founding_request()['founding']
        for effect, request in VALID:
            if effect != 'odoo_effect':
                with self.subTest(effect=effect), self.assertRaises(schema.SchemaError):
                    schema.validate(effect, {**drop_marked(request), 'founding': founding})

    def test_the_reportable_names_are_the_wire_fields_and_the_vat_registration(self):
        self.assertEqual(set(schema.FOUNDING_SKIPPABLE), {*founding_request()['founding']['profile'], 'logo', 'vatRegistered'})

    def test_the_gate_starts_nothing_for_a_refused_founding(self):
        started = []

        def argv(module):
            started.append(module)
            return self.argv(module)
        for path, value in ((('founding', 'supportAccount', 'login'), 'admin@example.test'), (('founding', 'profile', 'role'), 'system_admin'),
                            (('founding', 'logo', 'dataBase64'), 'A' * schema.MAX_FOUNDING_LOGO_ENCODED), (('job', 'foundingSha256'), DELETE)):
            with self.subTest(path=path):
                conn = self.connect({'effect': 'odoo_effect'}, None, validator=schema.validate, argv=argv)
                conn.feed(json.dumps(at(founding_request(), path, value)).encode() + b'\n')
                lines, code = conn.finish()
                self.assertEqual(([{'error_code': 'request_invalid'}, {'exit': 2}], 2), (lines, code))
        self.assertEqual(started, [])


class RequestSizeTests(GateCase):
    """One effect may receive a line above 64 KiB; the limit follows the effect's name, never the request."""

    def setUp(self):
        super().setUp()
        self.effects = {name: 'measure' for name in gate.EFFECTS}

    def answer(self, effect, line, **kwargs):
        conn = self.connect({'effect': effect}, None, **kwargs)
        conn.feed(line)
        return conn.finish()

    def padded(self, size):
        return b'{"a":"' + b'x' * (size - len(b'{"a":""}')) + b'"}\n'

    def test_the_largest_request_the_schema_accepts_reaches_the_effect_whole(self):
        request = largest_provision_request()
        lines, code = self.answer('odoo_effect', json.dumps(request, ensure_ascii=False).encode() + b'\n', validator=schema.validate)
        self.assertEqual(code, 0)
        self.assertEqual(lines[0]['request'], hashlib.sha256(json.dumps(request, sort_keys=True).encode()).hexdigest())
        # What the effect reads is longer than what the gate read (escaped text and the config) and still fits the effect's own limit.
        self.assertLessEqual(lines[0]['size'], schema.ODOO_EFFECT_MAX_REQUEST)

    def test_only_the_provision_effect_may_exceed_64_kib_and_never_1_mib(self):
        self.assertEqual((gate.MAX_REQUEST, gate.LARGE_REQUESTS), (64 * 1024, {'odoo_effect': 1024 * 1024}))
        for effect in gate.EFFECTS:
            limit = gate.LARGE_REQUESTS.get(effect, gate.MAX_REQUEST)
            scope = {gate.BACKUP_EFFECT: gate.BACKUP_SCOPE, gate.OFFSITE_EFFECT: gate.NETWORK_SCOPE}.get(effect, gate.LOCAL_SCOPE)
            for size, refused in ((limit, False), (limit + 1, True)):
                with self.subTest(effect=effect, size=size):
                    lines, _code = self.answer(effect, self.padded(size), scope=scope)
                    self.assertEqual(lines[0].get('error_code') == 'request_invalid', refused)


class GateRequestSchemaTests(GateCase):
    """The schema runs inside the gate, after the head and before the deletion switch, the config and the start of the effect."""

    def setUp(self):
        super().setUp()
        self.effects = {name: 'echo' for name in gate.EFFECTS}

    def refused(self, head, request):
        lines, code = self.converse(head, request, validator=schema.validate)
        self.assertEqual([{'error_code': 'request_invalid'}, {'exit': 2}], lines)
        self.assertEqual(2, code)

    def test_a_traversal_in_an_identifier_never_starts_the_effect(self):
        self.refused({'effect': 'odoo_backup'}, at(backup_request(), ('authority', 'backupId'), '../../../etc'))
        self.refused({'effect': 'tenant_drop_effect'}, at(drop_request(dryRun=True), ('plan', 'backupIds', 0), '../x'))

    def test_an_unknown_key_is_refused(self):
        self.refused({'effect': 'tenant_status_effect'}, {**status_request(), 'composeFile': '/tmp/evil.yml'})

    def test_quiet_belongs_to_an_observation_and_is_only_ever_true(self):
        self.refused({'effect': 'subscription_effect'}, drop_marked(subscription_request(quiet=True)))
        for value in (False, None, 1, 'true'):
            with self.subTest(value=value):
                self.refused({'effect': 'subscription_effect'}, subscription_observe(quiet=value))

    def test_the_schema_runs_before_the_deletion_switch(self):
        self.refused({'effect': 'tenant_drop_effect'}, {**drop_request(), 'x': 1})

    def test_the_removed_release_binding_is_refused_by_every_effect_that_took_it(self):
        for effect, request in (('subscription_effect', subscription_observe()), ('admin_password_effect', password_request()),
                                ('tenant_status_effect', status_request()), ('tenant_storage_effect', storage_request())):
            with self.subTest(effect=effect), self.assertRaises(schema.SchemaError):
                schema.validate(effect, dict(request, releaseBinding=BINDING))

    def test_a_valid_request_reaches_the_effect_with_the_config_injected(self):
        conn = self.connect({'effect': 'tenant_status_effect'}, status_request(), validator=schema.validate)
        message = conn.read_line()
        self.assertEqual(status_request()['tenant'], message['request']['tenant'])
        self.assertEqual(self.config['projectName'], message['request']['config']['projectName'])
        conn.send({'proceed': True})
        conn.finish()

    def test_demo_effect_runs_in_local_scope_without_deletion_flag_and_is_refused_in_network_scope(self):
        conn = self.connect({'effect': 'demo_effect'}, demo_drop_request(), validator=schema.validate, scope=gate.LOCAL_SCOPE)
        message = conn.read_line()
        self.assertEqual(demo_drop_request()['database'], message['request']['database'])
        conn.send({'proceed': True})
        conn.finish()
        lines, code = self.converse({'effect': 'demo_effect'}, demo_drop_request(), validator=schema.validate, scope=gate.NETWORK_SCOPE)
        self.assertEqual(([{'error_code': 'effect_scope_refused'}, {'exit': 2}], 2), (lines, code))

    def test_provision_cleanup_runs_in_the_local_scope_only_and_needs_no_deletion_flag(self):
        effect = 'provision_cleanup_effect'
        conn = self.connect({'effect': effect}, cleanup_request(), validator=schema.validate, scope=gate.LOCAL_SCOPE)
        self.assertEqual(SCRATCH, conn.read_line()['request']['job']['binding']['database'])
        conn.send({'proceed': True})
        conn.finish()
        for scope in (gate.NETWORK_SCOPE, gate.BACKUP_SCOPE, gate.INVALID_SCOPE):
            with self.subTest(scope=scope):
                lines, code = self.converse({'effect': effect}, cleanup_request(), validator=schema.validate, scope=scope)
                self.assertEqual(([{'error_code': 'effect_scope_refused'}, {'exit': 2}], 2), (lines, code))


class EntryPointTests(unittest.TestCase):
    def test_effect_map_is_exactly_the_registered_modules(self):
        self.assertEqual(sorted(gate.EFFECTS), ['admin_password_effect', 'demo_effect', 'odoo_backup', 'odoo_effect', 'provision_cleanup_effect', 'subscription_effect',
                                                'tenant_backup_effect', 'tenant_deletion_arm_effect', 'tenant_drop_effect', 'tenant_offsite_purge_effect', 'tenant_status_effect',
                                                'tenant_storage_effect', 'tenant_telephony_effect'])
        for name, module in gate.EFFECTS.items():
            self.assertEqual(module, 'tools.shared_saas_lifecycle.' + name)
            self.assertTrue((Path(__file__).parent / (name + '.py')).is_file())

    def test_default_child_command_is_isolated(self):
        self.assertEqual(gate.child_argv('m')[1:], ['-E', '-s', '-B', '-m', 'm'])

    def test_grace_default_is_twenty_seconds(self):
        self.assertEqual(gate.KILL_GRACE, 60)


class MainScopeWiringTests(unittest.TestCase):
    """The real entry point, as systemd starts it (stdin and stdout are one socket) and as the worker spawns it (a pipe on one platform, a
    socketpair on another): the scope is its command line and nothing else."""

    def converse(self, args, effect, request, extra_env=None):
        left, right = socket.socketpair()
        self.addCleanup(left.close)
        env = {'PATH': os.environ.get('PATH', '/usr/bin:/bin'), **(extra_env or {})}  # no runtime config: a request that passes the scope stops at `runtime_unconfigured`
        child = subprocess.Popen([sys.executable, '-B', '-m', 'tools.shared_saas_lifecycle.effect_gate', *args], stdin=right.fileno(),
                                 stdout=right.fileno(), stderr=subprocess.DEVNULL, cwd=Path(__file__).resolve().parents[2], env=env)
        right.close()
        self.addCleanup(child.kill)
        left.settimeout(20)
        left.sendall((json.dumps({'effect': effect}) + '\n' + json.dumps(request) + '\n').encode())
        data = b''
        while not data.endswith(b'\n') or b'"exit"' not in data:
            chunk = left.recv(65536)
            if not chunk:
                break
            data += chunk
        child.wait(timeout=20)
        return [json.loads(line) for line in data.splitlines()]

    PURGE = ('tenant_offsite_purge_effect', {'action': 'purge', 'tenantId': 'acme', 'requestId': UUID_A, 'settleSeconds': 0, 'dryRun': True})
    ORDINARY = ('tenant_telephony_effect', telephony_request(operation='verify'))
    REFUSED_SCOPE = [{'error_code': 'effect_scope_refused'}, {'exit': 2}]
    PAST_SCOPE = [{'error_code': 'runtime_unconfigured'}, {'exit': 2}]

    def test_scope_local_refuses_the_off_site_purge_and_serves_an_ordinary_effect(self):
        self.assertEqual(self.REFUSED_SCOPE, self.converse(['--scope', 'local'], *self.PURGE))
        self.assertEqual(self.PAST_SCOPE, self.converse(['--scope', 'local'], *self.ORDINARY))

    def test_scope_network_serves_the_purge_and_refuses_an_ordinary_effect(self):
        self.assertEqual(self.PAST_SCOPE, self.converse(['--scope', 'network'], *self.PURGE))
        self.assertEqual(self.REFUSED_SCOPE, self.converse(['--scope', 'network'], *self.ORDINARY))

    def test_no_argument_is_the_local_instance_on_a_pipe_too(self):
        # not what the stdin type says: a gate with pipes for stdin and stdout and no argument refuses the purge and serves the ordinary effect
        for effect, request in (self.PURGE, self.ORDINARY):
            child = subprocess.Popen([sys.executable, '-B', '-m', 'tools.shared_saas_lifecycle.effect_gate'], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, cwd=Path(__file__).resolve().parents[2], env={'PATH': os.environ.get('PATH', '/usr/bin:/bin')})
            self.addCleanup(child.kill)
            out, _ = child.communicate((json.dumps({'effect': effect}) + '\n' + json.dumps(request) + '\n').encode(), timeout=20)
            self.assertEqual(self.REFUSED_SCOPE if effect == self.PURGE[0] else self.PAST_SCOPE, [json.loads(line) for line in out.splitlines()])

    def test_no_argument_on_a_socket_is_the_local_instance(self):
        # the unit installed before the scopes existed: it must keep serving everything but the two purges
        self.assertEqual(self.REFUSED_SCOPE, self.converse([], *self.PURGE))
        self.assertEqual(self.PAST_SCOPE, self.converse([], *self.ORDINARY))

    def test_a_host_that_still_holds_a_prune_key_answers_every_request_with_a_named_refusal_until_it_is_moved(self):
        # the old documents put the prune key in effect.env: the unit installed before the scopes existed (no argument) must say so, early and by name
        held = {'LIWAN_BACKUP_S3_PRUNE_ACCESS_KEY': 'x'}
        for args in ([], ['--scope', 'local']):
            for effect, request in (self.PURGE, self.ORDINARY):
                with self.subTest(args=args, effect=effect):
                    self.assertEqual([{'error_code': 'network_secrets_present'}, {'exit': 2}], self.converse(args, effect, request, held))

    def test_an_unknown_scope_serves_nothing(self):
        for args in (['--scope', 'bogus'], ['--scope'], ['local']):
            with self.subTest(args=args):
                self.assertEqual(self.REFUSED_SCOPE, self.converse(args, *self.PURGE))
                self.assertEqual(self.REFUSED_SCOPE, self.converse(args, *self.ORDINARY))


class NeverACrashTests(GateCase):
    def test_every_parse_failure_is_request_invalid_with_an_exit_line(self):
        for raw in (b'[' * 60000 + b'\n', b'{"a":' * 20000 + b'\n', b'\xff\xfe\n', b'{"x"\n'):
            with self.subTest(raw=raw[:6]):
                lines, status = self.converse({'effect': 'echo'}, raw)
                self.assertEqual(lines, [{'error_code': 'request_invalid'}, {'exit': 2}])
                self.assertEqual(status, 2)
        lines, _ = self.converse(b'[' * 5000 + b'\n', None)
        self.assertEqual(lines, [{'error_code': 'request_invalid'}, {'exit': 2}])

    def test_an_unexpected_error_still_ends_with_the_exit_line_and_stops_the_effect(self):
        def boom(_effect, _request):
            raise RuntimeError('secret-request-data')
        lines, status = self.converse({'effect': 'echo'}, {'token': 'secret-request-data'}, validator=boom)
        self.assertEqual(lines, [{'error_code': 'gate_internal'}, {'exit': 2}])
        self.assertEqual(status, 2)
        self.assertNotIn('secret-request-data', json.dumps(lines))

    def test_an_error_after_the_effect_started_stops_its_process_group(self):
        def argv(module):
            return [sys.executable, str(self.script), 'ignoreterm']
        self.argv = argv
        original = gate.relay
        def broken(*_args, **_kwargs):
            raise OSError('relay broke')
        gate.relay = broken
        self.addCleanup(setattr, gate, 'relay', original)
        lines, status = self.converse({'effect': 'echo'}, {})
        self.assertEqual(lines, [{'error_code': 'gate_internal'}, {'exit': 2}])

    def test_a_group_that_just_ended_is_gone_not_a_crash(self):
        class Child:
            pid = 1
            def poll(self):
                return 0
            def wait(self):
                return 0
        real = os.killpg
        os.killpg = lambda *_: (_ for _ in ()).throw(PermissionError())
        try:
            gate.stop_group(Child(), 0.1)
        finally:
            os.killpg = real

    def test_the_schema_patterns_are_ascii_only(self):
        for value in ('\u0661\u0662\u0663\u0664-\u0660\u0661-\u0660\u0661', '2026-01-0\u0661'):
            with self.assertRaises(schema.SchemaError):
                schema.DATE(value)
        schema.DATE('2026-01-01')
        with self.assertRaises(schema.SchemaError):
            schema.DATETIME('\u0662\u0660\u0662\u0666-01-01T00:00Z')


class TesterFindingTests(GateCase):
    """Defects found by the independent tester: both fail until the gate closes them."""

    def test_deeply_nested_json_is_a_refusal_not_a_crash(self):
        # json.loads raises RecursionError (not ValueError) on deep nesting; the gate must answer request_invalid.
        for parse in (gate.parse_request, lambda raw: gate.parse_effect(raw, gate.EFFECTS)):
            with self.assertRaises(gate.Refusal):
                parse(b'[' * 60000)


if __name__ == '__main__':
    unittest.main()
