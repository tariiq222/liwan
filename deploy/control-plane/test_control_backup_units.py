#!/usr/bin/env python3
"""The control plane backup units match the schedule, script and env file the runbook documents."""
import configparser
import re
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from deploy.backup.cadence import cadence_problem  # noqa: E402 - path set just above

DOC = (ROOT / 'docs/operations/control-plane-backup-restore.md').read_text(encoding='utf-8')
ENTRYPOINT = '/usr/bin/python3 -B -m deploy.backup.schedule control'
ENV_FILE = '/etc/liwan/control-backup.env'


def unit(name):
    """The unit file as sections; comment lines (`#`) are dropped by the parser."""
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    parser.optionxform = str
    parser.read_string((HERE / name).read_text(encoding='utf-8'))
    return parser


class ControlBackupUnits(unittest.TestCase):
    def test_capture_service_runs_the_script_with_the_instance_kind(self):
        service = unit('liwan-control-backup@.service')['Service']
        self.assertEqual(service['ExecStart'], f'{ENTRYPOINT} %i')
        self.assertEqual(service['EnvironmentFile'], ENV_FILE)
        self.assertEqual(service['Type'], 'oneshot')
        self.assertEqual(service['StateDirectory'], 'liwan-control-backup')

    def test_timers_start_the_documented_capture_kinds(self):
        hourly = unit('liwan-control-backup.timer')['Timer']
        daily = unit('liwan-control-backup-daily.timer')['Timer']
        self.assertEqual(hourly['Unit'], 'liwan-control-backup@hourly.service')
        self.assertEqual(hourly['OnCalendar'], '*-*-* *:00,30:00')
        self.assertEqual(daily['Unit'], 'liwan-control-backup@daily.service')
        self.assertEqual(daily['OnCalendar'], '*-*-* 02:15:00 UTC')
        for name in (hourly, daily):
            self.assertEqual(name['Persistent'], 'true')

    def test_tenant_timer_starts_every_thirty_minutes(self):
        timer = unit('liwan-tenant-backup.timer')['Timer']
        self.assertEqual(timer['OnCalendar'], '*-*-* *:15,45:00 UTC')
        self.assertEqual(timer['Persistent'], 'true')
        self.assertEqual(timer['Unit'], 'liwan-tenant-backup.service')

    def test_every_capture_timer_keeps_the_cadence_inside_the_rpo(self):
        for name in ('liwan-tenant-backup.timer', 'liwan-control-backup.timer'):
            calendars = re.findall(r'(?m)^OnCalendar=(.+)$', (HERE / name).read_text(encoding='utf-8'))
            self.assertEqual(cadence_problem(calendars), '', name)

    def test_check_unit_runs_check_every_ten_minutes(self):
        service = unit('liwan-control-backup-check.service')['Service']
        timer = unit('liwan-control-backup-check.timer')['Timer']
        self.assertEqual(service['ExecStart'], f'{ENTRYPOINT} check')
        self.assertEqual(service['EnvironmentFile'], ENV_FILE)
        self.assertEqual(timer['Unit'], 'liwan-control-backup-check.service')
        self.assertEqual(timer['OnCalendar'], '*-*-* *:00/10:00')

    def test_services_are_sandboxed(self):
        for name in ('liwan-control-backup@.service', 'liwan-control-backup-check.service'):
            service = unit(name)['Service']
            for key in ('NoNewPrivileges', 'PrivateTmp', 'ProtectHome'):
                self.assertEqual(service[key], 'true', f'{name} {key}')
            self.assertEqual(service['ProtectSystem'], 'strict', name)

    def test_capture_service_provides_the_release_lock_directory(self):
        # backup/lock.py DEFAULT_LOCK_DIR is /run/liwan-backup-locks; ProtectSystem=strict makes /run read-only unless the unit creates it,
        # and without Preserve systemd removes it when the oneshot stops, which hides the release hold from the next capture.
        service = unit('liwan-control-backup@.service')['Service']
        self.assertEqual(service['RuntimeDirectory'], 'liwan-backup-locks')
        self.assertEqual(service['RuntimeDirectoryMode'], '0700')
        self.assertEqual(service['RuntimeDirectoryPreserve'], 'yes')
        source = (ROOT / 'deploy/backup/lock.py').read_text(encoding='utf-8')
        self.assertIn(f"LOCK_DIR_NAME = '{service['RuntimeDirectory']}'", source)
        self.assertIn("DEFAULT_LOCK_DIR = Path('/run') / LOCK_DIR_NAME", source)
        tenant = unit('liwan-tenant-backup.service')['Service']
        for key in ('RuntimeDirectory', 'RuntimeDirectoryMode', 'RuntimeDirectoryPreserve'):
            self.assertEqual(service[key], tenant[key], key)

    def test_timers_install_into_timers_target(self):
        for name in ('liwan-control-backup.timer', 'liwan-control-backup-daily.timer', 'liwan-control-backup-check.timer'):
            self.assertEqual(unit(name)['Install']['WantedBy'], 'timers.target', name)

    def test_no_value_in_the_units(self):
        for path in HERE.glob('liwan-control-backup*'):
            self.assertIsNone(re.search(r'(?im)^\s*Environment=', path.read_text(encoding='utf-8')), path.name)

    def test_env_example_paths_sit_under_the_state_directory(self):
        text = (HERE / 'control-backup.env.example').read_text(encoding='utf-8')
        for key in ('LIWAN_CONTROL_BACKUP_WORK_ROOT', 'LIWAN_CONTROL_BACKUP_STORE_ROOT'):
            match = re.search(rf'^#?\s*{key}=(\S+)', text, re.M)
            self.assertIsNotNone(match, key)
            self.assertTrue(match.group(1).startswith('/var/lib/liwan-control-backup/'), key)

    def test_document_names_the_units_scheduler_and_env_file(self):
        self.assertIn('python3 -B -m deploy.backup.schedule control', DOC)
        self.assertIn('/etc/liwan/control-backup.env', DOC)
        self.assertIn('every 30 minutes', DOC)
        self.assertIn('02:15 UTC', DOC)
        self.assertIn('every 10 minutes', DOC)
        for name in (
            'liwan-control-backup@.service', 'liwan-control-backup.timer', 'liwan-control-backup-daily.timer',
            'liwan-control-backup-check.service', 'liwan-control-backup-check.timer', 'control-backup.env.example',
        ):
            self.assertIn(name, DOC)
            self.assertTrue((HERE / name).is_file(), name)
        self.assertNotIn('*/30 * * * *', DOC)

    def test_env_example_covers_the_control_scheduler_paths(self):
        keys = set(re.findall(r'^#?\s*([A-Z][A-Z0-9_]+)=', (HERE / 'control-backup.env.example').read_text(encoding='utf-8'), re.M))
        self.assertTrue({
            'LIWAN_CONTROL_BACKUP_DB_NAME', 'LIWAN_CONTROL_BACKUP_WORK_ROOT', 'LIWAN_CONTROL_BACKUP_PG_DUMP',
            'LIWAN_CONTROL_BACKUP_PG_HOST', 'LIWAN_CONTROL_BACKUP_PG_PORT', 'LIWAN_CONTROL_BACKUP_PG_USER',
            'LIWAN_CONTROL_BACKUP_STATE_DIR', 'LIWAN_CONTROL_BACKUP_STORE_ROOT', 'LIWAN_BACKUP_REPORT_DIR',
        }.issubset(keys))


if __name__ == '__main__':
    unittest.main()
