import os
import re
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from deploy.utf8_locale import UTF8_ENV, needs_widening_bash  # noqa: E402 (the path is set just above)

ROOT = Path(__file__).resolve().parents[1]
ENSURE_MASTER_PASSWORD = ROOT / 'deploy/control-plane-outage/ensure_master_password.py'


class OutageFixtureMasterPasswordTests(unittest.TestCase):
    def test_adds_random_master_password_to_existing_private_secrets_without_output(self):
        with tempfile.TemporaryDirectory() as temporary:
            secrets_file = Path(temporary) / 'secrets.env'
            original = 'FIXTURE_PG_PASSWORD=pg-fixture-secret\nLIWAN_FIXTURE_ADMIN_LOGIN=outage_fixture_admin\n'
            secrets_file.write_text(original, encoding='ascii')
            secrets_file.chmod(0o600)

            result = subprocess.run(
                [sys.executable, str(ENSURE_MASTER_PASSWORD), str(secrets_file)],
                capture_output=True,
                text=True,
                check=False,
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, '')
            self.assertEqual(result.stderr, '')
            values = dict(line.split('=', 1) for line in secrets_file.read_text(encoding='ascii').splitlines())
            self.assertEqual(values['FIXTURE_PG_PASSWORD'], 'pg-fixture-secret')
            self.assertEqual(values['LIWAN_FIXTURE_ADMIN_LOGIN'], 'outage_fixture_admin')
            self.assertRegex(values['FIXTURE_ODOO_MASTER_PASSWORD'], re.compile(r'^[A-Za-z0-9_-]{40,}$'))
            self.assertEqual(os.stat(secrets_file).st_mode & 0o777, 0o600)

    def test_reuses_the_same_master_password_on_later_starts(self):
        with tempfile.TemporaryDirectory() as temporary:
            secrets_file = Path(temporary) / 'secrets.env'
            secrets_file.write_text('FIXTURE_PG_PASSWORD=pg-fixture-secret\n', encoding='ascii')
            secrets_file.chmod(0o600)

            for _ in range(2):
                result = subprocess.run(
                    [sys.executable, str(ENSURE_MASTER_PASSWORD), str(secrets_file)],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, '')
                self.assertEqual(result.stderr, '')
                values = dict(line.split('=', 1) for line in secrets_file.read_text(encoding='ascii').splitlines())
                if _ == 0:
                    original_password = values['FIXTURE_ODOO_MASTER_PASSWORD']
                else:
                    self.assertEqual(values['FIXTURE_ODOO_MASTER_PASSWORD'], original_password)

    def test_refuses_secrets_file_that_is_readable_by_group_or_other(self):
        with tempfile.TemporaryDirectory() as temporary:
            secrets_file = Path(temporary) / 'secrets.env'
            secrets_file.write_text('FIXTURE_PG_PASSWORD=pg-fixture-secret\n', encoding='ascii')
            secrets_file.chmod(0o644)
            before = secrets_file.read_bytes()

            result = subprocess.run(
                [sys.executable, str(ENSURE_MASTER_PASSWORD), str(secrets_file)],
                capture_output=True,
                text=True,
                check=False,
            )

            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn('pg-fixture-secret', result.stderr)
            self.assertEqual(secrets_file.read_bytes(), before)

    def test_fixture_renders_the_generated_master_password_and_migrates_before_start(self):
        fixture = (ROOT / 'deploy/control-plane-outage/outage-fixture').read_text(encoding='utf-8')
        self.assertNotIn('local-fixture-unused', fixture)
        self.assertIn('admin_passwd = ${FIXTURE_ODOO_MASTER_PASSWORD}', fixture)
        self.assertIn('ensure_master_password.py', fixture)
        self.assertEqual(fixture.count('ensure_master_password.py'), 1)
        self.assertEqual(fixture.count('load_fixture_secrets'), 5)

    def test_restart_refreshes_private_master_password_before_stopping_odoo(self):
        restart = (ROOT / 'deploy/control-plane-outage/restart-odoo').read_text(encoding='utf-8')
        self.assertIn('"$FIXTURE/outage-fixture" refresh-config', restart)
        self.assertLess(restart.index('"$FIXTURE/outage-fixture" refresh-config'), restart.index('kill -TERM "$pid"'))
        fixture = (ROOT / 'deploy/control-plane-outage/outage-fixture').read_text(encoding='utf-8')
        self.assertIn('refresh-config)', fixture)
        self.assertIn('check_identity; load_fixture_secrets ;;', fixture)

    def test_prepare_guards_the_actual_compose_volume_and_inspected_image_id(self):
        fixture = (ROOT / 'deploy/control-plane-outage/outage-fixture').read_text(encoding='utf-8')
        compose = (ROOT / 'deploy/control-plane-outage/compose.yml').read_text(encoding='utf-8')
        self.assertIn('name: liwan-saas-outage-fixture_outage_pg', compose)
        self.assertIn('liwan-saas-outage-fixture_outage_pg', fixture)
        self.assertIn("docker image inspect \"$POSTGRES_IMAGE\" --format '{{.Id}}'", fixture)
        self.assertIn('== "$expected_id"', fixture)

    def test_stop_checks_recorded_odoo_child_contract_without_quoted_glob_case(self):
        fixture = (ROOT / 'deploy/control-plane-outage/outage-fixture').read_text(encoding='utf-8')
        self.assertIn('"$command" == *"$ODOO_BIN"*', fixture)
        self.assertIn('"$command" == *"-d $DB"*', fixture)
        self.assertNotIn('"$ROOT/deploy/check_isolated.py runtime" && "$command"', fixture)
        self.assertNotIn('case "$name:$command" in', fixture)
        self.assertNotIn('case "$launcher:$parent" in', fixture)

    def test_stop_accepts_only_esrch_proven_absent_launchers(self):
        fixture = (ROOT / 'deploy/control-plane-outage/outage-fixture').read_text(encoding='utf-8')
        self.assertIn('deploy/control-plane/pid_probe.py', fixture)
        self.assertIn('launcher process identity is uncertain', fixture)

    def test_restart_records_the_new_odoo_launcher_starttime(self):
        restart = (ROOT / 'deploy/control-plane-outage/restart-odoo').read_text(encoding='utf-8')
        pid_write = restart.index('printf \'%s\\n\' "$launcher" > "$STATE/odoo-launcher.pid"')
        start_write = restart.index('ps -p "$launcher" -o lstart= | xargs > "$STATE/odoo-launcher.starttime"')
        self.assertLess(pid_write, start_write)
        self.assertIn('chmod 600 "$STATE/odoo-launcher.pid" "$STATE/odoo-launcher.starttime"', restart)


