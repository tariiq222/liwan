# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The hourly tenant backup run: which tenants, which kinds, what alerts, and its systemd units.

Nothing here opens a socket or starts a database: the backup commands and the alert sender are
replaced by recorders, and the registry list is read by the real resolver from a temporary file.
"""
from __future__ import annotations

import contextlib
import dataclasses
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from deploy.backup import cli, schedule
from deploy.backup.errors import BackupError
from deploy.backup.lock import DEFAULT_LOCK_DIR, LOCK_DIR_ENV, LOCK_DIR_NAME

HERE = Path(__file__).resolve().parent / 'control-plane'
NOON = datetime(2026, 12, 8, 12, 15, tzinfo=timezone.utc)
DAILY_HOUR = datetime(2026, 12, 8, schedule.DAILY_CAPTURE_HOUR_UTC, 15, tzinfo=timezone.utc)
CONFIG = schedule.ScheduleConfig(
    work_root=Path('/work'), data_dir=Path('/data'), pg_dump=Path('/usr/bin/pg_dump'), pg_user='postgres',
)
STALE_REPORT = json.dumps({'age_seconds': 4000.4, 'stale': True})


class Recorder:
    """Stands for the backup CLI: records each argv and answers by command, optionally per tenant."""

    def __init__(self, replies=None):
        self.calls: list[list[str]] = []
        self.replies = replies or {}

    def __call__(self, argv):
        self.calls.append(argv)
        tenant = argv[argv.index('--tenant') + 1]
        key = (argv[0], tenant, argv[argv.index('--kind') + 1] if '--kind' in argv else None)
        return self.replies.get(key, self.replies.get((argv[0], tenant), (cli.EXIT_OK, '{}')))

    def commands(self):
        return [(call[0], call[call.index('--tenant') + 1]) for call in self.calls]


class Clock:
    """A settable clock: tests advance it from the fake commands instead of waiting."""

    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class TimedRecorder(Recorder):
    """A Recorder whose commands take time: ``costs`` maps a command name to the seconds it advances the clock."""

    def __init__(self, clock, costs, replies=None, then=None):
        super().__init__(replies)
        self.clock, self.costs, self.then = clock, costs, then

    def __call__(self, argv):
        result = super().__call__(argv)
        self.clock.now += self.costs.get(argv[0], 0)
        if self.then:
            self.then(argv)
        return result


def age_reply(age):
    """The ``age`` command's reply for a tenant whose newest artifact is ``age`` seconds old (``None``: it has none)."""
    stale = age is None or age > schedule.RPO_SECONDS
    return (cli.EXIT_NOT_VERIFIED if stale else cli.EXIT_OK), json.dumps({'age_seconds': age, 'stale': stale})


def outcome_of(work, tenant):
    return schedule.runs.read_runs(Path(work))[tenant]['outcome']


