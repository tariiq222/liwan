# Part of Odoo. See LICENSE file for full copyright and licensing details.
import json
from datetime import datetime, timedelta
from types import SimpleNamespace

from odoo.sql_db import BaseCursor
from odoo.tests import tagged

from .common import AGENT_KEY, LINE_NUMBERS, PHONE_USER_PASSWORD, set_feature
from .test_telephony_calls import assert_refused
from .test_telephony_queue_api import LiwanTelephonyQueueApiCase
from odoo.addons.liwan_telephony.models.agent_client import _liwan_sign_reverse
from odoo.addons.liwan_telephony.models.telephony_business_hours import (
    default_timezone,
    snapshot_revision,
)

HOURS = '/api/v1/telephony/business-hours'
AGENT_LOGGER = 'odoo.addons.liwan_telephony.models.agent_client'
SCHEDULE = {'timezone': 'Asia/Riyadh', 'weekly': [{'day': 0, 'startMinute': 480, 'endMinute': 1020}],
            'exceptions': [{'date': '2026-12-25', 'windows': []}], 'closedDestination': {'type': 'hangup'}}


@tagged('post_install', '-at_install', 'liwan')
class TestTelephonyBusinessHours(LiwanTelephonyQueueApiCase):
    def setUp(self):
        super().setUp()
        set_feature(self, 'telephony.ivr')

    def test_default_roundtrip_and_existing_did(self):
        default = self.ok('GET', HOURS)
        self.assertEqual(default['weekly'], [])
        self.assertEqual(default['exceptions'], [])
        self.assertIsNone(default['closedDestination'])
        self.assertFalse(self.line.number_ids[0].follow_business_hours)
        self.assertEqual(self.line._liwan_agent_payload()['company_id'], self.company.id)
        self.assertFalse(self.line._liwan_agent_payload()['routes'][0]['follow_business_hours'])
        saved = self.ok('PUT', HOURS, SCHEDULE)
        self.assertEqual(saved['weekly'], SCHEDULE['weekly'])
        self.assertEqual(self.ok('GET', HOURS), saved)
        self.assertEqual(saved['closedDestination']['type'], 'hangup')

    def test_invalid_windows_dates_timezone_and_foreign_target(self):
        branch = self.env['res.company'].create({'name': 'Other hours company'})
        foreign = self.env['liwan.telephony.extension'].create({'number': '8312', 'company_id': branch.id})
        for change, field in (
            ({'timezone': 'No/Such'}, 'timezone'),
            ({'exceptions': [{'date': '2026-12-25', 'windows': [{'startMinute': i * 2, 'endMinute': i * 2 + 1} for i in range(49)]}]}, 'exceptions'),
            ({'weekly': [{'day': True, 'startMinute': 0, 'endMinute': 60}]}, 'weekly'),
            ({'weekly': [{'day': 0, 'startMinute': 30, 'endMinute': 30}]}, 'weekly'),
            ({'weekly': [{'day': 0, 'startMinute': 0, 'endMinute': 60}, {'day': 0, 'startMinute': 59, 'endMinute': 90}]}, 'weekly'),
            ({'exceptions': [{'date': '2026-02-30', 'windows': []}]}, 'exceptions'),
            ({'exceptions': [{'date': '2026-12-25', 'windows': []}] * 2}, 'exceptions'),
            ({'closedDestination': {'type': 'extension', 'extensionId': foreign.id}}, 'closedDestination'),
            ({'closedDestination': {'type': 'external', 'number': '+966500000000'}}, 'closedDestination'),
        ):
            with self.subTest(change=change):
                assert_refused(self, self.api('PUT', HOURS, json={**SCHEDULE, **change}), 422, 'invalid', field)

    def test_opt_in_requires_configured_hours_and_cannot_clear_used_destination(self):
        path = f'/api/v1/telephony/lines/{self.line.id}'
        body = {'numbers': [{'number': LINE_NUMBERS[0], 'destination': {'type': 'extension', 'extensionId': self.extension.id}, 'followBusinessHours': True}]}
        assert_refused(self, self.api('PATCH', path, json=body), 422, 'invalid', 'numbers')
        self.ok('PUT', HOURS, SCHEDULE)
        self.assertTrue(self.ok('PATCH', path, body)['numbers'][0]['followBusinessHours'])
        assert_refused(self, self.api('PUT', HOURS, json={**SCHEDULE, 'closedDestination': None}), 422, 'invalid', 'closedDestination')

    def test_permissions_feature_and_company_scope(self):
        self.sign_in(self.phone_user, PHONE_USER_PASSWORD)
        assert_refused(self, self.api('GET', HOURS), 403, 'forbidden')
        assert_refused(self, self.api('PUT', HOURS, json=SCHEDULE), 403, 'forbidden')
        parent_hours = self.env['liwan.telephony.business.hours'].create({
            'company_id': self.company.id, 'timezone': 'Asia/Dubai',
            'weekly_ids': [(0, 0, {'day': 1, 'start_minute': 60, 'end_minute': 120})],
        })
        self.sign_in_branch_manager()
        self.ok('PUT', HOURS, {**SCHEDULE, 'timezone': 'Europe/London'})
        saved = self.ok('GET', HOURS)
        self.assertEqual(saved['timezone'], 'Europe/London')
        self.assertEqual(saved['weekly'], SCHEDULE['weekly'])
        parent_hours.invalidate_recordset()
        self.assertEqual(parent_hours.timezone, 'Asia/Dubai')
        self.assertEqual([(row.day, row.start_minute, row.end_minute) for row in parent_hours.weekly_ids], [(1, 60, 120)])
        set_feature(self, 'telephony.ivr', False)
        self.assertEqual(self.ok('GET', HOURS), saved)
        assert_refused(self, self.api('PUT', HOURS, json=SCHEDULE), 403, 'feature_not_included')

    def test_hours_snapshot_and_signed_after_commit_request(self):
        self.ok('PUT', HOURS, SCHEDULE)
        hours = self.env['liwan.telephony.business.hours'].search([('company_id', '=', self.company.id)])
        self.set_agent()
        sent = []
        self.patch_agent(lambda method, url, payload, headers: sent.append((method, url, json.loads(payload), headers)) or {'ok': True})
        hours._liwan_queue_agent_push()
        self.assertEqual(sent, [])
        self.env.cr.postcommit.run()
        method, url, body, headers = sent[0]
        self.assertEqual(method, 'PUT')
        self.assertTrue(url.endswith(f'/routing/hours/{self.company.id}'))
        self.assertEqual(body, {'database': self.env.cr.dbname, 'revision': snapshot_revision(hours.write_date), 'timezone': 'Asia/Riyadh', 'weekly': [{'day': 0, 'start_minute': 480, 'end_minute': 1020}], 'exceptions': [{'date': '2026-12-25', 'windows': []}], 'closed_destination': {'type': 'hangup', 'target': None}})
        canonical = json.dumps(body, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()
        self.assertEqual(headers['X-Liwan-Telephony-Signature'], _liwan_sign_reverse(AGENT_KEY, headers['X-Liwan-Telephony-Timestamp'], method, f'/routing/hours/{self.company.id}', canonical))

    def test_archiving_a_configured_closed_target_is_refused(self):
        self.ok('PUT', HOURS, {**SCHEDULE, 'closedDestination': {'type': 'extension', 'extensionId': self.extension.id}})
        response = self.api('PATCH', f'/api/v1/telephony/extensions/{self.extension.id}', json={'active': False})
        assert_refused(self, response, 422, 'invalid')

    def tick_clock(self):
        """``cr.now()`` is constant inside a transaction: give every call a later instant, like separate transactions."""
        instants = (datetime(2026, 12, 11, 10) + timedelta(seconds=second) for second in range(1, 1000))
        self.patch(BaseCursor, 'now', lambda _cursor: next(instants))

    def pushed_revisions(self, hours):
        self.set_agent()
        sent = []
        self.patch_agent(lambda method, url, payload, headers: sent.append(json.loads(payload)) or {'applied': True, 'revision': 0})
        hours._liwan_queue_agent_push()
        self.env.cr.postcommit.run()
        return [body['revision'] for body in sent]

    def test_revision_follows_write_date_and_increases_across_edits(self):
        self.tick_clock()
        self.ok('PUT', HOURS, SCHEDULE)
        hours = self.env['liwan.telephony.business.hours'].search([('company_id', '=', self.company.id)])
        first = self.pushed_revisions(hours)
        self.ok('PUT', HOURS, {**SCHEDULE, 'timezone': 'Europe/London'})
        hours.invalidate_recordset()
        second = self.pushed_revisions(hours)
        self.assertEqual(len(first), 1)
        self.assertEqual(second, [snapshot_revision(hours.write_date)])
        self.assertGreater(second[0], first[0])

    def test_recreated_hours_push_a_higher_revision_than_the_deleted_ones(self):
        self.tick_clock()
        self.ok('PUT', HOURS, SCHEDULE)
        hours = self.env['liwan.telephony.business.hours'].search([('company_id', '=', self.company.id)])
        old = self.pushed_revisions(hours)[0]
        hours.unlink()
        self.ok('PUT', HOURS, SCHEDULE)
        recreated = self.env['liwan.telephony.business.hours'].search([('company_id', '=', self.company.id)])
        self.assertGreater(self.pushed_revisions(recreated)[0], old)

    def test_agent_answer_for_a_newer_revision_it_did_not_apply_is_logged(self):
        self.ok('PUT', HOURS, SCHEDULE)
        hours = self.env['liwan.telephony.business.hours'].search([('company_id', '=', self.company.id)])
        sent_revision = snapshot_revision(hours.write_date)
        self.set_agent()
        for applied, revision, logged in (
            (False, sent_revision + 1, True), (False, sent_revision, False), (True, sent_revision, False),
        ):
            with self.subTest(applied=applied, revision=revision):
                self.patch_agent(lambda *_args, applied=applied, revision=revision: {'applied': applied, 'revision': revision, 'company_id': self.company.id})
                hours._liwan_queue_agent_push()
                if logged:
                    with self.assertLogs(AGENT_LOGGER, level='WARNING') as logs:
                        self.env.cr.postcommit.run()
                    self.assertIn(self.env.cr.dbname, logs.output[0])
                    self.assertIn(f'company {self.company.id}', logs.output[0])
                else:
                    with self.assertNoLogs(AGENT_LOGGER, level='WARNING'):
                        self.env.cr.postcommit.run()

    def test_dependencies_precede_opted_in_line(self):
        self.ok('PUT', HOURS, SCHEDULE)
        hours = self.env['liwan.telephony.business.hours'].search([('company_id', '=', self.company.id)])
        self.line.number_ids[0].follow_business_hours = True
        self.set_agent()
        sent = []
        self.patch_agent(lambda method, url, payload, headers: sent.append((url, json.loads(payload))) or {'applied': True, 'revision': 0})
        self.line._liwan_queue_agent_push()
        self.assertEqual(sent, [])
        self.env.cr.postcommit.run()
        self.assertTrue(sent[0][0].endswith('/extensions/1001'))
        self.assertEqual(sent[0][1]['company_id'], self.company.id)
        self.assertTrue(sent[1][0].endswith(f'/routing/hours/{self.company.id}'))
        self.assertEqual(sent[1][1]['revision'], snapshot_revision(hours.write_date))
        self.assertTrue(sent[2][0].endswith(f'/lines/{self.line.id}'))
        self.assertTrue(sent[2][1]['routes'][0]['follow_business_hours'])

    def test_customer_timezone_policy_and_company_default(self):
        for timezone in ('UTC', 'GMT', 'CET', 'US/Eastern', 'Asia/Riyadh'):
            with self.subTest(timezone=timezone):
                self.assertEqual(self.ok('PUT', HOURS, {**SCHEDULE, 'timezone': timezone})['timezone'], timezone)
                company_env = SimpleNamespace(company=SimpleNamespace(partner_id=SimpleNamespace(tz=timezone)))
                self.assertEqual(default_timezone(company_env), timezone)
        for timezone in ('Factory', 'localtime', 'posixrules', 'Nowhere/LooksValid', '../../etc/passwd'):
            with self.subTest(timezone=timezone):
                assert_refused(self, self.api('PUT', HOURS, json={**SCHEDULE, 'timezone': timezone}), 422, 'invalid', 'timezone')
                company_env = SimpleNamespace(company=SimpleNamespace(partner_id=SimpleNamespace(tz=timezone)))
                self.assertEqual(default_timezone(company_env), 'Asia/Riyadh')

    def test_mode_b_create_and_rotation_seed_owned_targets_before_credentials(self):
        self.ok('PUT', HOURS, SCHEDULE)
        self.set_agent()
        sent = []

        def provision(method, url, payload, headers):
            sent.append((url, json.loads(payload)))
            return {'device_username': 'gateway_owned', 'device_password': 'secret_once', 'sip_host': 'sip.test', 'sip_port': 5060}

        self.patch_agent(provision)
        created = self.ok('POST', '/api/v1/telephony/lines', {
            'name': 'Owned gateway', 'kind': 'mobile_gateway',
            'numbers': [{'number': '+966500000099', 'destination': {'type': 'extension', 'extensionId': self.extension.id}, 'followBusinessHours': True}],
        })
        self.assertEqual(created['provisioning']['deviceUsername'], 'gateway_owned')
        self.assertTrue(sent[0][0].endswith('/extensions/1001'))
        self.assertEqual(sent[0][1]['company_id'], self.company.id)
        self.assertTrue(sent[1][0].endswith(f"/lines/{created['id']}"))
        self.assertTrue(sent[1][1]['generate_credentials'])
        sent.clear()
        rotated = self.ok('POST', f"/api/v1/telephony/lines/{created['id']}/rotate-credentials")
        self.assertEqual(rotated['provisioning']['deviceUsername'], 'gateway_owned')
        self.assertTrue(sent[0][0].endswith('/extensions/1001'))
        self.assertEqual(sent[0][1]['company_id'], self.company.id)
        self.assertTrue(sent[1][0].endswith(f"/lines/{created['id']}"))
        self.assertTrue(sent[1][1]['generate_credentials'])

    def seed_followed_lines(self, closed):
        """A schedule with weekly windows and ``closed`` as its closed destination, followed by numbers of two lines."""
        self.ok('PUT', HOURS, {**SCHEDULE, 'closedDestination': closed})
        second = self.env['liwan.telephony.line'].create({
            'name': 'Second followed line', 'kind': 'sip_trunk', 'company_id': self.company.id,
            'number_ids': [(0, 0, {'number': '+966500000031', 'destination_type': 'extension', 'extension_id': self.extension.id})],
        })
        numbers = self.line.number_ids[0] | second.number_ids
        numbers.follow_business_hours = True
        return second, numbers

    def hours_record(self):
        return self.env['liwan.telephony.business.hours'].search([('company_id', '=', self.company.id)])

    def record_pushes(self):
        """The queued pushes in order, as (kind, id, stored follow flags at that moment); a request's own post-commit
        hooks never run in a test, so the push methods are replaced."""
        pushes = []
        self.patch(
            type(self.env['liwan.telephony.line']), '_liwan_queue_agent_push',
            lambda line: pushes.append(('line', line.id, line.number_ids.mapped('follow_business_hours'))),
        )
        self.patch(
            type(self.env['liwan.telephony.business.hours']), '_liwan_queue_agent_push',
            lambda hours: pushes.append(('hours', hours.id, hours.closed_type)),
        )
        return pushes

    def test_disable_with_ivr_off_clears_flags_and_destination_and_pushes_the_stored_followed_lines(self):
        second, numbers = self.seed_followed_lines({'type': 'extension', 'extensionId': self.extension.id})
        set_feature(self, 'telephony.ivr', False)
        pushes = self.record_pushes()
        answer = self.ok('POST', f'{HOURS}/disable')
        self.assertIsNone(answer['closedDestination'])
        self.assertEqual(answer['weekly'], SCHEDULE['weekly'])
        self.assertEqual(self.ok('GET', HOURS), answer)
        numbers.invalidate_recordset()
        self.assertFalse(any(numbers.mapped('follow_business_hours')))
        self.assertFalse(self.hours_record().closed_type)
        self.assertEqual(
            pushes,
            [('line', self.line.id, [False, False]), ('line', second.id, [False]), ('hours', self.hours_record().id, False)],
        )

    def test_disable_with_ivr_off_sends_the_line_with_false_and_the_hours_without_a_closed_destination(self):
        """Nothing is patched here: the requests the agent receives after the commit are the proof."""
        self.seed_followed_lines({'type': 'hangup'})
        set_feature(self, 'telephony.ivr', False)
        self.set_agent()
        sent = []
        self.patch_agent(lambda method, url, payload, headers: sent.append(
            (method, url, json.loads(payload) if payload else None),
        ) or {'applied': True, 'revision': 0})
        self.env.cr.postcommit.run()
        sent.clear()
        self.hours_record()._liwan_turn_off()
        self.assertEqual(sent, [])
        self.env.cr.postcommit.run()
        line_put = next(body for method, url, body in sent if method == 'PUT' and url.endswith(f'/lines/{self.line.id}'))
        self.assertEqual(
            line_put['routes'],
            [{'did': LINE_NUMBERS[0], 'target_type': 'extension', 'target': '1001', 'follow_business_hours': False}],
        )
        hours_put = next(body for method, url, body in sent if method == 'PUT' and url.endswith(f'/routing/hours/{self.company.id}'))
        self.assertIsNone(hours_put['closed_destination'])

    def test_disable_with_ivr_on_pushes_the_followed_lines_before_the_hours(self):
        second, _numbers = self.seed_followed_lines({'type': 'hangup'})
        pushes = self.record_pushes()
        self.ok('POST', f'{HOURS}/disable')
        self.assertEqual(
            pushes,
            [('line', self.line.id, [False, False]), ('line', second.id, [False]), ('hours', self.hours_record().id, False)],
        )

    def test_former_closed_targets_can_be_archived_and_deleted_after_disable(self):
        queue_body = {'type': 'queue', 'queueId': self.queue.id}
        self.seed_followed_lines(queue_body)
        set_feature(self, 'telephony.ivr', False)
        self.ok('POST', f'{HOURS}/disable')
        self.ok('DELETE', f'/api/v1/telephony/queues/{self.queue.id}')
        set_feature(self, 'telephony.ivr')
        self.ok('PUT', HOURS, {**SCHEDULE, 'closedDestination': {'type': 'extension', 'extensionId': self.extension.id}})
        set_feature(self, 'telephony.ivr', False)
        self.ok('POST', f'{HOURS}/disable')
        self.ok('PATCH', f'/api/v1/telephony/extensions/{self.extension.id}', {'active': False})

    def test_disable_is_idempotent_and_writes_nothing_without_a_schedule(self):
        pushes = self.record_pushes()
        answer = self.ok('POST', f'{HOURS}/disable')
        self.assertEqual(answer, self.ok('GET', HOURS))
        self.assertIsNone(answer['closedDestination'])
        self.assertFalse(self.hours_record())
        self.assertEqual(pushes, [])
        self.ok('PUT', HOURS, SCHEDULE)
        first = self.ok('POST', f'{HOURS}/disable')
        self.assertEqual(self.ok('POST', f'{HOURS}/disable'), first)

    def test_disable_permission_feature_body_and_company_scope(self):
        branch = self.env['res.company'].create({'name': 'Disable other company'})
        other_line = self.env['liwan.telephony.line'].create({
            'name': 'Other followed line', 'kind': 'sip_trunk', 'company_id': branch.id,
            'number_ids': [(0, 0, {'number': '+966500000041', 'follow_business_hours': False})],
        })
        other_hours = self.env['liwan.telephony.business.hours'].create({'company_id': branch.id, 'closed_type': 'hangup'})
        other_line.number_ids.follow_business_hours = True
        self.ok('PUT', HOURS, SCHEDULE)
        assert_refused(self, self.api('POST', f'{HOURS}/disable', json={'closedDestination': None}), 422, 'invalid', 'closedDestination')
        self.ok('POST', f'{HOURS}/disable')
        other_hours.invalidate_recordset()
        other_line.number_ids.invalidate_recordset()
        self.assertEqual(other_hours.closed_type, 'hangup')
        self.assertTrue(other_line.number_ids.follow_business_hours)
        set_feature(self, 'telephony.enabled', False)
        assert_refused(self, self.api('POST', f'{HOURS}/disable'), 403, 'feature_not_included')
        set_feature(self, 'telephony.enabled')
        self.sign_in(self.phone_user, PHONE_USER_PASSWORD)
        assert_refused(self, self.api('POST', f'{HOURS}/disable'), 403, 'forbidden')
