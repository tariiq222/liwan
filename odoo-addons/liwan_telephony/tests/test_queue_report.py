# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.fields import Command
from odoo.tests import tagged

from .common import (
    MANAGER_PASSWORD,
    PHONE_USER_PASSWORD,
    LiwanTelephonyCase,
    LiwanTelephonyEventsCase,
    set_feature,
)
from .test_telephony_calls import assert_refused
from odoo.addons.liwan_telephony.controllers import telephony_reports
from odoo.addons.liwan_telephony.models.feature_registry import (
    EVENTS_FEATURE,
    QUEUES_FEATURE,
    RECORDING_FEATURE,
)

REPORT = '/api/v1/telephony/queue-report'
CALLS = '/api/v1/telephony/calls'
PERIOD = '?from=2026-11-25&to=2026-11-25'


@tagged('post_install', '-at_install', 'liwan')
class TestQueueReport(LiwanTelephonyCase):

    def setUp(self):
        super().setUp()
        for key in (EVENTS_FEATURE, QUEUES_FEATURE, RECORDING_FEATURE):
            set_feature(self, key)
        self.manager.tz = 'Asia/Riyadh'
        self.queue = self.env['liwan.telephony.queue'].create({'name': 'Support', 'number': '7001'})
        self.sign_in(self.manager, MANAGER_PASSWORD)

    def make_call(self, key, **values):
        return self.env['liwan.telephony.call'].create({
            'linkedid': key, 'direction': 'in', 'state': 'ended', 'queue_id': self.queue.id,
            'started_at': '2026-11-25 09:00:00', 'ended_at': '2026-11-25 09:02:00',
            'wait_seconds': 15, **values,
        })

    def answered_call(self, talk, agent):
        return self.make_call(
            f'report-talk-{agent.id}-{talk}', user_id=agent.id, answered_at='2026-11-25 09:00:00',
            ended_at=f'2026-11-25 09:{talk // 60:02d}:{talk % 60:02d}',
        )

    def offer(self, agent, **values):
        return self.env['liwan.telephony.queue.offer'].create({
            'queue_id': self.queue.id, 'user_id': agent.id, 'occurred_at': '2026-11-25 09:00:00', **values,
        })

    def report(self, query=''):
        response = self.api('GET', REPORT + PERIOD + query)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def offers_by_agent(self, report):
        return {row['agent']['id'] if row['agent'] else None: (row['total'], row['missed'], row['offered'])
                for row in report['byAgent']}

    def test_handling_time_adds_the_wrap_up_per_answered_call(self):
        settings = self.env['liwan.telephony.settings']._liwan_current()
        settings.queue_wrap_up_seconds = 10
        self.answered_call(60, self.manager)
        self.answered_call(30, self.manager)
        self.make_call('report-unanswered')
        report = self.report()
        for metrics in [report['summary'], *report['byQueue'], *report['byDate']]:
            self.assertEqual((metrics['handleSeconds'], metrics['averageHandleSeconds']), (110, 55))
        settings.report_handle_time_mode = 'talk'
        summary = self.report()['summary']
        self.assertEqual((summary['handleSeconds'], summary['averageHandleSeconds']), (90, 45))

    def test_agent_rows_count_missed_offers(self):
        self.answered_call(60, self.manager)
        self.make_call('report-unassigned')
        for _ in range(2):
            self.offer(self.manager)
        self.offer(self.phone_user)
        # Outside the local day of the report.
        self.offer(self.phone_user, occurred_at='2026-11-24 20:59:59')
        self.offer(self.phone_user, occurred_at='2026-11-25 21:00:00')
        self.assertEqual(self.offers_by_agent(self.report()), {
            None: (1, 0, 0), self.manager.id: (1, 2, 3), self.phone_user.id: (0, 1, 1),
        })
        self.assertEqual(
            self.offers_by_agent(self.report(f'&user_id={self.phone_user.id}')), {self.phone_user.id: (0, 1, 1)},
        )
        other = self.env['liwan.telephony.queue'].create({'name': 'Sales', 'number': '7003'})
        self.offer(self.phone_user, queue_id=other.id)
        self.assertEqual(self.offers_by_agent(self.report(f'&queueId={other.id}')), {self.phone_user.id: (0, 1, 1)})

    def test_recording_ready_never_opens_a_live_or_unfinished_call(self):
        self.call.recording_state = 'available'
        for state, ended in (('answered', '2026-11-25 09:02:00'), ('ringing', False), ('ended', False)):
            self.call.write({'state': state, 'ended_at': ended})
            assert_refused(self, self.api('GET', f'{CALLS}/{self.call.id}/recording'), 404, 'not_found')

    def test_recording_filter_is_authorized_and_only_available_after_end(self):
        ready = self.make_call('report-ready', recording_state='available')
        self.call.recording_state = 'available'
        body = self.api('GET', CALLS + '?recordingState=available').json()
        self.assertEqual([item['id'] for item in body['items']], [ready.id])
        assert_refused(self, self.api('GET', CALLS + '?recordingState=bogus'), 422, 'invalid', 'recordingState')
        self.sign_in(self.phone_user, PHONE_USER_PASSWORD)
        assert_refused(self, self.api('GET', CALLS + '?recordingState=available'), 403, 'forbidden')
        own = self.make_call('report-own', user_id=self.phone_user.id, recording_state='available')
        self.assertEqual(self.api('GET', f'{CALLS}/{own.id}').json()['recordingState'], 'none')

    def test_totals_have_explicit_denominators_and_no_caller_identity(self):
        self.env['liwan.telephony.settings']._liwan_current().queue_wrap_up_seconds = 10
        self.make_call('report-answer', user_id=self.manager.id, answered_at='2026-11-25 09:00:15', recording_state='available')
        self.make_call('report-abandoned', state='missed', abandoned=True)
        self.make_call('report-other', state='failed', anonymised_at='2026-11-25 09:03:00', recording_state='available')
        self.make_call('report-live', state='answered', ended_at=False)
        self.make_call('report-undated', started_at=False)
        response = self.api('GET', REPORT + PERIOD)
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body['summary'], {
            'total': 3, 'answered': 1, 'abandoned': 1, 'other': 1,
            'waitSeconds': 45, 'waitCount': 3, 'averageWaitSeconds': 15,
            'talkSeconds': 105, 'talkCount': 1, 'averageTalkSeconds': 105,
            'handleSeconds': 115, 'averageHandleSeconds': 115, 'recordingsAvailable': 1,
        })
        self.assertEqual(body['byQueue'][0]['queue'], {'id': self.queue.id, 'name': 'Support'})
        self.assertEqual([item['agent'] for item in body['byAgent']], [None, {'id': self.manager.id, 'name': self.manager.name}])
        self.assertEqual(body['byDate'][0]['date'], '2026-11-25')
        self.assertNotIn('remoteNumber', response.text)
        self.assertNotIn('linkedid', response.text)
        self.assertNotIn('url', response.text)

    def test_explicit_timezone_link_keeps_scheduled_period_and_refuses_unknown_zones(self):
        self.make_call('report-explicit-before', started_at='2026-11-24 22:00:00', wait_seconds=5)
        self.make_call('report-explicit-after', started_at='2026-11-25 23:00:00', wait_seconds=25)
        default = self.api('GET', REPORT + PERIOD).json()
        self.assertEqual((default['timeZone'], default['summary']['total']), ('Asia/Riyadh', 1))
        explicit = self.api('GET', REPORT + PERIOD + '&timeZone=UTC').json()
        self.assertEqual((explicit['timeZone'], explicit['summary']['total']), ('UTC', 1))
        self.assertEqual((default['summary']['waitSeconds'], explicit['summary']['waitSeconds']), (5, 25))
        self.assertEqual(explicit['byDate'][0]['date'], '2026-11-25')
        for zone in ('Unknown/Zone', '', '/etc/passwd'):
            assert_refused(self, self.api('GET', REPORT + PERIOD + '&timeZone=' + zone), 422, 'invalid', 'timeZone')

    def test_explicit_company_pin_must_match_without_switching_or_exposing_data(self):
        self.make_call('report-company-pin')
        current = self.company.id
        self.assertEqual(self.api('GET', REPORT + PERIOD + f'&companyId={current}').json()['summary']['total'], 1)
        foreign = self.env['res.company'].create({'name': 'Pinned foreign company'})
        # Even a company the actor belongs to cannot be selected implicitly by a protected link.
        self.manager.company_ids = [Command.link(foreign.id)]
        assert_refused(self, self.api('GET', REPORT + PERIOD + f'&companyId={foreign.id}'), 403, 'forbidden', 'companyId')
        for value in ('', '0', '-1', 'abc', '1.0', 'true', '01', '1e0', '9007199254740992'):
            assert_refused(self, self.api('GET', REPORT + PERIOD + '&companyId=' + value), 422, 'invalid', 'companyId')
        for duplicate in (current, foreign.id):
            assert_refused(self, self.api('GET', REPORT + PERIOD + f'&companyId={current}&companyId={duplicate}'), 422, 'invalid', 'companyId')
        self.assertEqual(self.api('GET', REPORT + PERIOD).json()['summary']['total'], 1)

    def test_a_requested_callback_is_counted_as_other_and_keeps_the_total_exact(self):
        self.make_call('report-answer', user_id=self.manager.id, answered_at='2026-11-25 09:00:15')
        self.make_call('report-abandoned', state='missed', abandoned=True, queue_outcome='abandoned')
        self.make_call('report-callback', state='missed', abandoned=False, queue_outcome='callback_requested')
        summary = self.api('GET', REPORT + PERIOD).json()['summary']
        self.assertEqual((summary['answered'], summary['abandoned'], summary['other']), (1, 1, 1))
        self.assertEqual(summary['total'], summary['answered'] + summary['abandoned'] + summary['other'])

    def test_civil_date_boundaries_are_in_user_timezone(self):
        included = self.make_call('report-midnight', started_at='2026-11-24 21:00:00')
        self.make_call('report-next', started_at='2026-11-25 21:00:00')
        self.make_call('report-before', started_at='2026-11-24 20:59:59')
        report = self.api('GET', REPORT + PERIOD).json()
        self.assertEqual(report['summary']['total'], 1)
        self.assertEqual(report['timeZone'], 'Asia/Riyadh')
        calls = self.api('GET', CALLS + PERIOD).json()
        self.assertIn(included.id, [row['id'] for row in calls['items']])
        self.assertNotIn('report-next', [row['linkedid'] for row in calls['items']])

    def test_invalid_ranges_filters_and_overflow_fail_explicitly(self):
        for query, field in (('', 'from'), ('?from=2026-11-25', 'to'),
                             ('?from=2026-02-30&to=2026-03-01', 'from'),
                             ('?from=2026-11-26&to=2026-11-25', 'to'),
                             ('?from=2026-01-01&to=2026-04-03', 'to'),
                             (PERIOD + '&queueId=-1', 'queueId'), (PERIOD + '&user_id=abc', 'user_id')):
            assert_refused(self, self.api('GET', REPORT + query), 422, 'invalid', field)
        self.make_call('report-overflow')
        self.patch(telephony_reports, 'MAX_REPORT_CALLS', 0)
        assert_refused(self, self.api('GET', REPORT + PERIOD), 422, 'report_too_large', 'from')

    def test_recordings_denied_and_company_isolation(self):
        self.make_call('report-secret-recording', recording_state='available')
        foreign = self.env['res.company'].create({'name': 'Other company'})
        foreign_queue = self.env['liwan.telephony.queue'].with_company(foreign).create({'name': 'Foreign', 'number': '7002'})
        self.env['liwan.telephony.call'].with_company(foreign).create({
            'linkedid': 'report-foreign', 'direction': 'in', 'state': 'ended', 'queue_id': foreign_queue.id,
            'started_at': '2026-11-25 09:00:00', 'ended_at': '2026-11-25 09:01:00',
        })
        set_feature(self, RECORDING_FEATURE, False)
        body = self.api('GET', REPORT + PERIOD).json()
        self.assertEqual(body['summary']['total'], 1)
        self.assertIsNone(body['summary']['recordingsAvailable'])
        self.assertEqual(self.api('GET', REPORT + PERIOD + f'&queueId={foreign_queue.id}').json()['summary']['total'], 0)
        self.sign_in(self.phone_user, PHONE_USER_PASSWORD)
        assert_refused(self, self.api('GET', REPORT + PERIOD), 403, 'forbidden')
        self.sign_in(self.manager, MANAGER_PASSWORD)
        set_feature(self, QUEUES_FEATURE, False)
        assert_refused(self, self.api('GET', REPORT + PERIOD), 403, 'feature_not_included')

    def test_a_supervisor_without_read_all_keeps_own_call_scope_and_no_recording_access(self):
        permissions = self.env['liwan.access.permission'].search([
            ('key', 'in', ['telephony.use', 'telephony.supervise']),
        ])
        role = self.env['liwan.access.role'].create({
            'key': 'report_supervisor', 'name_ar': 'مشرف', 'name_en': 'Supervisor', 'type': 'custom',
            'permission_ids': [Command.set(permissions.ids)],
        })
        self.env['liwan.access.service']._liwan_replace_assignments(self.phone_user, [{
            'role_id': role.id, 'company_id': self.company.id,
        }])
        self.make_call('report-visible', user_id=self.phone_user.id, recording_state='available')
        self.make_call('report-invisible', user_id=self.manager.id, recording_state='available')
        self.offer(self.phone_user)
        self.offer(self.manager)
        self.sign_in(self.phone_user, PHONE_USER_PASSWORD)
        report = self.api('GET', REPORT + PERIOD).json()
        self.assertEqual(report['summary']['total'], 1)
        self.assertIsNone(report['summary']['recordingsAvailable'])
        # Missed offers follow the same own-rows scope as the calls.
        self.assertEqual(self.offers_by_agent(report), {self.phone_user.id: (1, 1, 1)})

    def test_empty_and_agent_filter_do_not_reidentify_anonymised_calls(self):
        self.make_call('report-anonymous', user_id=self.manager.id, anonymised_at='2026-11-25 09:03:00')
        filtered = self.api('GET', REPORT + PERIOD + f'&user_id={self.manager.id}').json()
        self.assertEqual(filtered['summary']['total'], 0)
        self.assertIsNone(filtered['summary']['averageWaitSeconds'])
        self.assertIsNone(filtered['summary']['averageTalkSeconds'])
        self.assertIsNone(filtered['summary']['averageHandleSeconds'])
        self.assertEqual(filtered['byAgent'], [])

    def test_dst_day_uses_next_local_midnight_not_a_fixed_24_hour_span(self):
        self.manager.tz = 'America/New_York'
        self.make_call('report-dst-start', started_at='2026-11-01 04:00:00')
        self.make_call('report-dst-extra-hour', started_at='2026-11-02 04:59:59')
        self.make_call('report-dst-next', started_at='2026-11-02 05:00:00')
        report = self.api('GET', REPORT + '?from=2026-11-01&to=2026-11-01').json()
        self.assertEqual(report['summary']['total'], 2)
        self.assertEqual(report['byDate'][0]['date'], '2026-11-01')