class TestRun(unittest.TestCase):
    def run_schedule(self, tenants, invoke, now=NOON, config=CONFIG, clock=None):
        alert_calls: list[list[str]] = []
        stderr = io.StringIO()
        extra = {'clock': clock} if clock else {}
        with tempfile.TemporaryDirectory() as work, contextlib.redirect_stderr(stderr):
            if config is CONFIG:  # the run records each tenant under its work root, so the shared example gets a real one
                config = dataclasses.replace(CONFIG, work_root=Path(work))
            code = schedule.run(config, now=now, tenants=lambda: tenants, invoke=invoke,
                                alert=lambda argv: alert_calls.append(argv) or 0, **extra)
        return code, alert_calls

    def captured(self, invoke):
        return [tenant for command, tenant in invoke.commands() if command == 'capture']

    def test_every_listed_tenant_is_captured_pruned_and_checked_after_its_age_is_read(self):
        invoke = Recorder()
        code, alert_calls = self.run_schedule(['a', 'b'], invoke)
        self.assertEqual((code, alert_calls), (schedule.EXIT_OK, []))
        # The order is fixed first, from each tenant's newest artifact; equal (unreadable) ages keep the registry order.
        self.assertEqual(invoke.commands(), [('age', 'a'), ('age', 'b'),
                                             ('capture', 'a'), ('prune', 'a'), ('age', 'a'),
                                             ('capture', 'b'), ('prune', 'b'), ('age', 'b')])
        capture = invoke.calls[2]
        self.assertEqual(capture[capture.index('--kind') + 1], 'hourly')
        self.assertIn('--pg-user', capture)

    def test_tenants_are_captured_oldest_backup_first_and_one_with_no_backup_before_all(self):
        invoke = Recorder({('age', 'a'): age_reply(100), ('age', 'b'): age_reply(3000),
                           ('age', 'c'): age_reply(None), ('age', 'd'): age_reply(2000)})
        self.run_schedule(['a', 'b', 'c', 'd'], invoke)
        self.assertEqual(self.captured(invoke), ['c', 'b', 'd', 'a'])

    def test_a_tenant_whose_age_cannot_be_read_is_captured_first(self):
        invoke = Recorder({('age', 'a'): age_reply(100), ('age', 'b'): (cli.EXIT_REFUSED, '')})
        self.run_schedule(['a', 'b'], invoke)
        self.assertEqual(self.captured(invoke), ['b', 'a'])

    def test_a_tenant_a_release_held_is_first_in_the_next_run(self):
        # Held, its backup stays the oldest; the other tenant's capture produced a new artifact, so the next run's ages show it.
        held = Recorder({('capture', 'a', 'hourly'): (cli.EXIT_HELD, '')})
        self.run_schedule(['a', 'b'], held)
        self.assertEqual(self.captured(held), ['a', 'b'])
        later = Recorder({('age', 'a'): age_reply(3000), ('age', 'b'): age_reply(60)})
        self.run_schedule(['b', 'a'], later)
        self.assertEqual(self.captured(later), ['a', 'b'])

    def test_a_large_tenant_is_not_cut_short_and_the_ones_behind_it_are_reported_once_an_hour_has_passed(self):
        clock = Clock()
        # c (never backed up) is first and takes three hours; the others are named while they wait, and then captured.
        invoke = TimedRecorder(clock, {}, {('age', 'a'): age_reply(500), ('age', 'b'): age_reply(400), ('age', 'c'): age_reply(None)},
                               then=lambda argv: setattr(clock, 'now', clock.now + 3 * 3600) if argv[0] == 'capture' and 'c' in argv else None)
        code, alert_calls = self.run_schedule(['a', 'b', 'c'], invoke, clock=clock)
        self.assertEqual(self.captured(invoke), ['c', 'a', 'b'])
        self.assertEqual(code, schedule.EXIT_FAILED)
        self.assertEqual([call for call in alert_calls if call[2] != 'c'], [
            ['backup_stale', '--database', tenant, '--age-seconds', str(age + 3 * 3600), '--rpo-seconds', '3600']
            for tenant, age in (('a', 500), ('b', 400))])

    def test_the_tenants_waiting_are_named_while_another_is_still_captured(self):
        clock, seen = Clock(), []

        def slow(argv):
            if argv[0] == 'capture' and 'c' in argv:
                clock.now += schedule.RPO_SECONDS
                time.sleep(0.5)  # still capturing c: the alerts must already be out
                seen.extend(alerts)
            return Recorder({('age', 'a'): age_reply(500), ('age', 'b'): age_reply(400), ('age', 'c'): age_reply(None)})(argv)

        alerts: list[list[str]] = []
        with mock.patch.object(schedule, 'WAITING_CHECK_SECONDS', 0.05), tempfile.TemporaryDirectory() as work, \
                contextlib.redirect_stderr(io.StringIO()):
            schedule.run(dataclasses.replace(CONFIG, work_root=Path(work)), now=NOON, tenants=lambda: ['a', 'b', 'c'], invoke=slow,
                         alert=lambda argv: alerts.append(argv) or 0, clock=clock)
        self.assertEqual([call[2] for call in seen], ['a', 'b'])

    def test_a_capture_ended_at_its_ceiling_is_named_in_the_alert(self):
        _code, alert_calls = self.run_schedule(['a'], Recorder({('capture', 'a'): (cli.EXIT_REFUSED, '{"reason": "stage_ceiling"}')}))
        self.assertEqual(alert_calls, [['backup_failed', '--database', 'a', '--reason', 'hourly capture failed: stage_ceiling']])

    def test_a_tenant_that_held_up_the_last_run_goes_after_the_others(self):
        for record in ({'outcome': 'failed', 'duration_seconds': 1}, {'outcome': 'started', 'duration_seconds': None},
                       {'outcome': 'captured', 'duration_seconds': schedule.RPO_SECONDS + 1}):
            with self.subTest(record=record), tempfile.TemporaryDirectory() as work:
                config = dataclasses.replace(CONFIG, work_root=Path(work))
                schedule.runs.write_run(Path(work), 'b', record)
                invoke = Recorder({('age', 'a'): age_reply(100), ('age', 'b'): age_reply(3000)})
                self.run_schedule(['a', 'b'], invoke, config=config)
                self.assertEqual(self.captured(invoke), ['a', 'b'])

    def test_a_killed_run_leaves_the_tenant_in_flight_recorded_as_unfinished(self):
        with tempfile.TemporaryDirectory() as work:
            config = dataclasses.replace(CONFIG, work_root=Path(work))

            def killed(argv):
                if argv[0] == 'capture':
                    raise KeyboardInterrupt
                return Recorder()(argv)

            with self.assertRaises(KeyboardInterrupt):
                self.run_schedule(['a'], killed, config=config)
            self.assertEqual(outcome_of(work, 'a'), 'started')

    def test_a_refusal_with_a_name_is_named_in_the_alert_and_no_other_text_is(self):
        for report, reason in (('{"reason": "object_storage_unsupported"}', 'hourly capture failed: object_storage_unsupported'),
                               ('{"reason": "artifact_stalled"}', 'hourly capture failed: artifact_stalled'),
                               ('{"reason": "/srv/private"}', 'hourly capture failed'), ('', 'hourly capture failed')):
            with self.subTest(report=report):
                _code, alert_calls = self.run_schedule(['a'], Recorder({('capture', 'a'): (cli.EXIT_REFUSED, report)}))
                self.assertEqual(alert_calls, [['backup_failed', '--database', 'a', '--reason', reason]])

    def test_a_stop_signal_during_a_capture_names_the_tenant_in_flight_and_the_rest(self):
        def stop_in_b(argv):
            if argv[:1] == ['capture'] and argv[argv.index('--tenant') + 1] == 'b':
                raise schedule.RunTerminated

        invoke = Recorder()
        calls = invoke.__call__

        def invoke_with_stop(argv):
            result = calls(argv)
            stop_in_b(argv)
            return result

        with tempfile.TemporaryDirectory() as work:
            config = dataclasses.replace(CONFIG, work_root=Path(work))
            code, alert_calls = self.run_schedule(['a', 'b', 'c'], invoke_with_stop, config=config)
            self.assertEqual((outcome_of(work, 'a'), outcome_of(work, 'b')), ('captured', 'failed'))
        self.assertEqual(code, schedule.EXIT_FAILED)
        self.assertEqual(alert_calls, [['backup_failed', '--database', 'b', '--reason', schedule.REASON_INTERRUPTED],
                                       ['backup_failed', '--database', 'c', '--reason', schedule.REASON_NOT_REACHED]])

    def test_a_stop_signal_swallowed_by_a_failing_capture_still_starts_nothing_more(self):
        stop = schedule.threading.Event()
        invoke = Recorder()

        def swallowing(argv):
            if argv[0] == 'capture' and argv[argv.index('--tenant') + 1] == 'a':
                stop.set()  # the handler ran, but a failing upload abort turned the exception into a plain failure
                return cli.EXIT_REFUSED, ''
            return invoke(argv)

        alert_calls: list[list[str]] = []
        with tempfile.TemporaryDirectory() as work, contextlib.redirect_stderr(io.StringIO()):
            config = schedule.ScheduleConfig(Path(work), Path('/data'), Path('/usr/bin/pg_dump'), pg_user='postgres')
            code = schedule.run(config, now=DAILY_HOUR, tenants=lambda: ['a', 'b', 'c'], invoke=swallowing,
                                alert=lambda argv: alert_calls.append(argv) or 0, stop=stop)
            owed = [config.daily_marker(t).exists() for t in ('a', 'b', 'c')]
        self.assertEqual(code, schedule.EXIT_FAILED)
        self.assertEqual(self.captured(invoke), [])
        named = sorted(call[call.index('--database') + 1] for call in alert_calls)
        self.assertEqual(sorted(set(named)), ['a', 'b', 'c'])
        self.assertEqual(owed, [True, True, True])

    def test_the_stop_signal_handler_is_installed_by_main(self):
        with mock.patch.object(schedule.signal, 'signal') as install, mock.patch.object(schedule, 'run', return_value=0):
            schedule.main({schedule.ENV_WORK_ROOT: '/w', schedule.ENV_DATA_DIR: '/d', schedule.ENV_PG_DUMP: '/p'})
        self.assertEqual(install.call_args.args[0], schedule.signal.SIGTERM)
        with self.assertRaises(schedule.RunTerminated):
            install.call_args.args[1](schedule.signal.SIGTERM, None)

    def test_a_tenant_whose_last_run_failed_goes_after_the_others(self):
        with tempfile.TemporaryDirectory() as work:
            config = schedule.ScheduleConfig(Path(work), Path('/data'), Path('/usr/bin/pg_dump'), pg_user='postgres')
            schedule.runs.write_run(Path(work), 'b', {'outcome': 'failed'})
            invoke = Recorder({('age', 'a'): age_reply(100), ('age', 'b'): age_reply(3000), ('age', 'c'): age_reply(50)})
            self.run_schedule(['a', 'b', 'c'], invoke, config=config)
        self.assertEqual(self.captured(invoke), ['a', 'c', 'b'])

    def test_one_outcome_per_run_failed_over_held_over_captured(self):
        cases = [
            ({('capture', 'a', 'hourly'): (cli.EXIT_REFUSED, ''), ('capture', 'a', 'daily'): (cli.EXIT_HELD, '')}, 'failed'),
            ({('capture', 'a', 'hourly'): (cli.EXIT_HELD, '')}, 'held'),
            ({}, 'captured'),
        ]
        for replies, expected in cases:
            with self.subTest(expected=expected), tempfile.TemporaryDirectory() as work:
                config = schedule.ScheduleConfig(Path(work), Path('/data'), Path('/usr/bin/pg_dump'), pg_user='postgres')
                self.run_schedule(['a'], Recorder(replies), now=DAILY_HOUR, config=config)
                self.assertEqual(outcome_of(work, 'a'), expected)

    def test_the_record_of_a_tenant_no_longer_in_the_registry_is_removed(self):
        with tempfile.TemporaryDirectory() as work:
            config = schedule.ScheduleConfig(Path(work), Path('/data'), Path('/usr/bin/pg_dump'), pg_user='postgres')
            schedule.runs.write_run(Path(work), 'gone', {'outcome': 'captured'})
            self.run_schedule(['a'], Recorder(), config=config)
            self.assertEqual(sorted(schedule.runs.read_runs(Path(work))), ['a'])

    def test_each_tenants_duration_and_bytes_are_recorded_and_status_reads_them(self):
        report = json.dumps({'ciphertext_bytes': 1000, 'contents_object_bytes': 234})
        with tempfile.TemporaryDirectory() as work:
            config = schedule.ScheduleConfig(Path(work), Path('/data'), Path('/usr/bin/pg_dump'), pg_user='postgres')
            clock = Clock()
            invoke = TimedRecorder(clock, {'capture': 7.5},
                                   {('capture', 'a', 'hourly'): (cli.EXIT_OK, report), ('capture', 'b', 'hourly'): (cli.EXIT_HELD, '')})
            self.run_schedule(['a', 'b'], invoke, config=config, clock=clock)
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                code = cli.main(['status', '--record', str(Path(work) / 'absent.json'), '--work-root', work])
            self.assertEqual(code, cli.EXIT_NOT_VERIFIED)  # no drill record: the exit code is the drill's, unchanged
            tenant_runs = json.loads(stdout.getvalue())['tenant_runs']
        self.assertEqual(sorted(tenant_runs), ['a', 'b'])
        self.assertEqual((tenant_runs['a']['outcome'], tenant_runs['a']['database_bytes'], tenant_runs['a']['object_bytes']),
                         ('captured', 1000, 234))
        self.assertEqual(tenant_runs['a']['duration_seconds'], 7.5)
        self.assertEqual(tenant_runs['b']['outcome'], 'held')

    def test_a_run_record_that_cannot_be_written_is_an_alert(self):
        with tempfile.TemporaryDirectory() as work:
            blocked = Path(work) / 'file'
            blocked.write_text('x', encoding='utf-8')
            config = schedule.ScheduleConfig(blocked, Path('/data'), Path('/usr/bin/pg_dump'), pg_user='postgres')
            code, alert_calls = self.run_schedule(['a'], Recorder(), config=config)
        self.assertEqual((code, alert_calls[0][-1]), (schedule.EXIT_FAILED, schedule.REASON_RUN_RECORD))

    def test_the_daily_hour_adds_a_daily_capture(self):
        invoke = Recorder()
        self.run_schedule(['a'], invoke, now=DAILY_HOUR)
        kinds = [call[call.index('--kind') + 1] for call in invoke.calls if call[0] == 'capture']
        self.assertEqual(kinds, ['hourly', 'daily'])

    def test_a_failed_capture_alerts_and_does_not_stop_the_other_tenants(self):
        invoke = Recorder({('capture', 'a', 'hourly'): (cli.EXIT_REFUSED, '')})
        code, alert_calls = self.run_schedule(['a', 'b'], invoke)
        self.assertEqual(code, schedule.EXIT_FAILED)
        self.assertEqual(alert_calls, [['backup_failed', '--database', 'a', '--reason', 'hourly capture failed']])
        self.assertIn(('age', 'b'), invoke.commands())
        self.assertNotIn(('age', 'a'), invoke.commands()[2:])  # no freshness check after the failed capture

    def test_a_capture_held_by_a_release_is_skipped_without_an_alert_or_a_failure(self):
        invoke = Recorder({('capture', 'a', 'hourly'): (cli.EXIT_HELD, '')})
        code, alert_calls = self.run_schedule(['a', 'b'], invoke)
        self.assertEqual((code, alert_calls), (schedule.EXIT_OK, []))
        # The retention prune and the freshness check still run for the held tenant.
        self.assertEqual(invoke.commands()[2:], [('capture', 'a'), ('prune', 'a'), ('age', 'a'),
                                                 ('capture', 'b'), ('prune', 'b'), ('age', 'b')])

    def test_a_held_daily_capture_does_not_skip_the_hourly_one(self):
        invoke = Recorder({('capture', 'a', 'daily'): (cli.EXIT_HELD, '')})
        with tempfile.TemporaryDirectory() as work:
            config = schedule.ScheduleConfig(Path(work), Path('/data'), Path('/usr/bin/pg_dump'), pg_user='postgres')
            code, alert_calls = self.run_schedule(['a'], invoke, now=DAILY_HOUR, config=config)
        self.assertEqual((code, alert_calls), (schedule.EXIT_OK, []))
        self.assertEqual([call[call.index('--kind') + 1] for call in invoke.calls if call[0] == 'capture'],
                         ['hourly', 'daily'])

    def test_a_daily_marker_that_cannot_be_written_is_an_alert_not_a_silent_loss(self):
        invoke = Recorder({('capture', 'a', 'daily'): (cli.EXIT_HELD, '')})
        with tempfile.TemporaryDirectory() as work:
            blocked = Path(work) / 'file'
            blocked.write_text('x', encoding='utf-8')  # the work root is a file: no directory can be made under it
            config = schedule.ScheduleConfig(blocked, Path('/data'), Path('/usr/bin/pg_dump'), pg_user='postgres')
            code, alert_calls = self.run_schedule(['a'], invoke, now=DAILY_HOUR, config=config)
        self.assertEqual(code, schedule.EXIT_FAILED)
        self.assertEqual([call[-1] for call in alert_calls], [schedule.REASON_RUN_RECORD, schedule.REASON_DAILY_MARKER])

    def test_a_daily_capture_a_release_held_is_taken_at_the_first_later_run_and_then_no_more(self):
        with tempfile.TemporaryDirectory() as work:
            config = schedule.ScheduleConfig(Path(work), Path('/data'), Path('/usr/bin/pg_dump'), pg_user='postgres')
            held = Recorder({('capture', 'a', 'daily'): (cli.EXIT_HELD, '')})
            code, alert_calls = self.run_schedule(['a'], held, now=DAILY_HOUR, config=config)
            self.assertEqual((code, alert_calls), (schedule.EXIT_OK, []))
            self.assertTrue(config.daily_marker('a').exists())
            kinds = lambda recorder: [call[call.index('--kind') + 1] for call in recorder.calls if call[0] == 'capture']  # noqa: E731
            later = Recorder()
            self.run_schedule(['a'], later, now=NOON, config=config)  # still owed: the daily runs again with the hourly
            self.assertEqual(kinds(later), ['hourly', 'daily'])
            self.assertFalse(config.daily_marker('a').exists())
            after = Recorder()
            self.run_schedule(['a'], after, now=NOON, config=config)
            self.assertEqual(kinds(after), ['hourly'])

    def test_a_daily_that_stays_held_stays_owed_without_an_alert(self):
        with tempfile.TemporaryDirectory() as work:
            config = schedule.ScheduleConfig(Path(work), Path('/data'), Path('/usr/bin/pg_dump'), pg_user='postgres')
            held = Recorder({('capture', 'a', 'daily'): (cli.EXIT_HELD, '')})
            for now in (DAILY_HOUR, NOON, NOON):
                code, alert_calls = self.run_schedule(['a'], held, now=now, config=config)
                self.assertEqual((code, alert_calls), (schedule.EXIT_OK, []))
            self.assertTrue(config.daily_marker('a').exists())

    def test_a_tenant_held_past_the_rpo_is_still_reported_stale(self):
        invoke = Recorder({('capture', 'a', 'hourly'): (cli.EXIT_HELD, ''),
                           ('age', 'a'): (cli.EXIT_NOT_VERIFIED, STALE_REPORT)})
        code, alert_calls = self.run_schedule(['a'], invoke)
        self.assertEqual(code, schedule.EXIT_FAILED)
        self.assertEqual(alert_calls[0][0], 'backup_stale')

    def test_a_failed_prune_alerts(self):
        code, alert_calls = self.run_schedule(['a'], Recorder({('prune', 'a'): (cli.EXIT_REFUSED, '')}))
        self.assertEqual(code, schedule.EXIT_FAILED)
        self.assertEqual(alert_calls, [['backup_failed', '--database', 'a', '--reason', schedule.REASON_PRUNE]])

    def test_a_tenant_whose_newest_capture_is_older_than_the_rpo_is_reported_stale(self):
        code, alert_calls = self.run_schedule(['a'], Recorder({('age', 'a'): (cli.EXIT_NOT_VERIFIED, STALE_REPORT)}))
        self.assertEqual(code, schedule.EXIT_FAILED)
        self.assertEqual(alert_calls, [['backup_stale', '--database', 'a', '--age-seconds', '4000',
                                        '--rpo-seconds', '3600']])

    def test_a_tenant_with_no_complete_backup_is_a_failure(self):
        report = json.dumps({'age_seconds': None, 'stale': True})
        code, alert_calls = self.run_schedule(['a'], Recorder({('age', 'a'): (cli.EXIT_NOT_VERIFIED, report)}))
        self.assertEqual(code, schedule.EXIT_FAILED)
        self.assertEqual(alert_calls[0][-1], schedule.REASON_NO_BACKUP)

    def test_an_age_check_that_cannot_run_is_a_failure(self):
        code, alert_calls = self.run_schedule(['a'], Recorder({('age', 'a'): (cli.EXIT_REFUSED, '')}))
        self.assertEqual((code, alert_calls[0][-1]), (schedule.EXIT_FAILED, schedule.REASON_AGE_CHECK))

    def test_an_unreadable_registry_alerts_once_and_captures_nothing(self):
        def broken():
            raise BackupError('no registry')

        invoke = Recorder()
        alert_calls: list[list[str]] = []
        with contextlib.redirect_stderr(io.StringIO()):
            code = schedule.run(CONFIG, now=NOON, tenants=broken, invoke=invoke,
                                alert=lambda argv: alert_calls.append(argv) or 0)
        self.assertEqual((code, invoke.calls), (schedule.EXIT_FAILED, []))
        self.assertEqual(alert_calls[0][:3], ['backup_failed', '--database', schedule.REGISTRY_TARGET])

    def test_a_host_with_no_tenant_succeeds_without_a_command(self):
        invoke = Recorder()
        self.assertEqual(self.run_schedule([], invoke), (schedule.EXIT_OK, []))
        self.assertEqual(invoke.calls, [])

    def test_a_filesystem_store_is_passed_to_every_command(self):
        config = schedule.ScheduleConfig(Path('/w'), Path('/d'), Path('/pg_dump'), store_root=Path('/store'))
        invoke = Recorder()
        with contextlib.redirect_stderr(io.StringIO()):
            schedule.run(config, now=NOON, tenants=lambda: ['a'], invoke=invoke, alert=lambda _a: 0)
        for call in invoke.calls:
            self.assertEqual(call[call.index('--store-root') + 1], '/store')


