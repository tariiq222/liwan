# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch

from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import new_test_user, tagged

from .common import (
    MANAGER_PASSWORD,
    PHONE_USER_PASSWORD,
    LiwanTelephonyCase,
    set_feature,
)
from .test_telephony_calls import assert_refused
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_telephony.models.feature_registry import (
    EVENTS_FEATURE,
    QUEUES_FEATURE,
)

ROUTE = '/api/v1/telephony/report-schedules'


@tagged('post_install', '-at_install', 'liwan')
class TestReportSchedules(LiwanTelephonyCase):
    def setUp(self):
        super().setUp()
        for key in (EVENTS_FEATURE, QUEUES_FEATURE):
            set_feature(self, key)
        self.manager.email = 'supervisor@example.test'
        self.reader = new_test_user(self.env, login='queue_report_reader', name='Queue reader', email='reader@example.test', groups='liwan_core.group_employee')
        permissions = self.env['liwan.access.permission'].search([('key', 'in', ['telephony.use', 'telephony.supervise'])])
        self.role = self.env['liwan.access.role'].create({'key': 'queue_report_reader_role', 'name_ar': 'قارئ التقارير', 'name_en': 'Report reader', 'type': 'custom', 'permission_ids': [Command.set(permissions.ids)]})
        self.env['liwan.access.service']._liwan_replace_assignments(self.reader, [{'role_id': self.role.id, 'company_id': self.company.id}])
        self.queue = self.env['liwan.telephony.queue'].create({'name': 'Support', 'number': '7101'})
        self.sign_in(self.manager, MANAGER_PASSWORD)
        self.payload = {'name': 'Daily', 'frequency': 'daily', 'time': '08:00', 'timezone': 'Asia/Riyadh', 'queueId': self.queue.id, 'recipientIds': [self.reader.id], 'active': True}
        self.startPatcher(patch.object(type(self.env['mail.mail']), 'send_after_commit', autospec=True))
        self.startPatcher(patch.object(type(self.env['liwan.mail.send']), '_liwan_sender', return_value='reports@liwanos.example'))
        self.startPatcher(patch.object(type(self.env['liwan.mail.domain']), '_liwan_provider_configured', return_value=False))

    def schedule(self, **values):
        return self.env['liwan.telephony.report.schedule'].with_user(self.manager).create({
            'name': 'Daily', 'frequency': 'daily', 'time': '08:00', 'timezone': 'Asia/Riyadh',
            'queue_id': self.queue.id, 'recipient_ids': [Command.set([self.reader.id])], 'active': True, **values,
        })

    def queued(self):
        schedule = self.schedule()
        due = datetime(2026, 11, 26, 5)
        schedule.with_env(self.env).write({'next_run_at': due})
        self.env['liwan.telephony.report.schedule']._liwan_process_due(now=due)
        attempt = self.env['liwan.telephony.report.attempt'].search([('schedule_id', '=', schedule.id)])
        self.assertEqual(len(attempt), 1)
        self.assertTrue(attempt.mail_id)
        return schedule, attempt, attempt.mail_id

    def transport(self, mail, failure=None):
        server = type(self.env['ir.mail_server'])
        session = SimpleNamespace(from_filter=False, smtp_from=False, quit=lambda: None)
        with patch.object(server, '_connect__', return_value=session, side_effect=failure), patch.object(server, '_disable_send', return_value=False), patch.object(server, 'send_email', return_value='mock-id') as smtp:
            mail.send()
        return smtp

    def test_api_only_lists_authorized_internal_recipients_and_full_owner_records(self):
        recipients = self.api('GET', ROUTE + '/recipients').json()
        self.assertIn(self.reader.id, [user['id'] for user in recipients['items']])
        self.assertNotIn(self.phone_user.id, [user['id'] for user in recipients['items']])
        self.assertTrue(all(set(user) == {'id', 'name'} for user in recipients['items']))
        response = self.api('POST', ROUTE, self.payload)
        self.assertEqual(response.status_code, 200, response.text)
        row = response.json()
        self.assertEqual(row['recipients'], [{'id': self.reader.id, 'name': self.reader.name}])
        self.assertEqual(row['lastStatus'], 'never')
        self.assertTrue(row['nextRunAt'])
        listed = self.api('GET', ROUTE).json()
        self.assertEqual(listed['total'], 1)
        self.assertEqual(listed['items'][0]['id'], row['id'])
        updated = self.api('PATCH', f"{ROUTE}/{row['id']}", {**self.payload, 'active': False})
        self.assertEqual(updated.status_code, 200, updated.text)
        self.assertIsNone(updated.json()['nextRunAt'])
        # Keep a second record for the owner-isolation assertion while recording DELETE's real shape.
        disposable = self.api('POST', ROUTE, {**self.payload, 'name': 'Disposable'}).json()
        deleted = self.api('DELETE', f"{ROUTE}/{disposable['id']}")
        self.assertEqual(deleted.json(), {'id': disposable['id'], 'deleted': True})
        for payload, field in (({**self.payload, 'recipientIds': [self.phone_user.id]}, 'recipientIds'), ({**self.payload, 'recipientIds': [self.reader.id, self.reader.id]}, 'recipientIds'), ({**self.payload, 'email': 'outside@example.test'}, 'email'), ({**self.payload, 'time': '24:00'}, 'time')):
            assert_refused(self, self.api('POST', ROUTE, payload), 422, 'invalid', field)
        self.sign_in(self.phone_user, PHONE_USER_PASSWORD)
        assert_refused(self, self.api('GET', ROUTE), 403, 'forbidden')
        with self.assertRaises(AccessError):
            self.env['liwan.telephony.report.schedule'].with_user(self.reader).browse(row['id']).read(['name'])

    def test_queue_run_is_idempotent_and_render_uses_recipient_call_rules(self):
        self.env['liwan.telephony.call'].create({'linkedid': 'schedule-own', 'direction': 'in', 'state': 'ended', 'queue_id': self.queue.id, 'user_id': self.reader.id, 'started_at': '2026-11-25 09:00:00', 'ended_at': '2026-11-25 09:01:00'})
        self.env['liwan.telephony.call'].create({'linkedid': 'schedule-other', 'direction': 'in', 'state': 'ended', 'queue_id': self.queue.id, 'user_id': self.manager.id, 'started_at': '2026-11-25 09:00:00', 'ended_at': '2026-11-25 09:01:00'})
        schedule, attempt, mail = self.queued()
        self.env['liwan.telephony.report.schedule']._liwan_process_due(now=datetime(2026, 11, 26, 5))
        self.assertEqual(self.env['liwan.telephony.report.attempt'].search_count([('schedule_id', '=', schedule.id)]), 1)
        self.assertTrue(mail._liwan_prepare_report())
        self.assertIn('Total: 1', str(mail.body_html))
        self.assertIn('timeZone=Asia%2FRiyadh', str(mail.body_html))
        self.assertIn(f'companyId={self.company.id}', str(mail.body_html))
        for secret in ('schedule-own', 'schedule-other', self.partner.phone, '/recording', self.manager.name):
            self.assertNotIn(secret, str(mail.body_html))
        self.assertEqual((attempt.period_from.isoformat(), attempt.period_to.isoformat()), ('2026-11-25', '2026-11-25'))
        self.assertGreater(schedule.next_run_at, datetime(2026, 11, 26, 5))

    def test_actual_send_and_stock_retry_recheck_revoked_permissions(self):
        _schedule, _attempt, mail = self.queued()
        self.transport(mail, failure=OSError('mock transport down')).assert_not_called()
        self.assertEqual(mail.state, 'exception')
        self.env['liwan.access.service']._liwan_replace_assignments(self.reader, [])
        self.env['mail.mail']._liwan_retry_failed()
        self.assertEqual(mail.state, 'outgoing')
        self.transport(mail).assert_not_called()
        self.assertEqual(mail.state, 'cancel')
        self.assertFalse(mail.body_html)

    def test_changed_email_extra_recipient_and_edit_invalidate_queued_attempt(self):
        schedule, _attempt, mail = self.queued()
        self.reader.email = 'changed@example.test'
        self.transport(mail).assert_not_called()
        self.assertEqual(mail.state, 'cancel')
        schedule, _attempt, mail = self.queued()
        mail.email_cc = 'outside@example.test'
        self.transport(mail).assert_not_called()
        self.assertEqual(mail.state, 'cancel')
        schedule, _attempt, mail = self.queued()
        schedule.write({'time': '09:00'})
        self.transport(mail).assert_not_called()
        self.assertEqual(mail.state, 'cancel')

    def test_feature_withdrawal_and_owner_archive_cancel_at_actual_dispatch(self):
        _schedule, _attempt, mail = self.queued()
        set_feature(self, QUEUES_FEATURE, False)
        self.transport(mail).assert_not_called()
        self.assertEqual(mail.state, 'cancel')
        set_feature(self, QUEUES_FEATURE)
        _schedule, _attempt, mail = self.queued()
        self.manager.active = False
        self.transport(mail).assert_not_called()
        self.assertEqual(mail.state, 'cancel')

    def test_partial_recipients_and_company_fences_are_checked_at_queue_time(self):
        schedule = self.schedule(recipient_ids=[Command.set([self.reader.id, self.manager.id])])
        self.reader.active = False
        schedule.with_env(self.env).write({'next_run_at': datetime(2026, 11, 26, 5)})
        self.env['liwan.telephony.report.schedule']._liwan_process_due(now=datetime(2026, 11, 26, 5))
        self.assertEqual(schedule.last_status, 'partial')
        attempts = self.env['liwan.telephony.report.attempt'].search([('schedule_id', '=', schedule.id)])
        self.assertEqual(attempts.recipient_id, self.manager)
        foreign = self.env['res.company'].create({'name': 'Foreign report company'})
        foreign_queue = self.env['liwan.telephony.queue'].with_company(foreign).create({'name': 'Foreign', 'number': '7102'})
        assert_refused(self, self.api('POST', ROUTE, {**self.payload, 'queueId': foreign_queue.id}), 422, 'invalid', 'queueId')
        self.assertFalse(self.env['liwan.telephony.report.service']._liwan_recipient_allowed(self.manager, foreign))

    def test_lock_contention_defers_and_a_deleted_attempt_never_dispatches(self):
        _schedule, attempt, mail = self.queued()
        model = type(self.env['liwan.telephony.report.schedule'])
        with patch.object(model, 'try_lock_for_update', lambda rows: rows.browse()):
            self.transport(mail).assert_not_called()
        self.assertEqual(mail.state, 'outgoing')
        attempt.unlink()
        self.transport(mail).assert_not_called()
        self.assertEqual(mail.state, 'cancel')

    def test_successful_dispatch_scrubs_summary_and_does_not_interfere_with_other_mail(self):
        _schedule, _attempt, mail = self.queued()
        self.transport(mail).assert_called_once()
        self.assertEqual(mail.state, 'sent')
        self.assertFalse(mail.body_html)
        other = self.env['liwan.mail.send']._liwan_send('res.users', self.manager.id, 'other.test', ['other@example.test'], 'Other mail', '<p>Other body</p>')
        self.transport(other).assert_called_once()
        self.assertEqual(other.state, 'sent')

    def test_read_only_tenant_cannot_dispatch_a_previously_queued_report(self):
        _schedule, _attempt, mail = self.queued()
        with patch.object(type(self.env['liwan.entitlement.service']), '_liwan_effective_state', return_value='payment_suspended'):
            self.transport(mail).assert_not_called()
        self.assertEqual(mail.state, 'cancel')

    def test_unchanged_full_body_can_pause_after_recipient_access_is_withdrawn(self):
        schedule, _attempt, mail = self.queued()
        revision = schedule.revision
        self.env['liwan.access.service']._liwan_replace_assignments(self.reader, [])
        for changes in ({'name': 'Changed'}, {'recipientIds': [self.phone_user.id]}, {'queueId': None}):
            assert_refused(self, self.api('PATCH', f'{ROUTE}/{schedule.id}', {**self.payload, **changes, 'active': False}), 422, 'invalid', 'recipientIds')
        paused = self.api('PATCH', f'{ROUTE}/{schedule.id}', {**self.payload, 'active': False})
        self.assertEqual(paused.status_code, 200, paused.text)
        self.assertFalse(paused.json()['active'])
        self.assertIsNone(paused.json()['nextRunAt'])
        self.assertEqual(schedule.revision, revision + 1)
        self.transport(mail).assert_not_called()
        self.assertEqual(mail.state, 'cancel')
        assert_refused(self, self.api('PATCH', f'{ROUTE}/{schedule.id}', self.payload), 422, 'invalid', 'recipientIds')
        with self.assertRaises(ApiError), self.env.cr.savepoint():
            schedule.write({'active': True})
        self.assertFalse(schedule.active)

    def test_unchanged_pause_keeps_archived_recipients_but_never_reactivates_them(self):
        schedule = self.schedule()
        self.reader.active = False
        paused = self.api('PATCH', f'{ROUTE}/{schedule.id}', {**self.payload, 'active': False})
        self.assertEqual(paused.status_code, 200, paused.text)
        self.assertEqual(paused.json()['recipients'], [{'id': self.reader.id, 'name': self.reader.name}])
        assert_refused(self, self.api('PATCH', f'{ROUTE}/{schedule.id}', self.payload), 422, 'invalid', 'recipientIds')
        with self.assertRaises(ApiError), self.env.cr.savepoint():
            schedule.write({'active': True})
        self.assertFalse(schedule.active)

    def test_unchanged_pause_keeps_archived_queue_but_edits_and_activation_stay_strict(self):
        schedule = self.schedule()
        self.queue.active = False
        assert_refused(self, self.api('PATCH', f'{ROUTE}/{schedule.id}', {**self.payload, 'name': 'Changed', 'active': False}), 422, 'invalid', 'queueId')
        paused = self.api('PATCH', f'{ROUTE}/{schedule.id}', {**self.payload, 'active': False})
        self.assertEqual(paused.status_code, 200, paused.text)
        self.assertEqual(paused.json()['queue']['id'], self.queue.id)
        assert_refused(self, self.api('PATCH', f'{ROUTE}/{schedule.id}', self.payload), 422, 'invalid', 'queueId')
        with self.assertRaises(ApiError), self.env.cr.savepoint():
            schedule.write({'active': True})
        self.assertFalse(schedule.active)
