"""Tests for deploy/release/host_report.py: the one file it writes, its fields, and what it refuses. Temporary directories only:
no docker, git, database or release command runs."""
from __future__ import annotations

import io
import json
import stat
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from deploy.release import host_report
from deploy.release.common import EXIT_FAILED, EXIT_OK, EXIT_REFUSED, write_json
from deploy.release.release import Paths

OLD, NEW = 'a' * 40, 'b' * 40
NOW = datetime(2026, 12, 22, 10, 0, 0, tzinfo=timezone.utc)
REF = 'refs/tags/release/19.0.1.0.6'
ENV = 'staging'


class HostReportTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.paths = Paths(config_root=root / 'etc', state_root=root / 'state', releases=root / 'releases', current=root / 'current')
        self.out = root / 'reports'
        self.out.mkdir()
        self.paths.config_root.mkdir()
        shared = root / 'shared.env'
        shared.write_text('LIWAN_X=1\n')
        config = self.paths.config_root / f'{ENV}.env'
        config.write_text(f'LIWAN_RELEASE_PROJECT=liwan\nLIWAN_SHARED_ENV_FILE={shared}\nLIWAN_RELEASE_PG_DUMP=/usr/bin/pg_dump\n'
                          'LIWAN_RELEASE_PG_HOST=127.0.0.1\nLIWAN_RELEASE_CONTROL_PG_HOST=127.0.0.1\n'
                          f'LIWAN_RELEASE_ODOO_DATA_DIR={root}/data\nLIWAN_RELEASE_DISK_PATH={root}\n')
        config.chmod(0o600)
        self.state = self.paths.state_root / ENV / 'pools' / 'default' / 'state'
        self.state.mkdir(parents=True)

    def serve(self, **extra):
        write_json(self.state / 'served.json', {'commit': OLD, 'ref': REF, 'version': [1, 0, 6], 'odooCommit': 'e' * 40, 'at': '2026-12-22T09:00:00+00:00', **extra})

    def run_report(self, host_id='host-1'):
        return host_report.main(['--environment', ENV, f'--host-id={host_id}', '--out-dir', str(self.out)], self.paths, lambda: NOW)

    def written(self):
        return json.loads((self.out / 'host-release.host-1.json').read_text())

    def keep_snapshots(self, **changes):
        """The record a commit writes for a host with no tenant."""
        write_json(self.state / 'grace.json', {
            'commit': OLD, 'ref': REF, 'previous': {'commit': NEW, 'version': [1, 0, 5], 'odooCommit': 'e' * 40}, 'previousReleaseEnv': 'X=1\n',
            'tenants': [], 'snapshots': {'liwan_control': {'oid': 7}}, 'access': {'liwan_control': {'owner': 'o', 'grants': []}},
            'committedAt': '2026-12-22T08:00:00+00:00', 'expiresAt': '2026-12-23T08:00:00+00:00', **changes})

    def test_a_damaged_grace_record_is_refused_by_name_and_never_written_as_nothing_kept(self):
        self.serve()
        self.keep_snapshots()
        self.assertEqual(self.run_report(), EXIT_OK)
        before = (self.out / 'host-release.host-1.json').read_bytes()
        self.keep_snapshots(expiresAt='soon')
        with mock.patch('sys.stderr', new=io.StringIO()) as errors:
            self.assertEqual(self.run_report(), EXIT_FAILED)
        self.assertEqual(errors.getvalue(), 'host_report: grace_record_invalid\n')
        self.assertEqual((self.out / 'host-release.host-1.json').read_bytes(), before)

    def test_the_file_holds_the_contract_shape_and_instants_in_utc(self):
        self.serve()
        write_json(self.state / 'run.json', {'commit': NEW, 'ref': REF, 'phase': 'upgrading', 'updatedAt': '2026-12-22T09:59:00+00:00', 'previous': None})
        self.keep_snapshots()
        self.assertEqual(self.run_report(), EXIT_OK)
        report = self.written()
        self.assertEqual(sorted(report), ['contract', 'host_id', 'observed_at', 'order', 'pools'])
        self.assertEqual((report['contract'], report['host_id'], report['observed_at'], report['order']), (1, 'host-1', '2026-12-22T10:00:00Z', ['default']))
        self.assertEqual(sorted(report['pools']), ['default'])
        self.assertEqual(report['pools']['default'], {
            'served': {'commit': OLD, 'ref': REF, 'at': '2026-12-22T09:00:00Z'},
            'run': {'commit': NEW, 'ref': REF, 'phase': 'upgrading', 'updatedAt': '2026-12-22T09:59:00Z'},
            'halted': None,
            'grace': {'commit': OLD, 'previous': NEW, 'committedAt': '2026-12-22T08:00:00Z', 'expiresAt': '2026-12-23T08:00:00Z'},
        })

    def test_a_state_that_records_nothing_is_refused_by_name_and_never_written_as_nothing_kept(self):
        with mock.patch('sys.stderr', new=io.StringIO()) as errors:
            self.assertEqual(self.run_report(), EXIT_FAILED)
        self.assertEqual(errors.getvalue(), 'host_report: no_release_recorded\n')
        self.assertEqual(list(self.out.iterdir()), [])

    def test_only_allow_listed_fields_are_written_even_when_the_state_holds_extras_and_free_text(self):
        secret = 'SECRET-FREE-TEXT-/var/lib/liwan/tenant-acme'
        self.serve(note=secret, path=secret)
        write_json(self.state / 'run.json', {'commit': NEW, 'ref': REF, 'phase': 'upgrading', 'updatedAt': '2026-12-22T09:59:00+00:00', 'previous': None, 'tenants': [secret]})
        write_json(self.state / 'halted.json', {'commit': NEW, 'phase': 'upgrading', 'reason': 'Disk full at /srv/tenant acme', 'event': secret, 'at': '2026-12-22T09:00:00+00:00'})
        self.keep_snapshots(previous={'commit': NEW, 'version': [1, 0, 5], 'odooCommit': 'e' * 40, 'path': secret}, note=secret,
                            access={'liwan_control': {'owner': secret, 'grants': []}})
        self.assertEqual(self.run_report(), EXIT_OK)
        text = (self.out / 'host-release.host-1.json').read_text()
        self.assertNotIn('SECRET', text)
        entry = self.written()['pools']['default']
        self.assertEqual(entry['halted'], {'code': 'unknown'})
        self.assertEqual(sorted(entry['served']), ['at', 'commit', 'ref'])
        self.assertEqual(sorted(entry['run']), ['commit', 'phase', 'ref', 'updatedAt'])

    def test_a_halt_reason_that_is_a_code_is_kept(self):
        write_json(self.state / 'halted.json', {'reason': 'deploy_failed', 'commit': NEW})
        self.assertEqual(self.run_report(), EXIT_OK)
        self.assertEqual(self.written()['pools']['default']['halted'], {'code': 'deploy_failed'})

    def test_the_file_is_replaced_atomically_with_mode_0644_and_no_temporary_file_is_left(self):
        self.serve()
        target = self.out / 'host-release.host-1.json'
        target.write_text('old')
        self.assertEqual(self.run_report(), EXIT_OK)
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o644)
        self.assertEqual([path.name for path in self.out.iterdir()], ['host-release.host-1.json'])
        with mock.patch('deploy.release.common.replace_synced', side_effect=OSError('disk')):
            with self.assertRaises(OSError):
                self.run_report()
        self.assertEqual(self.written()['host_id'], 'host-1')  # the earlier file is intact
        self.assertEqual([path.name for path in self.out.iterdir()], ['host-release.host-1.json'])

    def test_a_bad_host_id_is_refused_and_nothing_is_written(self):
        for bad in ('', 'Host', '-a', 'a_b', 'a/b', '..', 'a' * 64, 'drill', 'watch'):
            with self.subTest(host_id=bad):
                self.assertEqual(self.run_report(bad), EXIT_REFUSED)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_ids_that_only_contain_a_reserved_word_are_accepted(self):
        self.serve()
        for fine in ('drill-1', 'watch2', 'host-drill'):
            with self.subTest(host_id=fine):
                self.assertEqual(self.run_report(fine), EXIT_OK)

    def test_a_missing_output_directory_is_refused(self):
        code = host_report.main(['--environment', ENV, '--host-id', 'host-1', '--out-dir', str(self.out / 'absent')], self.paths, lambda: NOW)
        self.assertEqual(code, EXIT_REFUSED)

    def test_nothing_is_written_when_the_status_cannot_be_read(self):
        (self.state / 'served.json').write_text('{not json')
        self.assertEqual(self.run_report(), EXIT_FAILED)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_nothing_is_written_when_a_field_is_not_a_commit_a_ref_or_an_instant(self):
        for record in ({'commit': 'short', 'ref': REF, 'at': '2026-12-22T09:00:00+00:00'},
                       {'commit': OLD, 'ref': 'has space', 'at': '2026-12-22T09:00:00+00:00'},
                       {'commit': OLD, 'ref': REF, 'at': 'yesterday'},
                       {'commit': OLD, 'ref': REF, 'at': '2026-12-22T09:00:00'},
                       {'commit': OLD, 'ref': REF}):
            with self.subTest(record=record):
                write_json(self.state / 'served.json', record)
                self.assertEqual(self.run_report(), EXIT_FAILED)
                self.assertEqual(list(self.out.iterdir()), [])

    def test_a_missing_config_writes_nothing(self):
        (self.paths.config_root / f'{ENV}.env').unlink()
        self.assertEqual(self.run_report(), EXIT_REFUSED)
        self.assertEqual(list(self.out.iterdir()), [])


if __name__ == '__main__':
    unittest.main()
