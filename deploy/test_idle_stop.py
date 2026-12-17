# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The idle watcher: configuration, the instance guard, each kind of activity, the clock, the busy postponement and the stop.

Nothing here reads the host or calls OCI: every probe is injected and the stop is a recorder.
"""
from __future__ import annotations

import contextlib
import io
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from deploy import idle_stop
from deploy.idle_stop import ProbeError, StopError

INSTANCE = 'ocid1.instance.oc1.me-jeddah-1.staging'
NOW = 1_000_000.0
BOOT = NOW - 40_000
ESTABLISHED = 432000
AFTER = 10800
ENV = {'LIWAN_IDLE_STOP_INSTANCE_ID': INSTANCE}


def flow(source='93.184.216.34', dport=443, remaining=ESTABLISHED - 5, state='ESTABLISHED', protocol='tcp'):
    return ('%s      6 %d %s src=%s dst=10.0.0.5 sport=51234 dport=%d src=172.17.0.2 dst=%s sport=%d dport=51234 '
            '[ASSURED] mark=0 zone=0 use=2' % (protocol, remaining, state, source, dport, source, dport))


def quiet_probes(**overrides):
    probes = idle_stop.Probes(
        clock=lambda: NOW, boot_time=lambda: BOOT, instance_id=lambda: INSTANCE, conntrack_lines=lambda: [],
        established_timeout=lambda: ESTABLISHED, own_addresses=lambda: {'10.0.0.5'}, ssh_sessions=lambda: 0,
        effect_units=lambda: [], processes=lambda: [['/usr/sbin/sshd', '-D']], busy_units=lambda: [])
    return replace(probes, **overrides)


def saved_last_activity(run):
    state = idle_stop.read_state(run.state)
    assert state is not None, 'no usable state was saved'
    return state['last_activity']


class Run:
    """One run of main() against a temporary state directory."""

    def __init__(self, test, probes, env=None, argv=(), stop_error=None):
        self.stopped = []
        self.dir = tempfile.TemporaryDirectory()
        test.addCleanup(self.dir.cleanup)
        self.state = Path(self.dir.name) / idle_stop.STATE_FILE
        self.probes, self.argv, self.stop_error = probes, list(argv), stop_error
        self.env = dict(ENV if env is None else env, STATE_DIRECTORY=self.dir.name)

    def stop(self, instance_id):
        self.stopped.append(instance_id)
        if self.stop_error:
            raise self.stop_error

    def go(self, probes=None):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = idle_stop.main(self.argv, self.env, probes or self.probes, self.stop)
        self.out, self.err = out.getvalue(), err.getvalue()
        return code

    def save(self, last_activity, last_run):
        idle_stop.write_state(self.state, last_activity, last_run)


class Config(unittest.TestCase):
    def test_defaults_and_values(self):
        self.assertEqual(idle_stop.load_config(ENV), idle_stop.Config(INSTANCE, 10800))
        self.assertEqual(idle_stop.load_config(dict(ENV, LIWAN_IDLE_STOP_AFTER_SECONDS='600')).after_seconds, 600)

    def test_invalid_values_exit_two(self):
        for env in ({}, {'LIWAN_IDLE_STOP_INSTANCE_ID': ' '}, dict(ENV, LIWAN_IDLE_STOP_AFTER_SECONDS='soon'),
                    dict(ENV, LIWAN_IDLE_STOP_AFTER_SECONDS='0'), dict(ENV, LIWAN_IDLE_STOP_AFTER_SECONDS='-5')):
            run = Run(self, quiet_probes(), env=env)
            run.env = dict(env, STATE_DIRECTORY=run.dir.name)
            self.assertEqual(run.go(), 2, env)
            self.assertIn('refused', run.err)
            self.assertEqual(run.stopped, [])

    def test_wrong_instance_exits_two_and_stops_nothing(self):
        run = Run(self, quiet_probes(instance_id=lambda: 'ocid1.instance.production'))
        run.save(NOW - AFTER - 1, NOW - 600)
        self.assertEqual(run.go(), 2)
        self.assertEqual(run.stopped, [])
        self.assertIn('not the configured instance', run.err)

    def test_unreadable_metadata_fails_closed(self):
        def broken():
            raise ProbeError('instance metadata unreadable')
        run = Run(self, quiet_probes(instance_id=broken))
        run.save(NOW - AFTER - 1, NOW - 600)
        self.assertEqual(run.go(), 1)
        self.assertEqual(run.stopped, [])


class Activity(unittest.TestCase):
    def active(self, probes):
        run = Run(self, probes)
        run.save(NOW - AFTER - 100, NOW - 600)
        self.assertEqual(run.go(), 0)
        return run

    def test_fresh_outside_visit_resets_the_clock(self):
        run = self.active(quiet_probes(conntrack_lines=lambda: [flow()]))
        self.assertEqual(run.stopped, [])
        self.assertIn('site visits: 1', run.out)
        self.assertEqual(saved_last_activity(run), NOW)

    def test_port_80_counts(self):
        self.assertIn('site visits: 1', self.active(quiet_probes(conntrack_lines=lambda: [flow(dport=80)])).out)

    def test_stale_conntrack_entry_does_not_count(self):
        stale = flow(remaining=ESTABLISHED - 5 * 3600)
        run = self.active(quiet_probes(conntrack_lines=lambda: [stale]))
        self.assertEqual(run.stopped, [INSTANCE])

    def test_entry_just_inside_the_window_counts(self):
        # last run 600 s ago, plus the slack: an entry 650 s old is a visit since then
        self.assertIn('site visits', self.active(quiet_probes(conntrack_lines=lambda: [flow(remaining=ESTABLISHED - 650)])).out)

    def test_entries_that_are_not_visits(self):
        lines = [flow(source='127.0.0.1'), flow(source='169.254.169.254', dport=80), flow(source='192.168.1.4'), flow(source='172.18.0.3'), flow(source='10.0.0.5'),
                 flow(dport=22), flow(dport=8080), flow(state='TIME_WAIT'), flow(protocol='udp'),
                 flow(source='93.184.216.34', dport=443, state='SYN_SENT')]
        run = self.active(quiet_probes(conntrack_lines=lambda: lines))
        self.assertEqual(run.stopped, [INSTANCE])

    def test_own_public_address_is_not_a_visit(self):
        probes = quiet_probes(conntrack_lines=lambda: [flow(source='93.184.216.34')], own_addresses=lambda: {'93.184.216.34'})
        self.assertEqual(self.active(probes).stopped, [INSTANCE])

    def test_unreadable_conntrack_fails_closed(self):
        def unreadable():
            raise ProbeError('conntrack exited 1')
        run = Run(self, quiet_probes(conntrack_lines=unreadable))
        run.save(NOW - AFTER - 100, NOW - 600)
        self.assertEqual(run.go(), 1)
        self.assertEqual(run.stopped, [])
        self.assertIn('nothing stopped', run.err)

    def test_malformed_conntrack_line_fails_closed(self):
        run = Run(self, quiet_probes(conntrack_lines=lambda: ['tcp 6 abc ESTABLISHED src=1.2.3.4 dport=443']))
        run.save(NOW - AFTER - 100, NOW - 600)
        self.assertEqual(run.go(), 1)
        self.assertEqual(run.stopped, [])

    def test_ssh_session_counts(self):
        run = self.active(quiet_probes(ssh_sessions=lambda: 1))
        self.assertEqual(run.stopped, [])
        self.assertIn('ssh sessions: 1', run.out)

    def test_ssh_probe_failure_fails_closed(self):
        def broken():
            raise ProbeError('ss exited 1')
        run = Run(self, quiet_probes(ssh_sessions=broken))
        run.save(NOW - AFTER - 100, NOW - 600)
        self.assertEqual(run.go(), 1)
        self.assertEqual(run.stopped, [])

    def test_effect_unit_counts(self):
        run = self.active(quiet_probes(effect_units=lambda: ['liwan-effect@7.service']))
        self.assertEqual(run.stopped, [])
        self.assertIn('liwan-effect@7.service', run.out)

    def test_release_process_counts_but_status_does_not(self):
        release = ['python3', '-B', '/opt/liwan/current/deploy/release/release.py', 'run', '--environment', 'staging']
        self.assertEqual(self.active(quiet_probes(processes=lambda: [release])).stopped, [])
        status = ['python3', '-B', '/opt/liwan/current/deploy/release/release.py', 'status', '--environment', 'staging']
        self.assertEqual(self.active(quiet_probes(processes=lambda: [status])).stopped, [INSTANCE])


class Clock(unittest.TestCase):
    def test_missing_state_is_activity_now(self):
        run = Run(self, quiet_probes())
        self.assertEqual(run.go(), 0)
        self.assertEqual(run.stopped, [])
        self.assertIn('state missing', run.out)
        self.assertEqual(saved_last_activity(run), NOW)

    def test_corrupt_state_is_activity_now(self):
        for content in ('not json', '{}', '{"last_activity": "x", "last_run": 1}', '{"last_activity": -1, "last_run": 1}',
                        '{"last_activity": NaN, "last_run": 1}', '[]'):
            run = Run(self, quiet_probes())
            run.state.write_text(content)
            self.assertEqual(run.go(), 0, content)
            self.assertEqual(run.stopped, [], content)
            self.assertEqual(saved_last_activity(run), NOW)

    def test_state_from_the_future_is_activity_now(self):
        run = Run(self, quiet_probes())
        run.save(NOW + 5000, NOW + 5000)
        self.assertEqual(run.go(), 0)
        self.assertEqual(run.stopped, [])
        self.assertIn('clock moved back', run.out)

    def test_boot_newer_than_state_restarts_the_period(self):
        booted = NOW - 600
        run = Run(self, quiet_probes(boot_time=lambda: booted))
        run.save(NOW - 3 * AFTER, NOW - 3 * AFTER)  # state from before the last stop
        self.assertEqual(run.go(), 0)
        self.assertEqual(run.stopped, [])
        self.assertIn('idle=600s', run.out)

    def test_idle_long_enough_stops(self):
        run = Run(self, quiet_probes())
        run.save(NOW - AFTER, NOW - 600)
        self.assertEqual(run.go(), 0)
        self.assertEqual(run.stopped, [INSTANCE])
        self.assertIn('decision=stop', run.out)

    def test_idle_short_of_the_period_waits_and_keeps_the_clock(self):
        run = Run(self, quiet_probes())
        run.save(NOW - AFTER + 1, NOW - 600)
        self.assertEqual(run.go(), 0)
        self.assertEqual(run.stopped, [])
        self.assertEqual(idle_stop.read_state(run.state), {'last_activity': NOW - AFTER + 1, 'last_run': NOW})

    def test_custom_period(self):
        run = Run(self, quiet_probes(), env=dict(ENV, LIWAN_IDLE_STOP_AFTER_SECONDS='900'))
        run.env['STATE_DIRECTORY'] = run.dir.name
        run.save(NOW - 900, NOW - 600)
        run.go()
        self.assertEqual(run.stopped, [INSTANCE])

    def test_state_write_is_atomic_and_leaves_no_temporary_file(self):
        run = Run(self, quiet_probes())
        run.save(1.0, 2.0)
        run.save(3.0, 4.0)
        self.assertEqual(idle_stop.read_state(run.state), {'last_activity': 3.0, 'last_run': 4.0})
        self.assertEqual([path.name for path in run.state.parent.iterdir()], [idle_stop.STATE_FILE])


class Busy(unittest.TestCase):
    def postponed(self, **probes):
        run = Run(self, quiet_probes(**probes))
        run.save(NOW - AFTER - 100, NOW - 600)
        self.assertEqual(run.go(), 0)
        self.assertEqual(run.stopped, [])
        self.assertIn('decision=postpone', run.out)
        return run

    def test_running_job_postpones_without_resetting_the_clock(self):
        run = self.postponed(busy_units=lambda: ['liwan-tenant-backup.service'])
        self.assertIn('liwan-tenant-backup.service', run.out)
        self.assertEqual(saved_last_activity(run), NOW - AFTER - 100)

    def test_package_manager_postpones(self):
        self.postponed(processes=lambda: [['/usr/bin/dpkg', '--configure', '-a']])
        self.postponed(processes=lambda: [['/usr/bin/python3', '/usr/bin/unattended-upgrade']])

    def test_stop_follows_once_the_job_ends(self):
        run = Run(self, quiet_probes(busy_units=lambda: ['liwan-tenant-backup.service']))
        run.save(NOW - AFTER - 100, NOW - 600)
        run.go()
        self.assertEqual(run.go(probes=quiet_probes()), 0)
        self.assertEqual(run.stopped, [INSTANCE])

    def test_watcher_and_worker_units_do_not_postpone(self):
        # read_busy_units filters them; check the filter through the constant it uses
        self.assertEqual(set(idle_stop.NOT_BUSY_UNITS), {'liwan-idle-stop.service', 'liwan-shared-worker.service'})


class Stop(unittest.TestCase):
    def test_api_failure_exits_one_and_the_next_run_tries_again(self):
        run = Run(self, quiet_probes(), stop_error=StopError('ServiceError status=500 code=InternalError: boom'))
        run.save(NOW - AFTER - 100, NOW - 600)
        self.assertEqual(run.go(), 1)
        self.assertIn('status=500', run.err)
        self.assertEqual(run.go(), 1)
        self.assertEqual(run.stopped, [INSTANCE, INSTANCE])

    def test_dry_run_prints_the_decision_and_changes_nothing(self):
        run = Run(self, quiet_probes(), argv=['--dry-run'])
        run.save(NOW - AFTER - 100, NOW - 600)
        before = run.state.read_text()
        self.assertEqual(run.go(), 0)
        self.assertEqual(run.stopped, [])
        self.assertIn('decision=stop (dry run)', run.out)
        self.assertEqual(run.state.read_text(), before)

    def test_stop_instance_wraps_sdk_failures(self):
        with self.assertRaises(StopError):
            idle_stop.stop_instance('ocid1.instance.x')  # no oci package or no instance principal here


class ConntrackParsing(unittest.TestCase):
    def test_original_direction_is_the_first_src_and_dport(self):
        parsed = idle_stop.parse_established_flows([flow(source='198.51.100.7', dport=443, remaining=100)])
        self.assertEqual(parsed, [idle_stop.Flow('198.51.100.7', '443', 100)])

    def test_ipv6_visitor(self):
        line = flow(source='2606:4700::1')
        self.assertTrue(idle_stop.is_outside_visitor(idle_stop.parse_established_flows([line])[0].source, set()))
        self.assertFalse(idle_stop.is_outside_visitor('::1', set()))
        self.assertFalse(idle_stop.is_outside_visitor('fe80::1', set()))


if __name__ == '__main__':
    unittest.main()
