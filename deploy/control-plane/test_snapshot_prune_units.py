#!/usr/bin/env python3
"""The hourly prune of the kept release snapshots: the units run the release command as it is, at a minute nothing else owns."""
import configparser
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from deploy import idle_stop  # noqa: E402 - path set just above
from deploy.release import release  # noqa: E402 - path set just above

SERVICE, TIMER = 'liwan-snapshot-prune@.service', 'liwan-snapshot-prune@.timer'
CALENDAR = '*-*-* *:40:00 UTC'


def unit(name):
    """The unit file as sections; comment lines (`#`) are dropped by the parser."""
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    parser.optionxform = str
    parser.read_string((HERE / name).read_text(encoding='utf-8'))
    return parser


class SnapshotPruneUnits(unittest.TestCase):
    def test_the_service_runs_the_prune_of_its_instance_with_the_served_checkout(self):
        service = unit(SERVICE)['Service']
        python, flag, script, *arguments = service['ExecStart'].split()
        self.assertEqual((python, flag), ('/usr/bin/python3', '-B'))
        self.assertEqual(script, f'{release.Paths().current}/deploy/release/release.py')
        self.assertEqual(arguments, ['prune-snapshots', '--environment', '%i'])
        self.assertEqual(release.parse_args([argument.replace('%i', 'staging') for argument in arguments]).environment, 'staging')
        self.assertEqual(service['Type'], 'oneshot')
        self.assertEqual(unit(SERVICE)['Unit']['After'], 'docker.service')

    def test_the_service_has_a_ceiling_below_the_hour_and_the_sandbox_the_command_can_work_in(self):
        service = unit(SERVICE)['Service']
        self.assertEqual(service['TimeoutStartSec'], '900')  # it holds the release lock while it runs
        for key in ('NoNewPrivileges', 'PrivateTmp', 'ProtectHome'):
            self.assertEqual(service[key], 'true', key)
        self.assertNotIn('ProtectSystem', service)  # it removes the filestore copies

    def test_the_units_carry_no_setting_of_their_own(self):
        service = unit(SERVICE)['Service']
        self.assertFalse({'Environment', 'EnvironmentFile'} & set(service))

    def test_the_timer_starts_its_own_instance_every_hour_at_minute_40(self):
        timer = unit(TIMER)
        self.assertEqual(timer['Timer']['OnCalendar'], CALENDAR)
        self.assertEqual(timer['Timer']['AccuracySec'], '1min')
        self.assertEqual(timer['Timer']['Persistent'], 'true')
        self.assertEqual(timer['Timer']['Unit'], SERVICE.replace('@', '@%i'))
        self.assertEqual(timer['Install']['WantedBy'], 'timers.target')

    def test_the_idle_stop_takes_a_running_prune_for_a_deployment_and_never_looks_at_minute_40(self):
        argv = unit(SERVICE)['Service']['ExecStart'].replace('%i', 'staging').split()
        self.assertTrue(idle_stop.release_running([argv]))
        first, step = map(int, re.fullmatch(r'\*:(\d+)/(\d+)', unit('liwan-idle-stop.timer')['Timer']['OnCalendar']).groups())
        next_look = min(minute for minute in range(first, 60, step) if minute >= 40)
        started_by = 60  # the AccuracySec of the timer
        self.assertGreaterEqual((next_look - 40) * 60 - started_by - release.ALERT_TIMEOUT_SECONDS, 15)  # what is left for the prune itself, which takes seconds

    @unittest.skipUnless(shutil.which('systemd-analyze'), 'systemd-analyze is a Linux host tool')
    def test_an_instance_of_the_units_passes_systemd_analyze_verify(self):
        with tempfile.TemporaryDirectory() as directory:
            paths = [Path(directory) / name.replace('@', '@staging') for name in (SERVICE, TIMER)]
            for path, name in zip(paths, (SERVICE, TIMER)):
                shutil.copyfile(HERE / name, path)
            result = subprocess.run(['systemd-analyze', 'verify', *map(str, paths)], check=False, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    @unittest.skipUnless(shutil.which('systemd-analyze'), 'systemd-analyze is a Linux host tool')
    def test_systemd_accepts_the_calendar(self):
        result = subprocess.run(['systemd-analyze', 'calendar', CALENDAR], check=False, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f'Normalized form: {CALENDAR}', result.stdout)
        self.assertIn('Next elapse:', result.stdout)


if __name__ == '__main__':
    unittest.main()
