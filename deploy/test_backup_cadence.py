"""The shipped tenant timer keeps the RPO: the rule of ``backup/cadence.py`` and what the unchanged alert does with it."""
from __future__ import annotations

import contextlib
import dataclasses
import io
import json
import re
import tempfile
import unittest
from pathlib import Path

from deploy.backup import cadence, cli, schedule
from deploy.test_backup_schedule import (
    BEFORE_DAILY,
    CONFIG,
    HERE,
    Clock,
    age_reply,
    ok_reply,
)


def shipped_calendars(timer):
    return re.findall(r'(?m)^OnCalendar=(.+)$', (HERE / timer).read_text(encoding='utf-8'))


INTERVAL = cadence.largest_interval(shipped_calendars('liwan-tenant-backup.timer'))
JITTER = 60  # the timer's AccuracySec


class Fleet:
    """Tenants whose previous copies are ``ages`` seconds old when the run starts; each capture takes ``capture_seconds``."""

    def __init__(self, ages, capture_seconds):
        self.clock, self.ages, self.capture_seconds, self.started = Clock(), ages, capture_seconds, {}

    def __call__(self, argv):
        if argv[0] not in ('age', 'capture'):
            return cli.EXIT_OK, '{}'
        source = argv[argv.index('--tenant') + 1]
        if argv[0] == 'age':
            started = self.started.get(source)
            return age_reply(self.ages[source] if started is None else self.clock.now - started)
        self.started[source] = self.clock.now
        self.clock.now += self.capture_seconds
        return ok_reply(argv)


class TestCadenceAlerts(unittest.TestCase):
    def run_fleet(self, ages, capture_seconds):
        fleet, alerts = Fleet(ages, capture_seconds), []
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stderr(io.StringIO()):
            root = Path(tmp).resolve()
            config = dataclasses.replace(CONFIG, work_root=root / 'work', report_dir=root, store_root=root / 'backup')
            code = schedule.run(config, now=BEFORE_DAILY, tenants=lambda: list(ages), invoke=fleet,
                                alert=lambda argv: alerts.append(argv) or 0, clock=fleet.clock,
                                binding=lambda name: {'database': name, 'filestore': name, 'retired': False})
            breached = [json.loads((root / f'{name}.json').read_text())['rpo_breached'] for name in ages]
        return code, [(alert[0], alert[2]) for alert in alerts], breached

    def assert_quiet(self, ages, capture_seconds):
        code, alerts, breached = self.run_fleet(ages, capture_seconds)
        self.assertEqual((code, alerts, breached), (schedule.EXIT_OK, [], [False] * len(ages)))

    def assert_all_stale(self, ages, capture_seconds):
        code, alerts, breached = self.run_fleet(ages, capture_seconds)
        self.assertEqual((code, alerts, breached),
                         (schedule.EXIT_FAILED, [('backup_stale', name) for name in ages], [True] * len(ages)))

    def test_a_run_on_the_shipped_schedule_raises_no_alert(self):
        self.assert_quiet({'a': INTERVAL + JITTER}, 120)

    def test_one_missed_run_is_reported_stale(self):
        self.assert_all_stale({'a': 2 * INTERVAL}, 120)

    def test_a_capture_longer_than_the_interval_allows_is_reported_stale(self):
        self.assert_all_stale({'a': INTERVAL}, schedule.RPO_SECONDS - INTERVAL + 1)

    def test_a_capture_just_inside_the_budget_is_quiet(self):
        self.assert_quiet({'a': INTERVAL}, schedule.RPO_SECONDS - INTERVAL)

    def test_many_tenants_in_sequence_stay_quiet_on_schedule(self):
        # In the previous run tenant ``place`` started after ``place`` captures; this run starts one interval later.
        capture = 300
        self.assert_quiet({f't{place}': INTERVAL - place * capture for place in range(5)}, capture)

    def test_a_queue_longer_than_the_interval_reports_the_tenants_it_delays(self):
        # Five captures outlast the interval, so the tick at one interval is lost and the next run starts at two.
        capture = INTERVAL // 4
        self.assert_all_stale({f't{place}': 2 * INTERVAL - place * capture for place in range(5)}, capture)


class TestCadenceRule(unittest.TestCase):
    def test_the_shipped_tenant_timer_passes_the_rule(self):
        self.assertEqual(cadence.cadence_problem(shipped_calendars('liwan-tenant-backup.timer')), '')

    def test_the_hourly_cadence_fails_the_rule(self):
        self.assertIn('3600 s pass between two starts', cadence.cadence_problem(['*-*-* *:15:00 UTC']))

    def test_the_documented_forms_are_read(self):
        for calendars, interval in ((['*-*-* *:15,45:00 UTC'], 1800), (['*-*-* *:00,30:00'], 1800),
                                    (['*-*-* *:15:00 UTC', '*-*-* *:45:00 UTC'], 1800), (['*-*-* *:15:00 UTC'], 3600),
                                    (['*-*-* *:00,10,50:00'], 2400)):
            with self.subTest(calendars=calendars):
                self.assertEqual(cadence.largest_interval(calendars), interval)

    def test_an_unknown_calendar_form_is_unreadable(self):
        for calendar in ('hourly', '*:0/30', '*-*-* *:00/30:00', '*-*-* 02:15:00 UTC', '*-*-* *:15:30 UTC',
                         '*-*-* *:60:00', '*-*-* *:15,45:00 Asia/Riyadh', ''):
            with self.subTest(calendar=calendar):
                self.assertIsNone(cadence.largest_interval(['*-*-* *:15,45:00 UTC', calendar]))
                self.assertIn('cannot read the calendar', cadence.cadence_problem([calendar]))

    def test_zoned_and_unzoned_entries_together_are_refused(self):
        problem = cadence.cadence_problem(['*-*-* *:15:00 UTC', '*-*-* *:45:00'])
        self.assertIn('some name UTC and some no zone', problem)
        for calendar in ('*-*-* *:15,45:00 UTC', '*-*-* *:00,30:00'):
            self.assertEqual(cadence.cadence_problem([calendar]), '', calendar)

    def test_a_timer_without_a_calendar_is_a_problem(self):
        self.assertIn('no OnCalendar= entry', cadence.cadence_problem([]))


if __name__ == '__main__':
    unittest.main()
