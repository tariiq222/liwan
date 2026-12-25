# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The scheduled tenant backup run: which tenants, which kinds, what alerts, and its systemd units.

Nothing here opens a socket or starts a database: the backup commands and the alert sender are
replaced by recorders, and the registry list is read by the real resolver from a temporary file.
"""
from __future__ import annotations

import contextlib
import dataclasses
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from deploy import alerts
from deploy.backup import cli, reports, schedule
from deploy.backup.errors import BackupBusyError, BackupError
from deploy.backup.lock import DEFAULT_LOCK_DIR, LOCK_DIR_ENV, LOCK_DIR_NAME

HERE = Path(__file__).resolve().parent / 'control-plane'
BEFORE_DAILY = datetime(2026, 12, 8, 1, 15, tzinfo=timezone.utc)
NOON = datetime(2026, 12, 8, 12, 15, tzinfo=timezone.utc)
DAILY_HOUR = datetime(2026, 12, 8, schedule.DAILY_CAPTURE_HOUR_UTC, 15, tzinfo=timezone.utc)
CONFIG = schedule.ScheduleConfig(
    work_root=Path('/work'), data_dir=Path('/data'), pg_dump=Path('/usr/bin/pg_dump'), pg_user='postgres',
)
STALE_REPORT = json.dumps({'age_seconds': 4000.4, 'stale': True})
BUSY = (cli.EXIT_HELD, json.dumps({'status': 'refused', 'reason': BackupBusyError.CODE}))


def ok_reply(argv, at=DAILY_HOUR, **sizes):
    if argv[0] != 'capture':
        return cli.EXIT_OK, '{}'
    source = argv[argv.index('--tenant') + 1] if '--tenant' in argv else 'control-plane'
    return cli.EXIT_OK, json.dumps({
        'status': 'captured', 'tenant': source, 'kind': argv[argv.index('--kind') + 1],
        'captured_at': at.strftime('%Y-%m-%dT%H%M%SZ'), **sizes,
    })


class Recorder:
    """Stands for the backup CLI: records each argv and answers by command, optionally per tenant."""

    def __init__(self, replies=None):
        self.calls: list[list[str]] = []
        self.replies = replies or {}

    def __call__(self, argv):
        self.calls.append(argv)
        tenant = argv[argv.index('--tenant') + 1]
        key = (argv[0], tenant, argv[argv.index('--kind') + 1] if '--kind' in argv else None)
        return self.replies.get(key, self.replies.get((argv[0], tenant), age_reply(60) if argv[0] == 'age' else ok_reply(argv)))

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



def age_reply_for(measured_at, *, daily_at):
    return cli.EXIT_OK, json.dumps({
        'measured_at': measured_at.isoformat(),
        'newest_captured_at': (measured_at - timedelta(minutes=1)).isoformat(),
        'newest_daily_captured_at': daily_at.isoformat(),
        'age_seconds': 60, 'stale': False,
    })


def outcome_of(work, tenant):
    return schedule.runs.read_runs(Path(work))[tenant]['outcome']


class TestRun(unittest.TestCase):
    def run_schedule(self, tenants, invoke, now=BEFORE_DAILY, config=CONFIG, clock=None):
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
        prune = invoke.calls[3]
        self.assertEqual(prune[prune.index('--work-root') + 1], capture[capture.index('--work-root') + 1])  # the survivor proof stages there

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
                               then=lambda argv: setattr(clock, 'now', clock.now + 3 * 3600) if argv[0] == 'capture' and 'c' in argv and 'hourly' in argv else None)
        code, alert_calls = self.run_schedule(['a', 'b', 'c'], invoke, now=NOON, clock=clock)
        hourly = [call[call.index('--tenant') + 1] for call in invoke.calls if call[0] == 'capture' and 'hourly' in call]
        self.assertEqual(hourly, ['c', 'a', 'b'])
        self.assertEqual(code, schedule.EXIT_FAILED)
        self.assertEqual([call for call in alert_calls if call[2] != 'c'], [
            ['backup_stale', '--database', tenant, '--age-seconds', str(age + 3 * 3600), '--rpo-seconds', '3600']
            for tenant, age in (('a', 500), ('b', 400))])

    def test_the_tenants_waiting_are_named_while_another_is_still_captured(self):
        clock, seen = Clock(), []

        def slow(argv):
            if argv[0] == 'capture' and 'c' in argv and 'hourly' in argv:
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

    def test_an_alert_during_capture_cannot_enter_the_capture_receipt(self):
        capture_started = threading.Event()
        alert_written = threading.Event()
        receipt = {'status': 'captured', 'tenant': 'a', 'kind': 'hourly', 'captured_at': '2026-12-08T011500Z'}
        deliveries = []

        def capture(_args, _runner, _tools):
            capture_started.set()
            self.assertTrue(alert_written.wait(5), 'the waiting alert did not finish during capture')
            cli._write_json(receipt)
            return cli.EXIT_OK

        def alert_waiting_tenant():
            if capture_started.wait(5):
                try:
                    alerts.main(['backup_stale', '--database', 'b', '--age-seconds', '4000'], now=BEFORE_DAILY,
                                env={'LIWAN_ALERT_SMTP_HOST': 'smtp.example', 'LIWAN_ALERT_SMTP_FROM': 'backup@example.com',
                                     'LIWAN_ALERT_SMTP_TO': 'owner@example.com'},
                                transports=alerts.Transports(email=deliveries.append))
                finally:
                    alert_written.set()

        with contextlib.redirect_stdout(io.StringIO()) as stdout, mock.patch.object(cli, '_run_capture', capture):
            waiter = threading.Thread(target=alert_waiting_tenant)
            waiter.start()
            try:
                code, output = schedule.invoke_cli(CONFIG.capture_arguments('a', 'hourly'))
            finally:
                waiter.join(timeout=5)
        self.assertEqual(code, cli.EXIT_OK)
        self.assertEqual(len(deliveries), 1)
        self.assertEqual(output, json.dumps(receipt, indent=2, sort_keys=True) + '\n')
        self.assertEqual(json.loads(stdout.getvalue())['target'], 'b')

    def test_success_without_a_receipt_for_this_source_and_kind_is_a_failed_capture(self):
        for payload in ({}, {'status': 'captured', 'tenant': 'b', 'kind': 'hourly'},
                        {'status': 'captured', 'tenant': 'a', 'kind': 'daily'}):
            with self.subTest(payload=payload), tempfile.TemporaryDirectory() as work:
                config = dataclasses.replace(CONFIG, work_root=Path(work))
                invoke = Recorder({('capture', 'a'): (cli.EXIT_OK, json.dumps(payload))})
                code, alerts = self.run_schedule(['a'], invoke, config=config)
                self.assertEqual((code, outcome_of(work, 'a')), (schedule.EXIT_FAILED, 'failed'))
                self.assertEqual(alerts[-1][-1], 'hourly capture did not return its receipt')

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
            later = Recorder()
            self.run_schedule(['a', 'b', 'c'], later, now=NOON, config=config)
            owed = [call[call.index('--tenant') + 1] for call in later.calls if '--kind' in call and 'daily' in call]
        self.assertEqual(code, schedule.EXIT_FAILED)
        self.assertEqual(self.captured(invoke), [])
        named = sorted(call[call.index('--database') + 1] for call in alert_calls)
        self.assertEqual(sorted(set(named)), ['a', 'b', 'c'])
        self.assertEqual(sorted(owed), ['a', 'b', 'c'])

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
        receipt = ok_reply(['capture', '--tenant', 'a', '--kind', 'hourly'], ciphertext_bytes=1000, contents_object_bytes=234)
        with tempfile.TemporaryDirectory() as work:
            config = schedule.ScheduleConfig(Path(work), Path('/data'), Path('/usr/bin/pg_dump'), pg_user='postgres')
            clock = Clock()
            invoke = TimedRecorder(clock, {'capture': 7.5},
                                   {('capture', 'a', 'hourly'): receipt, ('capture', 'b', 'hourly'): (cli.EXIT_HELD, '')})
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
        self.assertIn(('age', 'a'), invoke.commands()[2:])

    def test_a_capture_held_by_a_release_is_skipped_without_an_alert_or_a_failure(self):
        invoke = Recorder({('capture', 'a', 'hourly'): (cli.EXIT_HELD, '')})
        code, alert_calls = self.run_schedule(['a', 'b'], invoke)
        self.assertEqual((code, alert_calls), (schedule.EXIT_OK, []))
        # The retention prune and the freshness check still run for the held tenant.
        self.assertEqual(invoke.commands()[2:], [('capture', 'a'), ('prune', 'a'), ('age', 'a'),
                                                 ('capture', 'b'), ('prune', 'b'), ('age', 'b')])

    def test_a_transient_daily_failure_retries_once_on_the_next_tick(self):
        with tempfile.TemporaryDirectory() as work:
            config = dataclasses.replace(CONFIG, work_root=Path(work))
            for hours, expected in ((0, ['hourly', 'daily']), (1, ['hourly', 'daily']), (2, ['hourly'])):
                invoke = Recorder({('capture', 'a', 'daily'): (cli.EXIT_TRANSIENT, '')})
                self.run_schedule(['a'], invoke, now=DAILY_HOUR + timedelta(hours=hours), config=config)
                self.assertEqual([call[call.index('--kind') + 1] for call in invoke.calls if call[0] == 'capture'], expected)

    def test_an_hourly_failure_is_followed_by_freshness_check(self):
        invoke = Recorder({('capture', 'a', 'hourly'): (cli.EXIT_REFUSED, ''), ('age', 'a'): age_reply(4000)})
        code, alerts = self.run_schedule(['a'], invoke)
        self.assertEqual(code, schedule.EXIT_FAILED)
        self.assertEqual([call[0] for call in alerts], ['backup_failed', 'backup_stale'])
        self.assertEqual(invoke.commands()[-1], ('age', 'a'))

    def test_multiple_daily_hour_ticks_produce_only_one_daily_per_utc_date(self):
        with tempfile.TemporaryDirectory() as work:
            config = dataclasses.replace(CONFIG, work_root=Path(work))
            first, second = Recorder(), Recorder()
            self.run_schedule(['a'], first, now=DAILY_HOUR, config=config)
            self.run_schedule(['a'], second, now=DAILY_HOUR + timedelta(minutes=30), config=config)
            self.assertEqual([call[call.index('--kind') + 1] for call in second.calls if call[0] == 'capture'], ['hourly'])

    def test_a_held_daily_is_not_captured_under_yesterdays_date(self):
        with tempfile.TemporaryDirectory() as work:
            config = dataclasses.replace(CONFIG, work_root=Path(work))
            held, next_day = Recorder({('capture', 'a', 'daily'): (cli.EXIT_HELD, '')}), Recorder()
            self.run_schedule(['a'], held, now=DAILY_HOUR, config=config)
            self.run_schedule(['a'], next_day, now=DAILY_HOUR + timedelta(hours=23), config=config)
            self.assertEqual([call[call.index('--kind') + 1] for call in next_day.calls if call[0] == 'capture'], ['hourly'])

    def test_upload_completion_reports_a_prior_gap_even_when_the_new_copy_is_fresh(self):
        clock = Clock()
        invoke = TimedRecorder(clock, {'capture': 121}, {('age', 'a'): age_reply(3500)})

        def read_after_upload(argv):
            if argv[0] == 'age' and clock.now:
                return age_reply(121)
            return invoke(argv)

        code, alerts = self.run_schedule(['a'], read_after_upload, clock=clock)
        self.assertEqual(code, schedule.EXIT_FAILED)
        self.assertEqual([(call[0], call[call.index('--age-seconds') + 1]) for call in alerts], [('backup_stale', '3621')])

    def test_a_retired_source_reported_by_capture_is_neither_pruned_nor_alerted(self):
        invoke = Recorder({('capture', 'a', 'hourly'): (cli.EXIT_OK, '{"status":"skipped","reason":"retired","source":"a"}')})
        code, alerts = self.run_schedule(['a'], invoke)
        self.assertEqual((code, alerts), (schedule.EXIT_OK, []))
        self.assertEqual(invoke.commands(), [('age', 'a'), ('capture', 'a')])

    def test_a_two_day_old_daily_without_a_ledger_is_already_failed_before_todays_due_time(self):
        age = age_reply_for(BEFORE_DAILY, daily_at=BEFORE_DAILY - timedelta(days=2))
        recorder = Recorder({('age', 'a'): age})
        code, alerts = self.run_schedule(['a'], recorder)
        self.assertEqual(code, schedule.EXIT_FAILED)
        expected = (BEFORE_DAILY - timedelta(days=1)).date().isoformat()
        self.assertIn(['backup_failed', '--database', 'a', '--reason', f'{schedule.REASON_DAILY_FAILED} ({expected} UTC)'], alerts)

    def test_missed_daily_is_recorded_once_on_either_side_of_cutoff(self):
        for observed in (BEFORE_DAILY, DAILY_HOUR):
            with self.subTest(observed=observed), tempfile.TemporaryDirectory() as work:
                config = dataclasses.replace(CONFIG, work_root=Path(work))
                old_daily = observed - timedelta(days=2)
                closed = (observed - timedelta(days=1)).date().isoformat()
                uploaded = False

                def invoke(argv):
                    nonlocal uploaded
                    if argv[0] == 'age':
                        return age_reply_for(observed, daily_at=observed - timedelta(minutes=2) if uploaded else old_daily)
                    if argv[0] == 'capture' and argv[argv.index('--kind') + 1] == 'daily':
                        uploaded = True
                    return ok_reply(argv, observed)

                schedule.daily.write(config.daily_path('a'), schedule.daily.Daily(old_daily.date(), 'ok'))
                with contextlib.redirect_stderr(io.StringIO()):
                    seen = []

                    def alert(argv):
                        path = config.daily_path('a')
                        seen.append((argv[-1], json.loads(path.read_text()) if path.exists() else {}))
                        return 0

                    for _ in range(2):
                        schedule.run(config, now=observed, tenants=lambda: ['a'], invoke=invoke, alert=alert)
                self.assertEqual([(reason, record.get('missed_day')) for reason, record in seen],
                                 [(f'{schedule.REASON_DAILY_FAILED} ({closed} UTC)', closed)])
                self.assertEqual(uploaded, observed == DAILY_HOUR)

    def test_failed_missed_daily_alert_is_retried_alongside_a_new_gap(self):
        with tempfile.TemporaryDirectory() as work, contextlib.redirect_stderr(io.StringIO()):
            config = dataclasses.replace(CONFIG, work_root=Path(work))
            now = DAILY_HOUR
            latest = now - timedelta(days=2)
            taken, notices = [], []
            sent = False

            def invoke(argv):
                nonlocal latest
                if argv[0] == 'age':
                    return age_reply_for(now, daily_at=latest)
                if argv[0] == 'capture' and argv[argv.index('--kind') + 1] == 'daily':
                    latest = now - timedelta(minutes=2)
                    taken.append(now.date())
                return ok_reply(argv, now)

            def alert(argv):
                notices.append(argv[-1])
                return 0 if sent else 1

            schedule.run(config, now=now, tenants=lambda: ['a'], invoke=invoke, alert=alert)
            first_missed = (now - timedelta(days=1)).date()
            sent = True
            now += timedelta(days=2)
            next_missed = (now - timedelta(days=1)).date()
            schedule.run(config, now=now, tenants=lambda: ['a'], invoke=invoke, alert=alert)
            schedule.run(config, now=now, tenants=lambda: ['a'], invoke=invoke, alert=alert)
            self.assertEqual(notices, [f'{schedule.REASON_DAILY_FAILED} ({day} UTC)'
                                       for day in (first_missed, first_missed, next_missed)])
            self.assertEqual(taken, [DAILY_HOUR.date(), now.date()])

    def test_interruption_during_a_missed_daily_alert_leaves_a_readable_checkpoint(self):
        with tempfile.TemporaryDirectory() as work, contextlib.redirect_stderr(io.StringIO()):
            config = dataclasses.replace(CONFIG, work_root=Path(work))
            path = config.daily_path('a')
            old_daily = DAILY_HOUR - timedelta(days=2)
            missed = (DAILY_HOUR - timedelta(days=1)).date()
            schedule.daily.write(path, schedule.daily.Daily(old_daily.date(), 'ok'))
            recorder = Recorder({('age', 'a'): age_reply_for(DAILY_HOUR, daily_at=old_daily)})
            checkpoint = []

            def interrupt(argv):
                if missed.isoformat() in argv[-1]:
                    checkpoint.append(schedule.daily.read(path))
                    raise KeyboardInterrupt
                return 0

            with self.assertRaises(KeyboardInterrupt):
                schedule.run(config, now=DAILY_HOUR, tenants=lambda: ['a'], invoke=recorder, alert=interrupt)
            self.assertEqual(checkpoint, [schedule.daily.Daily(missed, 'failed', missed_day=missed, pending_missed_days=(missed,))])
            seen = []
            schedule.run(config, now=DAILY_HOUR, tenants=lambda: ['a'], invoke=recorder,
                         alert=lambda argv: seen.append(argv[-1]) or 0)
            self.assertEqual([reason for reason in seen if missed.isoformat() in reason],
                             [f'{schedule.REASON_DAILY_FAILED} ({missed.isoformat()} UTC)'])

    def test_a_daily_marker_with_a_missed_day_and_no_pending_notifications_is_refused(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / 'daily.json'
            path.write_text(json.dumps({'day': '2026-12-08', 'state': 'failed', 'attempts': 0, 'missed_day': '2026-12-07'}))
            with self.assertRaisesRegex(BackupError, 'invalid daily state'):
                schedule.daily.read(path)
            marker = schedule.daily.Daily(date(2026, 12, 8), 'failed', missed_day=date(2026, 12, 7),
                                          pending_missed_days=(date(2026, 12, 7),))
            schedule.daily.write(path, marker)
            self.assertEqual(json.loads(path.read_text())['pending_missed_days'], ['2026-12-07'])
            self.assertEqual(schedule.daily.read(path), marker)

    def test_prior_age_gap_does_not_include_the_already_counted_inventory_time(self):
        clock = Clock()
        invoke = TimedRecorder(clock, {'age': 30, 'capture': 15}, {('age', 'a'): age_reply(3580)})

        def read_after_upload(argv):
            if argv[0] == 'age' and clock.now:
                return age_reply(15)
            return invoke(argv)

        code, alerts = self.run_schedule(['a'], read_after_upload, clock=clock)
        self.assertEqual((code, alerts), (schedule.EXIT_OK, []))

    def test_daily_success_requires_the_expected_date_in_final_inventory(self):
        age = age_reply_for(DAILY_HOUR, daily_at=DAILY_HOUR - timedelta(days=1))
        recorder = Recorder({('age', 'a'): age})
        code, alerts = self.run_schedule(['a'], recorder, now=DAILY_HOUR)
        self.assertEqual(code, schedule.EXIT_FAILED)
        self.assertIn(['backup_failed', '--database', 'a', '--reason', schedule.REASON_DAILY_FAILED], alerts)

    def test_daily_capture_does_not_confirm_its_ledger_without_a_fresh_inventory(self):
        with tempfile.TemporaryDirectory() as work:
            config = dataclasses.replace(CONFIG, work_root=Path(work))
            ages = iter((age_reply(60), (cli.EXIT_REFUSED, '')))
            recorder = Recorder()

            def invoke(argv):
                return next(ages) if argv[0] == 'age' else recorder(argv)

            code, _alerts = self.run_schedule(['a'], invoke, now=DAILY_HOUR, config=config)
            self.assertEqual(code, schedule.EXIT_FAILED)
            self.assertEqual(schedule.daily.read(config.daily_path('a')).state, 'attempting')

    def test_capture_result_and_failed_list_produce_minimal_unknown_freshness_evidence(self):
        binding = {'database': 'schema2', 'filestore': 'schema2', 'retired': False}
        first_age = (cli.EXIT_OK, json.dumps({
            'source': 'a', 'newest_captured_at': '2026-12-08T01:14:00+00:00', 'newest_daily_captured_at': None,
            'measured_at': '2026-12-08T01:15:00+00:00', 'age_seconds': 60,
        }))
        ages = iter((first_age, (cli.EXIT_REFUSED, '')))
        recorder = Recorder()

        def invoke(argv):
            return next(ages) if argv[0] == 'age' else recorder(argv)

        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stderr(io.StringIO()):
            root = Path(tmp).resolve()
            config = dataclasses.replace(CONFIG, work_root=root / 'work', report_dir=root, store_root=root / 'backup')
            status = schedule.run(config, now=BEFORE_DAILY, tenants=lambda: ['a'], invoke=invoke, alert=lambda _a: 0,
                                  clock=Clock(), binding=lambda _a: binding)
            document = root / 'a.json'
            self.assertEqual(status, schedule.EXIT_FAILED)
            self.assertEqual(json.loads(document.read_text()), {
                'version': 1, 'source': 'a', 'reported_at': '2026-12-08T01:15:00Z', 'captured_at': None,
                'binding_sha256': hashlib.sha256(b'a\nschema2\nschema2').hexdigest(),
                'outcome': 'captured', 'daily': 'unknown', 'prune': 'ok', 'rpo_breached': None, 'storage': 'local',
            })
            self.assertEqual(document.stat().st_mode & 0o777, 0o644)
            self.assertEqual(list(root.glob('.*.tmp')), [])

    def test_control_daily_is_deferred_when_hourly_run_owns_the_scheduler_lock(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = dataclasses.replace(CONFIG, work_root=root / 'work', state_root=root / 'state',
                                         data_dir=None, control_db='liwan_control')
            calls = []

            def invoke(argv):
                self.assertIn('--control-plane', argv)
                self.assertNotIn('--tenant', argv)
                if argv[0] == 'age':
                    return age_reply(60)
                if argv[0] == 'capture':
                    calls.append(argv[argv.index('--kind') + 1])
                    self.assertEqual(argv[argv.index('--db-name') + 1], 'liwan_control')
                    if calls == ['hourly']:
                        reentrant = schedule.run(config, now=DAILY_HOUR, control_mode='daily',
                                                 invoke=lambda args: self.fail(f'overlapping unit invoked {args[0]}'))
                        self.assertEqual(reentrant, schedule.EXIT_OK)
                return ok_reply(argv)

            for mode in ('hourly', 'daily'):
                self.assertEqual(schedule.run(config, now=DAILY_HOUR, control_mode=mode, invoke=invoke), schedule.EXIT_OK)
            self.assertEqual(calls, ['hourly', 'daily'])

    def test_independent_control_check_needs_neither_database_config_nor_write_commands(self):
        environment = {'LIWAN_CONTROL_BACKUP_STORE_ROOT': '/local'}
        with mock.patch.object(schedule, 'invoke_cli', return_value=age_reply(7200)) as invoke, \
                mock.patch.object(schedule, 'send_alert', return_value=0) as alert, contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(schedule.main(environment, ['control', 'check']), schedule.EXIT_FAILED)
        invoke.assert_called_once_with(['age', '--control-plane', '--store-root', '/local'])
        alert.assert_called_once_with(['backup_stale', '--database', 'control-plane', '--age-seconds', '7200',
                                       '--rpo-seconds', '3600'])

    def test_a_drill_report_cannot_write_through_a_linked_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            destination = root / 'linked'
            destination.symlink_to(root, target_is_directory=True)
            with self.assertRaises(BackupError):
                reports.write_drill_report(destination, 'control-plane', binding_sha256=None, finished_at=NOON,
                                           captured_at=None, verified=False, elapsed_seconds=None)
            self.assertFalse((root / 'control-plane.drill.json').exists())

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
            blocked = Path(work) / 'daily'
            blocked.write_text('x', encoding='utf-8')  # state cannot be read or written; hourly remains independent
            config = dataclasses.replace(CONFIG, work_root=Path(work))
            code, alert_calls = self.run_schedule(['a'], invoke, now=DAILY_HOUR, config=config)
        self.assertEqual(code, schedule.EXIT_FAILED)
        self.assertEqual([call[-1] for call in alert_calls], [schedule.REASON_DAILY_MARKER])

    def test_a_daily_capture_a_release_held_is_taken_at_the_first_later_run_and_then_no_more(self):
        with tempfile.TemporaryDirectory() as work:
            config = schedule.ScheduleConfig(Path(work), Path('/data'), Path('/usr/bin/pg_dump'), pg_user='postgres')
            held = Recorder({('capture', 'a', 'daily'): (cli.EXIT_HELD, '')})
            code, alert_calls = self.run_schedule(['a'], held, now=DAILY_HOUR, config=config)
            self.assertEqual((code, alert_calls), (schedule.EXIT_OK, []))
            self.assertEqual(schedule.daily.read(config.daily_path('a')).state, 'owed')
            kinds = lambda recorder: [call[call.index('--kind') + 1] for call in recorder.calls if call[0] == 'capture']  # noqa: E731
            later = Recorder()
            self.run_schedule(['a'], later, now=NOON, config=config)  # still owed: the daily runs again with the hourly
            self.assertEqual(kinds(later), ['hourly', 'daily'])
            self.assertEqual(schedule.daily.read(config.daily_path('a')).state, 'ok')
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
            self.assertEqual(schedule.daily.read(config.daily_path('a')).state, 'owed')

    def test_a_busy_database_is_named_so_and_its_daily_stays_owed_without_an_alert(self):
        with tempfile.TemporaryDirectory() as work, contextlib.redirect_stderr(io.StringIO()) as stderr:
            config = schedule.ScheduleConfig(Path(work), Path('/data'), Path('/usr/bin/pg_dump'), pg_user='postgres')
            alert_calls: list[list[str]] = []
            code = schedule.run(config, now=DAILY_HOUR, tenants=lambda: ['a'], alert=lambda argv: alert_calls.append(argv) or 0,
                                invoke=Recorder({('capture', 'a', 'hourly'): BUSY, ('capture', 'a', 'daily'): BUSY}))
            self.assertEqual((code, alert_calls), (schedule.EXIT_OK, []))
            self.assertEqual(schedule.daily.read(config.daily_path('a')).state, 'owed')
            self.assertEqual(outcome_of(work, 'a'), 'held')
            self.assertIn('a: hourly busy: another backup of it is running\n', stderr.getvalue())
            self.assertNotIn('held by a release', stderr.getvalue())
            later = Recorder()
            self.run_schedule(['a'], later, now=NOON, config=config)
            self.assertEqual([call[call.index('--kind') + 1] for call in later.calls if call[0] == 'capture'], ['hourly', 'daily'])

    def test_a_daily_without_disk_room_alerts_and_stays_owed_while_another_refusal_ends_it(self):
        for word, state, later_kinds in (('storage_insufficient', 'owed', ['hourly', 'daily']), ('artifact_limit', 'failed', ['hourly'])):
            with self.subTest(word=word), tempfile.TemporaryDirectory() as work:
                config = dataclasses.replace(CONFIG, work_root=Path(work))
                refused = Recorder({('capture', 'a', 'daily'): (cli.EXIT_REFUSED, json.dumps({'status': 'refused', 'reason': word}))})
                code, alert_calls = self.run_schedule(['a'], refused, now=DAILY_HOUR, config=config)
                self.assertEqual(code, schedule.EXIT_FAILED)
                self.assertEqual(alert_calls, [['backup_failed', '--database', 'a', '--reason', f'daily capture failed: {word}']])
                self.assertEqual(schedule.daily.read(config.daily_path('a')).state, state)
                later = Recorder()
                self.run_schedule(['a'], later, now=NOON, config=config)
                self.assertEqual([call[call.index('--kind') + 1] for call in later.calls if call[0] == 'capture'], later_kinds)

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
            code = schedule.run(CONFIG, now=BEFORE_DAILY, tenants=broken, invoke=invoke,
                                alert=lambda argv: alert_calls.append(argv) or 0)
        self.assertEqual((code, invoke.calls), (schedule.EXIT_FAILED, []))
        self.assertEqual(alert_calls[0][:3], ['backup_failed', '--database', schedule.REGISTRY_TARGET])

    def test_a_host_with_no_tenant_succeeds_without_a_command(self):
        invoke = Recorder()
        self.assertEqual(self.run_schedule([], invoke), (schedule.EXIT_OK, []))
        self.assertEqual(invoke.calls, [])

    def test_a_filesystem_store_is_passed_to_every_command(self):
        invoke = Recorder()
        with tempfile.TemporaryDirectory() as work:
            self.run_schedule(['a'], invoke, config=dataclasses.replace(CONFIG, work_root=Path(work), store_root=Path('/store')))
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

    def test_the_timer_fires_every_thirty_minutes_and_starts_that_service(self):
        self.assertRegex(self.TIMER, r'OnCalendar=\*-\*-\* \*:15,45:00 UTC')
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