class TestConfiguration(unittest.TestCase):
    def test_the_required_variables_are_named_when_missing(self):
        with self.assertRaisesRegex(BackupError, schedule.ENV_WORK_ROOT):
            schedule.ScheduleConfig.from_environment({})

    def test_the_optional_variables_may_be_absent(self):
        config = schedule.ScheduleConfig.from_environment({
            schedule.ENV_WORK_ROOT: '/w', schedule.ENV_DATA_DIR: '/d', schedule.ENV_PG_DUMP: '/p',
        })
        self.assertEqual((config.pg_host, config.store_root), (None, None))


@unittest.skipUnless(shutil.which('node'), 'node reads the tenant registry')
class TestRegistryList(unittest.TestCase):
    def test_the_list_is_the_tenants_the_release_would_capture(self):
        with tempfile.TemporaryDirectory() as directory:
            registry = Path(directory) / 'registry.json'
            registry.write_text(json.dumps({'schemaVersion': 1, 'snapshotRevision': 1, 'targets': [
                {'host': 'a.example', 'tenantId': 'acme', 'database': 'liwan_acme', 'filestore': 'liwan_acme',
                 'enabled': True, 'registryRevision': 1},
                {'host': 'b.example', 'tenantId': 'paused', 'database': 'liwan_paused', 'filestore': 'liwan_paused',
                 'enabled': False, 'registryRevision': 1},
                {'host': 'c.example', 'tenantId': 'gone', 'database': 'liwan_gone', 'filestore': 'liwan_gone',
                 'enabled': False, 'retired': True, 'registryRevision': 2},
            ]}), encoding='utf-8')
            with mock.patch.dict(os.environ, {cli.REGISTRY_ENVIRONMENT_VARIABLE: str(registry)}):
                self.assertEqual(sorted(cli.registry_tenants()), ['acme', 'paused'])
            missing = Path(directory) / 'absent.json'
            with mock.patch.dict(os.environ, {cli.REGISTRY_ENVIRONMENT_VARIABLE: str(missing)}):
                self.assertEqual(cli.registry_tenants(), [])

    def test_the_databases_include_retired_tenants_and_a_missing_file_binds_nothing(self):
        with tempfile.TemporaryDirectory() as directory:
            registry = Path(directory) / 'registry.json'
            registry.write_text(json.dumps({'schemaVersion': 1, 'snapshotRevision': 1, 'targets': [
                {'host': 'a.example', 'tenantId': 'acme', 'database': 'liwan_acme', 'filestore': 'liwan_acme',
                 'enabled': True, 'registryRevision': 1},
                {'host': 'c.example', 'tenantId': 'gone', 'database': 'liwan_gone', 'filestore': 'liwan_gone',
                 'enabled': False, 'retired': True, 'registryRevision': 2},
            ]}), encoding='utf-8')
            self.assertEqual(sorted(cli.registry_databases(registry)), ['liwan_acme', 'liwan_gone'])
            self.assertEqual(cli.registry_databases(Path(directory) / 'absent.json'), [])
            with self.assertRaises(BackupError):
                cli.registry_databases(registry, run=lambda argv: (0, 'Bad-Name\n'))
            with self.assertRaises(BackupError):
                cli.registry_databases(registry, run=lambda argv: (1, ''))


