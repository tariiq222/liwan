# Part of Odoo. See LICENSE file for copyright and licensing details.
"""The daily retention run (design 4.4): which recordings the agent is asked to delete, what the answer expires, and
what stays available for the next run."""
import itertools
import json
import urllib.error
from datetime import timedelta, timezone

from odoo import fields
from odoo.tests import tagged

from .common import AGENT_KEY, AGENT_URL, LiwanTelephonyCase, set_feature
from odoo.addons.liwan_telephony.models.feature_registry import EVENTS_FEATURE
from odoo.addons.liwan_telephony.models.telephony_call import RETENTION_CRON
from odoo.addons.liwan_telephony.models.telephony_cron import (
    DELETE_RECORDINGS_PATH,
    FAILED_REQUESTS_LIMIT,
    HELD_DELAY,
    LOST_END_GRACE,
    RETENTION_BATCH,
    RETRY_DELAY,
    SWEEP_RECORDINGS_PATH,
)

RETENTION_DAYS = 30
CRON_LOGGER = 'odoo.addons.liwan_telephony.models.telephony_cron'
AGENT_LOGGER = 'odoo.addons.liwan_telephony.models.agent_client'


@tagged('post_install', '-at_install', 'liwan')
class TestRecordingRetention(LiwanTelephonyCase):

    def setUp(self):
        super().setUp()
        set_feature(self, EVENTS_FEATURE)
        self.env['liwan.telephony.settings']._liwan_current().write({
            'recording_policy': 'always',
            'recording_retention_days': RETENTION_DAYS,
        })
        self.set_agent(AGENT_URL, AGENT_KEY)
        self.sent = []
        self.sweeps = []
        self.orphans = []
        self.patch_batch(self.answer_deleted)

    def patch_batch(self, handler):
        """``handler`` answers the batched deletion; the sweep answers ``self.orphans``."""
        def answer(method, url, payload, headers):
            if url.endswith(SWEEP_RECORDINGS_PATH):
                self.sweeps.append(json.loads(payload))
                return {'deleted': self.orphans}
            return handler(method, url, payload, headers)

        self.patch_agent(answer)

    def answer_deleted(self, method, url, payload, headers):
        """The agent deletes every recording the run asks about."""
        asked = json.loads(payload)['linkedids']
        self.sent.append((method, url, asked))
        return {'deleted': asked, 'missing': []}

    def recorded_call(self, linkedid, *, state='ended', days_ago=RETENTION_DAYS + 1, ended=True, **values):
        stamp = fields.Datetime.now() - timedelta(days=days_ago)
        return self.env['liwan.telephony.call'].create({
            'linkedid': linkedid,
            'direction': 'out',
            'state': state,
            'recording_state': 'available',
            'started_at': stamp,
            'ended_at': stamp if ended else False,
            **values,
        })

    def expire(self):
        return self.env['liwan.telephony.cron']._liwan_expire_recordings()

    def test_a_recording_past_retention_is_expired_after_one_batched_request(self):
        old = self.recorded_call('1764200000.1')
        older = self.recorded_call('1764200000.2', days_ago=RETENTION_DAYS + 40)
        self.assertEqual(self.expire(), 2)
        self.assertEqual((old.recording_state, older.recording_state), ('expired', 'expired'))
        self.assertEqual(len(self.sent), 1)
        method, url, asked = self.sent[0]
        self.assertEqual((method, url), ('POST', f'{AGENT_URL}{DELETE_RECORDINGS_PATH}'))
        self.assertEqual(sorted(asked), ['1764200000.1', '1764200000.2'])
        # A second run asks nothing: nothing is available any more, so the run is idempotent.
        self.assertEqual(self.expire(), 0)
        self.assertEqual(len(self.sent), 1)

    def test_a_run_asks_in_bounded_batches_until_nothing_is_due(self):
        """A database with more expired recordings than one batch keeps each request small and still catches up."""
        linkedids = [f'1764200100.{index}' for index in range(1, 2 * RETENTION_BATCH + 6)]
        for linkedid in linkedids:
            self.recorded_call(linkedid)
        self.assertEqual(self.expire(), len(linkedids))
        self.assertEqual([len(asked) for _method, _url, asked in self.sent], [RETENTION_BATCH, RETENTION_BATCH, 5])
        self.assertEqual([linkedid for _method, _url, asked in self.sent for linkedid in asked], linkedids)
        self.assertEqual(len(self.sweeps), 1)

    def test_every_company_expires_on_the_database_retention_window(self):
        """The one policy binds the database: the branch's call expires in the same batch as the root company's."""
        branch = self.env['res.company'].create({'name': 'Telephony retention branch'})
        mine = self.recorded_call('1764200007.1')
        theirs = self.env['liwan.telephony.call'].with_company(branch).create({
            'linkedid': '1764200007.2',
            'direction': 'out',
            'state': 'ended',
            'recording_state': 'available',
            'started_at': fields.Datetime.now() - timedelta(days=RETENTION_DAYS + 1),
            'ended_at': fields.Datetime.now() - timedelta(days=RETENTION_DAYS + 1),
        })
        self.assertEqual(self.expire(), 2)
        self.assertEqual((mine.recording_state, theirs.recording_state), ('expired', 'expired'))
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(sorted(self.sent[0][2]), ['1764200007.1', '1764200007.2'])

    def test_a_recording_inside_retention_is_left_available_and_never_asked_about(self):
        recent = self.recorded_call('1764200001.1', days_ago=RETENTION_DAYS - 1)
        self.assertEqual(self.expire(), 0)
        self.assertEqual(recent.recording_state, 'available')
        self.assertEqual(self.sent, [])

    def test_an_in_progress_call_is_never_asked_about(self):
        # Inside retention (30d): never asked about.
        answered = self.recorded_call('1764200002.1', state='answered', days_ago=10, ended=False)
        self.assertEqual(self.expire(), 0)
        self.assertEqual((answered.state, answered.recording_state), ('answered', 'available'))
        self.assertEqual(self.sent, [])
        # Even with 1-day retention, a call still within LOST_END_GRACE (24h) is never asked about.
        self.env['liwan.telephony.settings']._liwan_current().write({'recording_retention_days': 1})
        recent_live = self.recorded_call(
            '1764200002.2',
            state='answered',
            ended=False,
            started_at=fields.Datetime.now() - LOST_END_GRACE + timedelta(hours=2),
        )
        self.assertEqual(self.expire(), 1)
        self.assertEqual(answered.recording_state, 'expired')
        self.assertEqual((recent_live.state, recent_live.recording_state), ('answered', 'available'))
        self.assertEqual(self.sent, [('POST', f'{AGENT_URL}{DELETE_RECORDINGS_PATH}', ['1764200002.1'])])

    def test_a_stuck_non_terminal_call_past_retention_and_grace_is_expired_via_delete(self):
        """A non-anonymised recorded call whose hang-up was lost still expires via /recordings/delete once past both
        retention and LOST_END_GRACE, so OCI-stored recordings never leak after their local staging file is unlinked."""
        stuck = self.recorded_call('1764200002.9', state='answered', days_ago=RETENTION_DAYS + 10, ended=False)
        self.assertEqual(self.expire(), 1)
        self.assertEqual(stuck.recording_state, 'expired')
        self.assertEqual(self.sent, [('POST', f'{AGENT_URL}{DELETE_RECORDINGS_PATH}', ['1764200002.9'])])

    def test_a_recording_the_agent_reports_missing_is_expired(self):
        call = self.recorded_call('1764200003.1')

        def answer_missing(method, url, payload, headers):
            asked = json.loads(payload)['linkedids']
            self.sent.append((method, url, asked))
            return {'deleted': [], 'missing': asked}

        self.patch_batch(answer_missing)
        self.assertEqual(self.expire(), 1)
        self.assertEqual(call.recording_state, 'expired')

    def test_a_recording_the_agent_still_holds_stays_available(self):
        call = self.recorded_call('1764200004.1')
        self.patch_batch(lambda method, url, payload, headers: {'deleted': [], 'missing': []})
        with self.assertLogs(CRON_LOGGER, level='WARNING'):
            self.assertEqual(self.expire(), 0)
        self.assertEqual(call.recording_state, 'available')

    def test_a_finished_call_without_an_end_time_falls_back_to_its_creation(self):
        missed = self.recorded_call('1764200005.1', state='missed', ended=False)
        # Odoo strips the log-access columns from create and write vals, so the row is aged the way the other tests
        # of this repository age a record: one SQL update, then a fresh read.
        self.env.cr.execute(
            'UPDATE liwan_telephony_call SET create_date = %s WHERE id = %s',
            (fields.Datetime.now() - timedelta(days=RETENTION_DAYS + 5), missed.id),
        )
        missed.invalidate_recordset()
        self.assertEqual(self.expire(), 1)
        self.assertEqual(missed.recording_state, 'expired')

    def test_one_refused_call_id_does_not_stop_the_batch(self):
        """The agent refuses a whole delete request for one id outside its call-id rule: that row is reported and
        skipped, and every other recording past retention still expires."""
        refused = self.recorded_call('1764 000/1', days_ago=RETENTION_DAYS + 90)
        expired = self.recorded_call('1764200008.1')
        with self.assertLogs(CRON_LOGGER, level='WARNING') as logs:
            self.assertEqual(self.expire(), 1)
        self.assertEqual((refused.recording_state, expired.recording_state), ('available', 'expired'))
        self.assertEqual(self.sent, [('POST', f'{AGENT_URL}{DELETE_RECORDINGS_PATH}', ['1764200008.1'])])
        self.assertIn('1764 000/1', logs.output[0])

    def test_a_missing_settings_record_skips_the_run_with_one_warning(self):
        """A database whose installed settings record is gone answers no traceback every night: one warning, no run."""
        self.patch(
            type(self.env['liwan.telephony.settings']), '_liwan_current', lambda model: model.browse(),
        )
        call = self.recorded_call('1764200009.1')
        with self.assertLogs(CRON_LOGGER, level='WARNING') as logs:
            self.assertEqual(self.expire(), 0)
        self.assertEqual(len(logs.output), 1, logs.output)
        self.assertEqual(call.recording_state, 'available')
        self.assertEqual(self.sent, [])

    def test_every_run_sweeps_the_files_older_than_the_retention_window(self):
        """A file no due row names is still deleted, and a row that did name a swept file is expired with it."""
        stuck = self.recorded_call('1764200010.1', state='answered', days_ago=0, ended=False)
        self.orphans = ['1764200010.1', '1764200010.9']
        before = fields.Datetime.now() - timedelta(days=RETENTION_DAYS)
        self.assertEqual(self.expire(), 1)
        self.assertEqual(stuck.recording_state, 'expired')
        self.assertEqual(self.sent, [])
        self.assertEqual(len(self.sweeps), 1)
        self.assertEqual(self.sweeps[0]['database'], self.env.cr.dbname)
        expected = int(before.replace(tzinfo=timezone.utc).timestamp())
        self.assertAlmostEqual(self.sweeps[0]['older_than'], expected, delta=60)

    def test_a_file_the_sweep_could_not_delete_is_reported(self):
        self.patch_agent(lambda method, url, payload, headers: {'deleted': [], 'failed': ['1764200011.1']})
        with self.assertLogs(CRON_LOGGER, level='WARNING') as logs:
            self.assertEqual(self.expire(), 0)
        self.assertIn('1764200011.1', logs.output[0])

    def test_a_file_the_batch_could_not_delete_stays_available_and_the_rest_expire(self):
        stuck = self.recorded_call('1764200012.1', days_ago=RETENTION_DAYS + 20)
        expired = self.recorded_call('1764200012.2')
        self.patch_batch(lambda method, url, payload, headers: {
            'deleted': [expired.linkedid], 'missing': [], 'failed': [stuck.linkedid],
        })
        with self.assertLogs(CRON_LOGGER, level='WARNING') as logs:
            self.assertEqual(self.expire(), 1)
        self.assertEqual((stuck.recording_state, expired.recording_state), ('available', 'expired'))
        self.assertIn(stuck.linkedid, logs.output[0])

    def test_no_agent_leaves_every_recording_available(self):
        self.env['ir.config_parameter'].sudo().set_param('liwan.telephony.agent_url', '')
        call = self.recorded_call('1764200006.1')
        with self.assertLogs(CRON_LOGGER, level='WARNING'):
            self.assertEqual(self.expire(), 0)
        self.assertEqual(call.recording_state, 'available')
        self.assertEqual(self.sent, [])

    # --- several requests and runs ---

    def run_cron(self, *seconds_left):
        """One run as Odoo's cron starts it, whose commits answer ``seconds_left`` in turn, the last one for good.

        Returns the expired count, and the ``(processed, remaining)`` of every commit is kept in ``self.commits``.
        """
        self.commits = []
        answers = itertools.chain(seconds_left, itertools.repeat(seconds_left[-1]))

        def commit(_cron, processed=0, *, remaining=None):
            self.env.flush_all()
            self.commits.append((processed, remaining))
            return next(answers)

        self.patch(type(self.env['ir.cron']), '_commit_progress', commit)
        return self.env['liwan.telephony.cron'].with_context(ir_cron_progress_id=1)._liwan_expire_recordings()

    def fail_requests_naming(self, linkedids, error=TimeoutError):
        """The agent answers no request that names one of ``linkedids`` and deletes the others."""
        self.asked = []

        def answer(method, url, payload, headers):
            asked = json.loads(payload)['linkedids']
            self.asked.append(asked)
            if set(asked) & set(linkedids):
                raise error
            return {'deleted': asked, 'missing': []}

        self.patch_batch(answer)

    def agent_down(self):
        self.fail_requests_naming(self.env['liwan.telephony.call'].search([]).mapped('linkedid'))

    def draw(self, pick):
        """``pick(count)`` is the call asked about after one that failed alone."""
        self.patch(type(self.env['liwan.telephony.cron']), '_liwan_draw', lambda _cron, count: pick(count))

    def run_failing(self, *seconds_left):
        """A run of which some requests fail, with the warnings it logs in ``self.warnings``."""
        with self.assertLogs(CRON_LOGGER, level='WARNING') as logs, self.assertLogs(AGENT_LOGGER, level='WARNING'):
            expired = self.run_cron(*(seconds_left or (9,)))
        self.warnings = '\n'.join(logs.output)
        return expired

    def planned_runs(self):
        """The moments the retention cron is planned to run at later, the daily run apart."""
        return self.env['ir.cron.trigger'].search([
            ('cron_id', '=', self.env.ref(RETENTION_CRON).id), ('call_at', '>', fields.Datetime.now()),
        ]).mapped('call_at')

    def assert_in(self, moment, delay):
        self.assertAlmostEqual(moment, fields.Datetime.now() + delay, delta=timedelta(minutes=1))

    def pass_time(self, delay):
        """``delay`` went by for the calls that wait and the runs that are planned."""
        for call in self.env['liwan.telephony.call'].search([('recording_ask_after', '!=', False)]):
            call.recording_ask_after -= delay
        for trigger in self.env['ir.cron.trigger'].search([('cron_id', '=', self.env.ref(RETENTION_CRON).id)]):
            trigger.call_at -= delay

    def test_every_batch_is_committed_before_the_next_request(self):
        calls = [self.recorded_call(f'1764200200.{index}') for index in range(RETENTION_BATCH + 1)]
        settled = []

        def answer(method, url, payload, headers):
            settled.append(sum(call.recording_state == 'expired' for call in calls))
            settled.append(len(self.commits))
            return self.answer_deleted(method, url, payload, headers)

        self.patch_batch(answer)
        self.assertEqual(self.run_cron(9), len(calls))
        self.assertEqual(settled, [0, 1, RETENTION_BATCH, 2])
        self.assertEqual(self.commits, [(0, len(calls)), (RETENTION_BATCH, None), (1, None), (0, 0)])

    def test_a_run_out_of_time_reports_what_is_left_and_the_next_one_finishes(self):
        for index in range(2 * RETENTION_BATCH + 1):
            self.recorded_call(f'1764200201.{index}')
        self.assertEqual(self.run_cron(9, 0), RETENTION_BATCH)
        self.assertEqual(len(self.sent), 1)
        # Work left and work done: Odoo runs the cron again right after the other due jobs.
        self.assertEqual(self.commits[-1], (0, RETENTION_BATCH + 1))
        self.assertEqual(self.sweeps, [])
        self.assertEqual(self.run_cron(9), RETENTION_BATCH + 1)
        self.assertEqual(self.commits[-1], (0, 0))
        self.assertEqual(len(self.sweeps), 1)

    def test_a_run_started_without_time_left_asks_nothing(self):
        self.recorded_call('1764200202.1')
        self.assertEqual(self.run_cron(0), 0)
        self.assertEqual(self.sent, [])
        self.assertEqual(self.commits, [(0, 1), (0, 1)])

    def test_a_timeout_in_the_middle_expires_nothing_and_the_next_run_finishes(self):
        """The agent went on deleting after Odoo stopped waiting: the repeat finds those recordings missing."""
        calls = [self.recorded_call(f'1764200203.{index}') for index in range(2 * RETENTION_BATCH)]
        gone = set()

        def answer(method, url, payload, headers):
            asked = json.loads(payload)['linkedids']
            self.sent.append((method, url, asked))
            missing = [linkedid for linkedid in asked if linkedid in gone]
            gone.update(asked)
            if len(self.sent) == 2:
                raise TimeoutError
            return {'deleted': [linkedid for linkedid in asked if linkedid not in missing], 'missing': missing}

        self.patch_batch(answer)
        # The row of failures ends before the time is looked at: half the batch is asked about again at once.
        self.assertEqual(self.run_failing(9, 5, 0), RETENTION_BATCH + RETENTION_BATCH // 2)
        self.assertEqual(len(self.sent), 3)
        self.assertEqual({call.recording_state for call in calls[-(RETENTION_BATCH // 2):]}, {'available'})
        self.assertEqual(self.run_cron(9), RETENTION_BATCH // 2)
        self.assertEqual({call.recording_state for call in calls}, {'expired'})

    def test_a_call_that_always_fails_does_not_stop_the_others_and_is_asked_again_after_an_hour(self):
        stuck = self.recorded_call('1764200204.0', days_ago=RETENTION_DAYS + 90)
        others = [self.recorded_call(f'1764200204.{index}') for index in range(1, RETENTION_BATCH + 6)]
        self.fail_requests_naming([stuck.linkedid], error=urllib.error.HTTPError(AGENT_URL, 502, 'bad', {}, None))
        self.assertEqual(self.run_failing(), len(others))
        self.assertEqual(stuck.recording_state, 'available')
        self.assertIn(f'deleting the recording(s) of {stuck.linkedid} failed', self.warnings)
        self.assert_in(stuck.recording_ask_after, RETRY_DELAY)
        self.assertEqual(self.planned_runs(), [stuck.recording_ask_after])
        # A run before its hour leaves it alone.
        asked = len(self.asked)
        self.assertEqual(self.run_cron(9), 0)
        self.assertEqual(len(self.asked), asked)
        self.assertEqual(len(self.planned_runs()), 1)
        self.pass_time(RETRY_DELAY)
        self.patch_batch(self.answer_deleted)
        self.assertEqual(self.run_cron(9), 1)
        self.assertEqual((stuck.recording_state, stuck.recording_ask_after), ('expired', False))

    def test_a_failing_call_is_found_although_every_failure_costs_a_timeout(self):
        """Two timeouts use up the run's time, and the next run would start over with a full batch."""
        stuck = self.recorded_call('1764200205.0')
        for index in range(1, RETENTION_BATCH + 2):
            self.recorded_call(f'1764200205.{index}')
        self.fail_requests_naming([stuck.linkedid])
        self.draw(lambda count: 0)
        self.assertEqual(self.run_failing(9, 5, 0), 1)
        self.assertEqual([len(asked) for asked in self.asked], [10, 5, 2, 1, 1])
        self.assert_in(stuck.recording_ask_after, RETRY_DELAY)
        # Work done and work left: the cron runs again at once and never meets the call that fails.
        self.assertEqual(self.commits[-1], (0, RETENTION_BATCH))
        self.assertEqual(self.run_cron(9), RETENTION_BATCH)

    def test_a_row_of_failing_calls_at_the_head_does_not_pass_for_an_agent_that_is_down(self):
        stuck = [self.recorded_call(f'1764200206.{index}') for index in range(5)]
        backlog = [self.recorded_call(f'1764200207.{index}') for index in range(3 * RETENTION_BATCH)]
        self.fail_requests_naming([call.linkedid for call in stuck])
        self.draw(lambda count: count - 1)
        self.assertEqual(self.run_failing(), len(backlog))
        self.assertEqual({call.recording_state for call in backlog}, {'expired'})
        self.assertEqual({call.recording_state for call in stuck}, {'available'})
        for call in stuck:
            self.assertEqual(self.asked.count([call.linkedid]), 1)
            self.assert_in(call.recording_ask_after, RETRY_DELAY)
        self.assertEqual(len(self.planned_runs()), 1)
        self.assertEqual(len(self.sweeps), 1)

    def test_a_recording_the_agent_keeps_is_asked_about_once_a_day(self):
        kept = self.recorded_call('1764200208.0')
        failed = self.recorded_call('1764200208.1')
        refused = self.recorded_call('1764 200208/2')
        other = self.recorded_call('1764200208.3')

        def answer(method, url, payload, headers):
            self.sent.append((method, url, json.loads(payload)['linkedids']))
            return {'deleted': [other.linkedid], 'missing': [], 'failed': [failed.linkedid]}

        self.patch_batch(answer)
        with self.assertLogs(CRON_LOGGER, level='WARNING'):
            self.assertEqual(self.run_cron(9), 1)
        for call in (kept, failed, refused):
            self.assertEqual(call.recording_state, 'available')
            self.assert_in(call.recording_ask_after, HELD_DELAY)
        self.assertEqual(self.planned_runs(), [kept.recording_ask_after])
        self.assertEqual(self.run_cron(9), 0)
        self.assertEqual(len(self.sent), 1)
        self.pass_time(HELD_DELAY)
        with self.assertLogs(CRON_LOGGER, level='WARNING'):
            self.run_cron(9)
        self.assertEqual(self.sent[1][2], [kept.linkedid, failed.linkedid])

    def keep_recordings(self):
        """The agent still counts a leg of every call as live."""
        def answer(method, url, payload, headers):
            self.sent.append((method, url, json.loads(payload)['linkedids']))
            return {'deleted': [], 'missing': []}

        self.patch_batch(answer)

    def run_keeping(self):
        with self.assertLogs(CRON_LOGGER, level='WARNING'):
            self.run_cron(9)

    def test_an_erased_recording_the_agent_keeps_is_asked_about_a_day_later_not_two(self):
        """The erasure at 15:00, the daily run at 02:00: the call is due between two daily runs."""
        call = self.recorded_call('1764200212.1', days_ago=1)
        call._liwan_anonymise()
        self.keep_recordings()
        self.run_keeping()
        self.assertEqual(self.planned_runs(), [call.recording_ask_after])
        self.assert_in(call.recording_ask_after, HELD_DELAY)
        self.pass_time(timedelta(hours=11))
        self.assertEqual(self.run_cron(9), 0)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.planned_runs(), [call.recording_ask_after])
        self.pass_time(timedelta(hours=13))
        # The planned run is the one that is due now.
        self.assertEqual(self.planned_runs(), [])
        self.patch_batch(self.answer_deleted)
        self.assertEqual(self.run_cron(9), 1)

    def test_a_daily_run_five_hours_late_does_not_delay_a_recording_the_agent_keeps(self):
        call = self.recorded_call('1764200213.1')
        self.keep_recordings()
        self.run_keeping()
        self.pass_time(HELD_DELAY)
        self.run_keeping()
        self.assertEqual(len(self.sent), 2)
        self.pass_time(timedelta(hours=5))
        # The late daily run finds it waiting for its own run, which stays planned.
        self.assertEqual(self.run_cron(9), 0)
        self.assertEqual(len(self.sent), 2)
        self.assertEqual(self.planned_runs(), [call.recording_ask_after])
        self.assert_in(call.recording_ask_after, HELD_DELAY - timedelta(hours=5))

    def test_an_earlier_run_replaces_the_planned_one(self):
        kept = self.recorded_call('1764200214.1')
        self.keep_recordings()
        self.run_keeping()
        self.recorded_call('1764200214.2')
        self.agent_down()
        self.run_failing()
        [planned] = self.planned_runs()
        self.assert_in(planned, RETRY_DELAY)
        self.pass_time(RETRY_DELAY)
        self.patch_batch(self.answer_deleted)
        self.assertEqual(self.run_cron(9), 1)
        self.assertEqual(self.planned_runs(), [kept.recording_ask_after])

    def test_recordings_the_agent_reports_failed_do_not_count_as_failed_requests(self):
        """More refused recordings than a row of failed requests could pass, and a good one behind them."""
        refused = [
            self.recorded_call(f'1764200215.{index}')
            for index in range((FAILED_REQUESTS_LIMIT + 2) * RETENTION_BATCH)
        ]
        good = self.recorded_call('1764200216.1')

        def answer(method, url, payload, headers):
            asked = json.loads(payload)['linkedids']
            self.sent.append((method, url, asked))
            return {
                'deleted': [linkedid for linkedid in asked if linkedid == good.linkedid], 'missing': [],
                'failed': [linkedid for linkedid in asked if linkedid != good.linkedid],
            }

        self.patch_batch(answer)
        with self.assertLogs(CRON_LOGGER, level='WARNING') as logs:
            self.assertEqual(self.run_cron(9), 1)
        self.assertNotIn('none was answered since', '\n'.join(logs.output))
        self.assertEqual(len(self.sent), FAILED_REQUESTS_LIMIT + 3)
        self.assertEqual(good.recording_state, 'expired')
        self.assertEqual({call.recording_state for call in refused}, {'available'})
        for call in refused:
            self.assert_in(call.recording_ask_after, HELD_DELAY)

    def test_the_sweep_runs_although_every_deletion_request_failed(self):
        """Six calls that always fail use up the row of failures: the files no call points at are still swept."""
        calls = [self.recorded_call(f'1764200217.{index}') for index in range(6)]
        self.agent_down()
        self.orphans = ['1764200218.1']
        self.assertEqual(self.run_failing(), 0)
        self.assertEqual([len(asked) for asked in self.asked], [6, 3, 1, 1, 1, 1, 1, 1])
        self.assertEqual(len(self.sweeps), 1)
        self.assertEqual(self.commits[-1], (0, 0))
        self.assertFalse(any(call.recording_ask_after for call in calls))
        self.assertEqual(len(self.planned_runs()), 1)

    def test_an_erasure_does_not_wait_for_an_earlier_attempt(self):
        call = self.recorded_call('1764200209.1')
        call.recording_ask_after = fields.Datetime.now() + HELD_DELAY
        call._liwan_anonymise()
        self.assertFalse(call.recording_ask_after)
        self.assertEqual(self.run_cron(9), 1)

    def test_an_erased_call_is_first_again_when_the_agent_comes_back(self):
        for backlog in (0, 2 * RETENTION_BATCH):
            with self.subTest(backlog=backlog):
                erased = self.recorded_call(f'1764200210.{backlog}', days_ago=1)
                waiting = [self.recorded_call(f'176420021{backlog}.{index}') for index in range(1, backlog + 1)]
                erased._liwan_anonymise()
                self.agent_down()
                self.assertEqual(self.run_failing(), 0)
                self.assertLessEqual(len(self.asked), FAILED_REQUESTS_LIMIT)
                # Nothing reported as left: Odoo must not start the cron again at once.
                self.assertEqual(self.commits[-1], (0, 0))
                self.assertFalse(any(call.recording_ask_after for call in (erased, *waiting)))
                [planned] = self.planned_runs()
                self.assert_in(planned, RETRY_DELAY)
                self.pass_time(RETRY_DELAY)
                self.sent = []
                self.patch_batch(self.answer_deleted)
                self.assertEqual(self.run_cron(9), backlog + 1)
                self.assertEqual(self.sent[0][2], [erased.linkedid])
                self.assertEqual(self.planned_runs(), [])

    def test_an_outage_plans_one_run_however_often_the_cron_runs(self):
        erased = [self.recorded_call(f'1764200230.{index}', days_ago=1) for index in range(3)]
        for index in range(2 * RETENTION_BATCH):
            self.recorded_call(f'1764200231.{index}')
        self.agent_down()
        for call in erased:
            call._liwan_anonymise()
            self.run_failing()
        for _day in range(2):
            self.run_failing()
        self.assertEqual(len(self.planned_runs()), 1)
        # The planned run is over and the agent still down: the next one is planned, alone again.
        self.pass_time(RETRY_DELAY)
        self.run_failing()
        self.assertEqual(len(self.planned_runs()), 1)

    def test_a_run_with_only_waiting_calls_asks_nothing_and_plans_the_first_of_them(self):
        first = fields.Datetime.now() + timedelta(minutes=20)
        for index in range(3):
            self.recorded_call(f'1764200232.{index}').recording_ask_after = first + index * timedelta(minutes=15)
        for _run in range(2):
            self.assertEqual(self.run_cron(9), 0)
        self.assertEqual(self.sent, [])
        self.assertEqual(self.commits, [(0, 0), (0, 0)])
        self.assertEqual(self.planned_runs(), [first])

    def test_an_erasure_during_a_run_comes_before_the_rest_of_the_backlog(self):
        backlog = [self.recorded_call(f'1764200233.{index}') for index in range(3 * RETENTION_BATCH)]
        erased = self.recorded_call('1764200234.1', days_ago=1)

        def answer(method, url, payload, headers):
            if not self.sent:
                # Nothing of the second batch was asked about yet.
                (backlog[RETENTION_BATCH] | erased)._liwan_anonymise()
            return self.answer_deleted(method, url, payload, headers)

        self.patch_batch(answer)
        self.assertEqual(self.run_cron(9), len(backlog) + 1)
        self.assertEqual(self.sent[1][2], [backlog[RETENTION_BATCH].linkedid, erased.linkedid])
