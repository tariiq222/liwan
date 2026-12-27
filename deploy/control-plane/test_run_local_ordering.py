#!/usr/bin/env python3
"""Actual run-local caller ordering check with isolated fake dependencies."""
import os
import re
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from deploy.utf8_locale import UTF8_ENV, needs_widening_bash  # noqa: E402 (the path is set just above)

SCRIPT = Path(__file__).with_name('run-local.sh')
ROOT = SCRIPT.parents[2].resolve()


class RunLocalOrderingTests(unittest.TestCase):
    def test_init_keeps_its_first_ring_and_never_replaces_an_older_runtime_env(self):
        with tempfile.TemporaryDirectory(prefix='liwan-init-') as tmp:
            scratch = Path(tmp)
            commands = scratch / 'bin'; commands.mkdir()
            for name, content in [('node', 'echo v22.0.0'), ('lsof', 'exit 1'), ('docker', 'exit 1')]:
                cmd = commands / name
                cmd.write_text(f'#!/bin/sh\n{content}\n')
                cmd.chmod(0o700)

            def init(home):
                env = {**os.environ, 'LIWAN_CONTROL_HOME': str(home), 'LIWAN_NODE_BIN': str(commands),
                       'PATH': str(commands) + os.pathsep + os.environ['PATH']}
                return subprocess.run(['/bin/bash', str(SCRIPT.with_name('init-local.sh'))],
                                      env=env, text=True, capture_output=True, timeout=8)

            home = scratch / 'new-home'
            first = init(home)
            self.assertEqual(first.returncode, 0, first.stderr)
            env_file = home / 'runtime.env'
            original = env_file.read_text()
            match = re.search(r"^export PAYMENT_TOKEN_KEYS='(k1:[0-9a-f]{64})'$", original, re.M)
            self.assertIsNotNone(match)
            self.assertIn('export PAYMENT_TOKEN_KEY_ID=k1\n', original)
            self.assertEqual(stat.S_IMODE(env_file.stat().st_mode), 0o600)
            second = init(home)
            self.assertEqual(second.returncode, 4)
            self.assertTrue(env_file.read_text() == original)
            self.assertFalse(match.group(1) in first.stdout + first.stderr + second.stdout + second.stderr)

            old_home = scratch / 'old-home'; old_home.mkdir(mode=0o700)
            old_env = old_home / 'runtime.env'
            old_env.write_text('# Older runtime without a payment ring.\n')
            old = init(old_home)
            self.assertEqual(old.returncode, 4)
            self.assertEqual(old_env.read_text(), '# Older runtime without a payment ring.\n')
            self.assertFalse((old_home / 'control-db-password').exists())

    def test_new_database_waits_for_compose_health_before_identity_guard(self):
        source = SCRIPT.read_text(encoding='utf-8')
        create = source.index('up -d --wait')
        guard = source.index('resource_guard.py', create)
        self.assertLess(create, guard)

    def test_actual_caller_exports_derived_root_before_begin_generation(self):
        with tempfile.TemporaryDirectory(prefix='liwan-run-order-') as tmp:
            home = Path(tmp); state = home / 'processes'; state.mkdir(mode=0o700)
            for name in ('control-db-password', 'control-db-owner-password', 'control-db-app-password', 'control-service-key', 'control-database-url', 'control-migration-database-url', 'inventory-v2.json', 'runtime.env'):
                (home / name).write_text('{}' if name.endswith('.json') else 'fake')
            (state / 'generation').write_text('1234567890abcdef1234567890abcdef\n')
            bin_dir = home / 'fake-bin'; bin_dir.mkdir()
            node = bin_dir / 'node'; node.write_text('#!/bin/sh\necho v22.0.0\n'); node.chmod(0o700)
            npm = bin_dir / 'npm'; npm.write_text('#!/bin/sh\nexit 90\n'); npm.chmod(0o700)
            fake_path = bin_dir / 'python3'
            fake_path.write_text('''#!/bin/sh
case "$1" in
  */process_lock.py) exec "${REAL_PYTHON}" "$@" ;;
  */startup_handoff.py) exec "${REAL_PYTHON}" "$@" ;;
  */begin_generation.py)
    printf '%s\\n' "${LIWAN_REPOSITORY_ROOT-unset}" > "$LIWAN_CONTROL_HOME/observed-root"
    printf '%s\\n' "${LIWAN_NODE_BIN-unset}" > "$LIWAN_CONTROL_HOME/observed-node-bin"
    exit 91 ;;
  *) exit 92 ;;
esac
'''); fake_path.chmod(0o700)
            real_python = subprocess.check_output(['/usr/bin/which', 'python3'], text=True).strip()
            env = {**os.environ, 'LIWAN_CONTROL_HOME': str(home), 'LIWAN_NODE_BIN': str(bin_dir),
                   'PATH': f'{bin_dir}:{os.environ.get("PATH", "")}', 'REAL_PYTHON': real_python}
            # Run the real script via an absolute bash path; its first invocation
            # acquires the actual isolated lock and re-enters through startup_handoff.
            result = subprocess.run(['/bin/bash', str(SCRIPT), 'runtime'], env=env,
                                    capture_output=True, text=True, timeout=8)
            self.assertNotEqual(result.returncode, 0)
            self.assertNotEqual(result.returncode, 91, result.stderr)
            self.assertEqual((home / 'observed-root').read_text().strip(), str(ROOT))
            self.assertEqual((home / 'observed-node-bin').read_text().strip(), str(bin_dir))
            self.assertEqual((state / 'generation').read_text(), '1234567890abcdef1234567890abcdef\n')
            self.assertEqual(list(home.glob('processes-archive-*')), [])

    @needs_widening_bash
    def test_a_utf8_locale_does_not_widen_the_reserved_generation_check(self):
        with tempfile.TemporaryDirectory(prefix='liwan-run-locale-') as tmp:
            home = Path(tmp); state = home / 'processes'; state.mkdir(mode=0o700)
            for name in ('control-db-password', 'control-db-owner-password', 'control-db-app-password', 'control-service-key', 'control-database-url', 'control-migration-database-url', 'inventory-v2.json', 'runtime.env'):
                (home / name).write_text('fake')
            (state / 'generation').write_text('\u00e9' + '0' * 31 + '\n', encoding='utf-8')
            bin_dir = home / 'fake-bin'; bin_dir.mkdir()
            # The lock and the reservation succeed without doing anything; lsof then reports the API port busy.
            for name, content in [('node', 'echo v22.0.0'), ('python3', 'exit 0'), ('lsof', 'exit 0')]:
                (bin_dir / name).write_text(f'#!/bin/sh\n{content}\n'); (bin_dir / name).chmod(0o700)
            env = {**os.environ, **UTF8_ENV, 'LIWAN_CONTROL_HOME': str(home), 'LIWAN_NODE_BIN': str(bin_dir),
                   'LIWAN_PROCESS_LOCK_FD': '9', 'PATH': f'{bin_dir}:{os.environ["PATH"]}'}
            result = subprocess.run(['/bin/bash', str(SCRIPT), 'runtime'], env=env, capture_output=True, text=True, timeout=8)
            self.assertEqual(result.returncode, 4, result.stderr)
            self.assertIn('Invalid reserved generation', result.stderr)


if __name__ == '__main__':
    unittest.main()