# Arabic-Indic digits, all below nine so that they sort inside [0-9].
WIDE_PID = '\u0668\u0668\u0660\u0661'


@needs_widening_bash
class OutageFixtureLocaleTests(unittest.TestCase):
    """The PID checks of the fixture scripts, run for real against stand-in commands in a temporary checkout."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='liwan-outage-locale-'); self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.fixture = self.root / 'deploy/control-plane-outage'; self.state = self.fixture / 'state'
        for path in (self.state / 'logs', self.root / 'bin', self.root / 'odoo-addons/liwan_core', self.root / 'odoo'):
            path.mkdir(parents=True)
        (self.root / 'deploy/check_isolated.py').write_text('')
        (self.root / 'odoo/odoo-bin').write_text('')
        self.command('odoo-python', 'exit 0')
        self.command('git', f'case "$*" in *show-toplevel*) echo "{self.root}";; *) echo codex/saas-outage-fixture;; esac')

    def command(self, name, body):
        path = self.root / 'bin' / name
        path.write_text(f'#!/bin/sh\n{body}\n', encoding='utf-8'); path.chmod(0o700)

    def run_fixture(self, script, *args):
        env = {**os.environ, **UTF8_ENV, 'PATH': f'{self.root}/bin:{os.environ["PATH"]}', 'ODOO_ROOT': str(self.root / 'odoo'),
               'ODOO_PYTHON': str(self.root / 'bin/odoo-python')}
        return subprocess.run(['bash', str(ROOT / 'deploy/control-plane-outage' / script), *args], env=env,
                              capture_output=True, text=True, encoding='utf-8', timeout=30, check=False)

    def owned_pid(self):
        """A process of this test's own: the only kind of PID the script may be given, because it signals the recorded one."""
        owned = subprocess.Popen(['sleep', '60'])
        threading.Thread(target=owned.wait, daemon=True).start()
        self.addCleanup(owned.wait)
        self.addCleanup(owned.kill)
        return str(owned.pid)

    def restart(self, recorded, parent='1', child=''):
        """Runs restart-odoo with a recorded PID, a parent PID and, after the stop, the child PID of the new launcher."""
        odoo = self.root / 'odoo'
        expected = (f'{self.root}/bin/odoo-python {odoo}/odoo-bin -c {self.state}/odoo.conf --addons-path={odoo}/odoo/addons,{odoo}/addons,'
                    f'{self.root}/odoo-addons -d liwan_scratch_p1outage --http-port 18179 --http-interface 127.0.0.1 --max-cron-threads 0 '
                    f'--db-filter=^liwan_scratch_p1outage$')
        wrapper = (f'{self.root}/bin/odoo-python {self.root}/deploy/check_isolated.py runtime --worktree {self.root} --addons-path '
                   f'{self.root}/odoo-addons --stock-addons {odoo}/addons --python {self.root}/bin/odoo-python --odoo-bin {odoo}/odoo-bin '
                   f'--odoo-conf {self.state}/odoo.conf --scratch-db liwan_scratch_p1outage --scratch-lifecycle CREATE_NEW_SCRATCH --http-port 18179')
        for name, text in (('odoo.conf', ''), ('pg-password', 'x'), ('odoo.pid', recorded), ('odoo.starttime', 'started')):
            (self.state / name).write_text(text + '\n', encoding='utf-8')
        (self.fixture / 'outage-fixture').write_text('#!/bin/sh\nexit 0\n'); (self.fixture / 'outage-fixture').chmod(0o700)
        self.command('lsof', f'case "$*" in *-t*) echo "{recorded}";; *) exit 1;; esac')
        self.command('ps', f"""case "$*" in *lstart=*) echo started;; *ppid=*) echo '{parent}';;
  "-p {recorded} "*) echo '{expected}';; *) echo '{wrapper}';; esac""")
        self.command('pgrep', f"echo '{child}'")
        self.command('curl', 'exit 0')
        return self.run_fixture('restart-odoo')

    def test_restart_refuses_a_non_ascii_recorded_pid(self):
        result = self.restart(WIDE_PID)
        self.assertIn('recorded Odoo PID is invalid', result.stderr)

    def test_restart_refuses_a_non_ascii_parent_pid(self):
        result = self.restart(self.owned_pid(), parent=WIDE_PID)
        self.assertIn('Odoo parent PID invalid', result.stderr)

    def test_restart_refuses_a_non_ascii_child_pid(self):
        result = self.restart(self.owned_pid(), child=WIDE_PID)
        self.assertIn('did not expose one direct runtime child', result.stderr)

    def test_stop_refuses_a_non_ascii_launcher_pid(self):
        (self.state / 'secrets.env').write_text('')
        (self.state / 'nuxt-launcher.pid').write_text(WIDE_PID + '\n', encoding='utf-8')
        result = self.run_fixture('outage-fixture', 'stop')
        self.assertIn('nuxt launcher PID is invalid', result.stderr)


if __name__ == '__main__':
    unittest.main()