class TestUnits(unittest.TestCase):
    SERVICE = (HERE / 'liwan-tenant-backup.service').read_text()
    TIMER = (HERE / 'liwan-tenant-backup.timer').read_text()
    EXAMPLE = (HERE / 'tenant-backup.env.example').read_text()

    def test_the_service_runs_the_schedule_module_once_per_start_from_the_checkout(self):
        self.assertIn('Type=oneshot', self.SERVICE)
        self.assertIn('ExecStart=/usr/bin/python3 -B -m deploy.backup.schedule', self.SERVICE)
        self.assertIn('WorkingDirectory=/opt/liwan/current', self.SERVICE)
        self.assertIn('EnvironmentFile=/etc/liwan/tenant-backup.env', self.SERVICE)
        self.assertIn('NoNewPrivileges=true', self.SERVICE)

    def test_the_service_provides_the_lock_directory_the_package_defaults_to_and_keeps_it_between_runs(self):
        # RuntimeDirectoryPreserve=yes is what keeps the directory when the oneshot stops; without it a release and the next
        # capture would meet a different directory. PrivateTmp stays: nothing depends on /tmp any more.
        for line in (f'RuntimeDirectory={LOCK_DIR_NAME}', 'RuntimeDirectoryMode=0700', 'RuntimeDirectoryPreserve=yes',
                     'PrivateTmp=true'):
            with self.subTest(line=line):
                self.assertRegex(self.SERVICE, rf'(?m)^{re.escape(line)}$')
        self.assertEqual(DEFAULT_LOCK_DIR, Path('/run') / LOCK_DIR_NAME)

    def test_the_example_documents_the_override_and_leaves_it_unset(self):
        self.assertRegex(self.EXAMPLE, rf'(?m)^# {LOCK_DIR_ENV}=')
        self.assertNotRegex(self.EXAMPLE, rf'(?m)^{LOCK_DIR_ENV}=')

    def test_the_timer_fires_every_hour_and_starts_that_service(self):
        self.assertRegex(self.TIMER, r'OnCalendar=\*-\*-\* \*:15:00')
        self.assertIn('Persistent=true', self.TIMER)
        self.assertIn('Unit=liwan-tenant-backup.service', self.TIMER)
        self.assertIn('WantedBy=timers.target', self.TIMER)

    def test_the_unit_sets_no_total_time(self):
        self.assertRegex(self.SERVICE, r'(?m)^TimeoutStartSec=infinity$')

    def test_the_unit_leaves_the_run_time_to_report_after_the_stop_signal(self):
        self.assertRegex(self.SERVICE, r'(?m)^TimeoutStopSec=\d+$')

    def test_no_secret_value_is_written_in_a_unit_or_the_example(self):
        for text in (self.SERVICE, self.TIMER, self.EXAMPLE):
            self.assertNotRegex(text, r'(?m)^(?:Environment=)?[A-Z_]*(?:KEY|SECRET|PASSWORD|TOKEN)=[^\s<#]')

    def test_the_example_lists_every_variable_the_run_reads(self):
        source = (Path(schedule.__file__)).read_text()
        names = set(re.findall(r"'(LIWAN_TENANT_BACKUP_[A-Z_]+)'", source))
        for name in sorted(names | {cli.REGISTRY_ENVIRONMENT_VARIABLE}):
            with self.subTest(name=name):
                self.assertIn(name, self.EXAMPLE)

    def test_the_example_holds_both_key_sets(self):
        for name in ('LIWAN_BACKUP_S3_ACCESS_KEY', 'LIWAN_BACKUP_S3_PRUNE_ACCESS_KEY',
                     'LIWAN_BACKUP_S3_PRUNE_SECRET_KEY'):
            self.assertIn(name, self.EXAMPLE)

    @unittest.skipUnless(shutil.which('systemd-analyze'), 'systemd-analyze is a Linux host tool')
    def test_the_units_pass_systemd_analyze_verify(self):
        result = subprocess.run(
            ['systemd-analyze', 'verify', str(HERE / 'liwan-tenant-backup.service'), str(HERE / 'liwan-tenant-backup.timer')],
            check=False, capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == '__main__':
    unittest.main()
