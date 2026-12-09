# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Verify CI database routing without creating databases or running npm."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class ControlPlaneCiTest(unittest.TestCase):
    def test_analytics_suite_uses_its_required_database_and_is_excluded_from_main(self):
        with tempfile.TemporaryDirectory() as directory:
            temporary = Path(directory)
            log = temporary / 'commands.jsonl'
            executable = temporary / 'record'
            executable.write_text(
                f'#!{sys.executable}\nimport hashlib,json,os,re,sys\nfrom pathlib import Path\n'
                'from urllib.parse import urlparse\n'
                'ring=os.environ.get("PAYMENT_TOKEN_KEYS","")\n'
                'synthetic=bool(re.fullmatch(r"k1:[a-f0-9]{64}",ring) and os.environ.get("PAYMENT_TOKEN_KEY_ID")=="k1")\n'
                'with open(os.environ["CI_TEST_COMMAND_LOG"],"a") as log:\n'
                ' log.write(json.dumps({"tool":Path(sys.argv[0]).name,"args":sys.argv[1:],'
                '"synthetic":synthetic,"ring_digest":hashlib.sha256(ring.encode()).hexdigest(),'
                '"database":urlparse(os.environ.get("CONTROL_TEST_DATABASE_URL","")).path})+"\\n")\n'
                # ensure-roles.sh pipes the role SQL into `psql -f -`: read it, or the writer dies on a closed pipe.
                'if "-f" in sys.argv:\n sys.stdin.read()\n'
            )
            executable.chmod(0o755)
            # curl answers the Mailpit wait; python3 records the skip gate and the backup live test instead of running them; psql
            # takes the control database roles step (ensure-roles.sh) that runs before the suites.
            for name in ('npm', 'createdb', 'dropdb', 'curl', 'python3', 'psql'):
                (temporary / name).symlink_to(executable)
            environment = {**os.environ, 'PATH': str(temporary) + os.pathsep + os.environ['PATH'],
                           'PGHOST': '127.0.0.1', 'PGUSER': 'ci_test', 'PGPASSWORD': 'validation-only',
                           'LIWAN_MAILPIT_SMTP_PORT': '1025', 'LIWAN_MAILPIT_API_PORT': '8025',
                           'CI_TEST_COMMAND_LOG': str(log), 'PAYMENT_TOKEN_KEYS': 'inherited-not-for-tests'}
            result = subprocess.run(['bash', str(ROOT / 'deploy/control-plane/ci-test.sh')],
                                    cwd=ROOT, env=environment, text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            calls = [json.loads(line) for line in log.read_text().splitlines()]
            roles = [index for index, call in enumerate(calls) if call['tool'] == 'psql' and call['args'][-2:] == ['-f', '-']]
            first_suite = next(index for index, call in enumerate(calls) if call['tool'] == 'npm')
            self.assertEqual(len(roles), 1)  # the roles are made once, in database postgres, before any suite
            self.assertLess(roles[0], first_suite)
            self.assertIn('postgres', calls[roles[0]]['args'])
            self.assertIn('liwan_control_scratch_analytics',
                          [call['args'][-1] for call in calls if call['tool'] == 'createdb'])
            suites = [call for call in calls if call['tool'] == 'npm' and call['database']]
            self.assertEqual(len(suites), 4)
            self.assertTrue(all(call['synthetic'] for call in suites))
            self.assertEqual(len({call['ring_digest'] for call in suites}), 1)
            main = next(call for call in suites if call['database'] == '/liwan_control_scratch_ci')
            self.assertIn('**/commercial-analytics.test.ts', main['args'])
            analytics = next(call for call in suites if call['database'] == '/liwan_control_scratch_analytics')
            self.assertIn('commercial-analytics', analytics['args'])
            python = [call['args'] for call in calls if call['tool'] == 'python3']
            gate = next(args for args in python if args[1:2] == ['deploy/control-plane/vitest_skip_gate.py'])
            self.assertEqual([Path(report).name for report in gate[2:]], [f'group{n}.json' for n in (1, 2, 3, 4)])
            self.assertNotIn('liwan_scratch_backup_ci', [call['args'][-1] for call in calls if call['tool'] == 'createdb'])

    def test_stage_refuses_to_start_without_mailpit(self):
        environment = {key: value for key, value in os.environ.items() if not key.startswith('LIWAN_MAILPIT_')}
        environment.update({'PGHOST': '127.0.0.1', 'PGUSER': 'ci_test', 'PGPASSWORD': 'validation-only'})
        result = subprocess.run(['bash', str(ROOT / 'deploy/control-plane/ci-test.sh')],
                                cwd=ROOT, env=environment, text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Mailpit is required', result.stderr)
