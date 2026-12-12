# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Offline tests of deploy/odoo/canary_probe.py with a fake ORM, serializer and cron worker."""
import runpy
import sys
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

SCRIPT = Path(__file__).resolve().parent / 'odoo/canary_probe.py'
STARTED = datetime(2026, 12, 12, 10, 0, 0, 123456)
REFUSAL_DETAIL = 'fixture error text must not be printed'


class FakeEnv:
    """The three things the probe asks of the shell's environment: a model, a record by external id and the cursor."""

    def __init__(self, users, cron):
        self.users, self.cron, self.cr, self.acted_as = users, cron, Mock(), []

    def __getitem__(self, model):
        assert model == 'res.users'
        return self.users

    def __call__(self, *, user):
        self.acted_as.append(user)
        return self

    def ref(self, xmlid, raise_if_not_found):
        assert (xmlid, raise_if_not_found) == ('liwan_core.ir_cron_liwan_login_code_purge', False)
        return self.cron


class Clock:
    """A clock only the probe's own pauses advance, and the pauses it asked for."""

    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


class TestCanaryProbe(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.users = Mock()
        self.users.search.return_value = SimpleNamespace(id=7)
        self.answer = {'id': 7, 'login': 'owner'}
        self.dump_me = Mock(side_effect=lambda user: self.answer)
        self.cron = SimpleNamespace(id=42, active=True, _trigger=Mock())
        self.worker_runs_after = 2  # the cron worker finishes the job after this many pauses; None: it never does
        self.env = FakeEnv(self.users, self.cron)
        self.env.cr.fetchone.side_effect = lambda: (self.last_call(),)
        self.modules = {
            'odoo': SimpleNamespace(fields=SimpleNamespace(Datetime=SimpleNamespace(now=lambda: STARTED))),
            'odoo.addons': SimpleNamespace(),
            'odoo.addons.liwan_api': SimpleNamespace(),
            'odoo.addons.liwan_api.serializers': SimpleNamespace(),
            'odoo.addons.liwan_api.serializers.user': SimpleNamespace(dump_me=self.dump_me),
        }

    def last_call(self):
        """What ``ir_cron.lastcall`` holds now: the run before the probe until the worker has finished the job."""
        done = self.worker_runs_after is not None and len(self.clock.sleeps) >= self.worker_runs_after
        return STARTED.replace(microsecond=0) + timedelta(seconds=1) if done else STARTED - timedelta(days=1)

    def run_probe(self):
        stdout = StringIO()
        with patch.dict(sys.modules, self.modules), redirect_stdout(stdout):
            probe = runpy.run_path(str(SCRIPT), run_name='canary_probe')
            code = probe['main'](self.env, self.clock, self.clock.sleep)
        return code, stdout.getvalue()

    def test_a_tenant_that_answers_and_runs_its_cron_passes(self):
        code, output = self.run_probe()
        self.assertEqual((code, output), (0, 'CANARY_PROBE_API ok\nCANARY_PROBE_CRON ok\nCANARY_PROBE_OK\n'))
        self.cron._trigger.assert_called_once_with()
        self.env.cr.commit.assert_called_once_with()  # the trigger is committed so the worker can see it
        self.assertEqual(self.clock.sleeps, [2, 2])

    def test_a_cron_job_that_never_runs_fails_at_the_deadline_and_never_waits_longer(self):
        self.worker_runs_after = None  # lastcall stays at the run before the probe
        code, output = self.run_probe()
        self.assertEqual(code, 1)
        self.assertEqual(output, 'CANARY_PROBE_API ok\nCANARY_PROBE_FAIL CRON no cron run within 90 seconds\n')
        self.assertEqual(sum(self.clock.sleeps), 90)

    def test_each_read_of_the_cron_row_ends_its_snapshot(self):
        self.worker_runs_after = 3
        self.run_probe()
        self.assertEqual(self.env.cr.rollback.call_count, 4)  # one per read, so a later read sees the worker's commit

    def test_a_missing_or_inactive_cron_job_fails_without_queueing_anything(self):
        for cron in (None, SimpleNamespace(id=42, active=False, _trigger=Mock())):
            with self.subTest(cron=cron):
                self.env.cron = cron
                code, output = self.run_probe()
                self.assertEqual(code, 1)
                self.assertIn('CANARY_PROBE_FAIL CRON the cron job is missing or inactive', output)
        self.env.cr.commit.assert_not_called()

    def test_a_tenant_without_an_internal_user_fails_before_the_cron_is_queued(self):
        self.users.search.return_value = []
        code, output = self.run_probe()
        self.assertEqual((code, output), (1, 'CANARY_PROBE_FAIL API no active internal user\n'))
        self.cron._trigger.assert_not_called()

    def test_an_answer_that_is_not_the_signed_in_user_fails(self):
        for answer in ({'id': 8, 'login': 'owner'}, {'id': 7, 'login': ''}, {'id': 7}, ['id'], None):
            with self.subTest(answer=answer):
                self.answer = answer
                code, output = self.run_probe()
                self.assertEqual((code, output), (1, 'CANARY_PROBE_FAIL API the answer is not the signed-in user\n'))
        self.cron._trigger.assert_not_called()

    def test_the_answer_is_read_as_the_internal_user_the_search_found(self):
        self.run_probe()
        self.users.search.assert_called_once_with([('share', '=', False), ('active', '=', True)], order='id', limit=1)
        self.assertEqual(self.env.acted_as, [7])
        self.users.browse.assert_called_once_with(7)

    def test_any_exception_fails_closed_and_prints_only_its_class(self):
        boom = RuntimeError(REFUSAL_DETAIL)
        failures = (lambda: setattr(self.dump_me, 'side_effect', boom),
                    lambda: setattr(self.cron, '_trigger', Mock(side_effect=boom)),
                    lambda: setattr(self.env.cr.commit, 'side_effect', boom),
                    lambda: setattr(self.env.cr.execute, 'side_effect', boom))
        for arm in failures:
            with self.subTest(failure=arm):
                self.setUp()
                arm()
                code, output = self.run_probe()
                self.assertEqual(code, 1)
                self.assertIn('raised RuntimeError', output)
                self.assertNotIn(REFUSAL_DETAIL, output)
                self.assertNotIn('CANARY_PROBE_OK\n', output)

    def test_the_script_run_by_the_shell_exits_with_the_probe_status(self):
        self.worker_runs_after = None
        stdout = StringIO()
        with (patch.dict(sys.modules, self.modules), patch('time.sleep', self.clock.sleep),
              patch('time.monotonic', self.clock), redirect_stdout(stdout), self.assertRaises(SystemExit) as exit_info):
            exec(compile(SCRIPT.read_text(encoding='utf-8'), str(SCRIPT), 'exec'), {'__name__': '__main__', 'env': self.env})
        self.assertEqual(exit_info.exception.code, 1)
        self.assertIn('CANARY_PROBE_FAIL CRON', stdout.getvalue())


if __name__ == '__main__':
    unittest.main()