@tagged('post_install', '-at_install', 'liwan')
class TestQueueReportWaitEvidence(LiwanTelephonyEventsCase):
    """NULL is retained by actual ingress; Odoo's scalar Integer read alone loses this evidence."""

    def setUp(self):
        super().setUp()
        set_feature(self, QUEUES_FEATURE)
        self.manager.tz = 'Asia/Riyadh'
        self.queue = self.env['liwan.telephony.queue'].create({'name': 'Observed waits', 'number': '7010'})
        self.sign_in(self.manager, MANAGER_PASSWORD)

    def ingress(self, key, wait, *, day='25'):
        # The wire requires the key; null means the phone system supplied no measurement.
        values = {
            'state': 'ended', 'queue_id': self.queue.id, 'connected_number': '1001', 'dialed_exten': '1001',
            'wait_seconds': wait,
            'started_at': f'2026-11-{day}T09:00:00Z', 'answered_at': f'2026-11-{day}T09:00:30Z',
            'ended_at': f'2026-11-{day}T09:02:00Z',
        }
        payload = self.make_envelope(key, linkedid=key, **values)
        response = self.post_event(payload)
        self.assertEqual(response.status_code, 200, response.text)
        return self.env['liwan.telephony.call'].browse(response.json()['callId'])

    def test_unknown_wait_is_not_a_measured_zero_in_every_report_breakdown_or_call(self):
        thirty = self.ingress('wait-evidence-thirty', 30)
        missing = self.ingress('wait-evidence-omitted', None)
        # SQL NULL survives ingress even though the scalar Integer API reads both NULL and zero as0.
        evidence = self.env['liwan.telephony.call']._read_group(
            [('id', 'in', [thirty.id, missing.id])], ['id'], ['wait_seconds:count'],
        )
        self.assertEqual({call.id: count for call, count in evidence}, {thirty.id: 1, missing.id: 0})
        self.assertEqual(missing.wait_seconds, 0)
        report = self.api('GET', REPORT + PERIOD).json()
        for metrics in [report['summary'], *report['byQueue'], *report['byAgent'], *report['byDate']]:
            self.assertEqual((metrics['total'], metrics['waitSeconds'], metrics['waitCount'], metrics['averageWaitSeconds']), (2, 30, 1, 30))
        self.assertIsNone(self.api('GET', f'{CALLS}/{missing.id}').json()['waitSeconds'])
        listed = self.api('GET', CALLS + PERIOD).json()['items']
        self.assertIsNone(next(row for row in listed if row['id'] == missing.id)['waitSeconds'])
        zero = self.ingress('wait-evidence-zero', 0)
        report = self.api('GET', REPORT + PERIOD).json()
        for metrics in [report['summary'], *report['byQueue'], *report['byAgent'], *report['byDate']]:
            self.assertEqual((metrics['total'], metrics['waitSeconds'], metrics['waitCount'], metrics['averageWaitSeconds']), (3, 30, 2, 15))
        self.assertEqual(self.api('GET', f'{CALLS}/{zero.id}').json()['waitSeconds'], 0)
        # A later event that carries no observation preserves a measured zero.
        payload = self.make_envelope('wait-evidence-zero-late', linkedid=zero.linkedid, queue_id=self.queue.id)
        self.assertEqual(self.post_event(payload).status_code, 200)
        self.assertEqual(self.api('GET', f'{CALLS}/{zero.id}').json()['waitSeconds'], 0)

    def test_an_unknown_only_day_has_no_wait_average_and_keeps_known_days_separate(self):
        self.ingress('wait-evidence-known-day', 30)
        self.ingress('wait-evidence-unknown-day', None, day='26')
        report = self.api('GET', REPORT + '?from=2026-11-25&to=2026-11-26').json()
        self.assertEqual([(row['date'], row['waitCount'], row['averageWaitSeconds']) for row in report['byDate']], [
            ('2026-11-25', 1, 30), ('2026-11-26', 0, None),
        ])
