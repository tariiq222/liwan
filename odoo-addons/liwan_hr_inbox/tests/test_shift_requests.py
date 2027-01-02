# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A change of an agent's working time, asked of HR from the inbox, and the outcome its requester reads there."""
from datetime import date

from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import AGENTS, BODY, REQUEST, REQUEST_KEYS, HrInboxCase
from odoo.addons.liwan_hr.tests.common import live_support_user, make_archivable

NOTIFICATIONS = '/api/v1/notifications'
HR_ASKED = 'hr.shift_change_requested'
HR_DECIDED = 'hr.shift_request_decided'
INBOX_DECIDED = 'inbox.shift_request_decided'
OUTCOME_KEYS = {'id', 'kind', 'request_id', 'user_id', 'title', 'outcome', 'reason', 'created_at', 'is_read'}


@tagged('post_install', '-at_install', 'liwan')
class TestHrInboxShiftRequests(HrInboxCase):

    def messages(self, kind, requests):
        return self.env['mail.message'].search([
            ('liwan_notification_kind', '=', kind), ('model', '=', REQUEST), ('res_id', 'in', requests.ids),
        ])

    def rows(self, kind):
        response = self.get(NOTIFICATIONS)
        self.assertEqual(response.status_code, 200, response.text)
        return [row for row in response.json()['items'] if row['kind'] == kind]

    def assertPending(self, request):
        self.env.invalidate_all()
        self.assertEqual(request.state, 'pending')

    def test_a_request_reaches_hr_as_pending(self):
        self.login(self.requester)
        response = self.ask({**BODY, 'note': '  Evenings only, please '})
        self.assertEqual(response.status_code, 201, response.text)
        body = response.json()
        self.assertEqual(set(body), REQUEST_KEYS)
        self.assertEqual({key: body[key] for key in BODY}, BODY)
        self.assertEqual((body['state'], body['rejection_reason'], body['can_withdraw']), ('pending', None, True))
        request = self.env[REQUEST].browse(body['id'])
        self.assertEqual(
            (request.state, request.company_id, request.employee_id, request.requested_by_id, request.date_start, request.date_end),
            ('pending', self.company, self.worker, self.requester, date(2030, 3, 3), date(2030, 3, 28)),
        )
        self.assertEqual(self.source()['request'], body)
        self.assertIn(self.hr_manager.partner_id, self.messages(HR_ASKED, request).notified_partner_ids)
        self.login(self.hr_manager)
        self.assertEqual([row['title'] for row in self.rows(HR_ASKED)], [self.worker.name])

    def test_a_request_body_is_checked(self):
        self.login(self.requester)
        for body, field in (
            ({**BODY, 'date_end': '2030-03-02'}, 'date_end'), ({**BODY, 'date_end': None}, 'date_end'),
            ({**BODY, 'date_start': None}, 'date_start'), ({**BODY, 'date_start': '3 March'}, 'date_start'),
            ({**BODY, 'date_start': '0001-01-01'}, 'date_start'), ({**BODY, 'date_end': '9999-12-31'}, 'date_end'),
            ({**BODY, 'note': '   '}, 'note'), ({**BODY, 'note': 'x' * 1001}, 'note'), ({**BODY, 'note': 5}, 'note'),
            ({**BODY, 'schedule_id': self.schedule.id}, 'schedule_id'),
            ({'date_start': BODY['date_start']}, 'note'), ({'note': BODY['note']}, 'date_start'),
        ):
            with self.subTest(body=body):
                response = self.ask(body)
                self.assertError(response, 422, 'invalid')
                self.assertEqual(response.json()['field'], field)
        self.assertFalse(self.env[REQUEST].search([('employee_id', '=', self.worker.id)]))
        opened = self.ask({'date_start': BODY['date_start'], 'note': f' {"x" * 1000} '})
        self.assertEqual((opened.status_code, opened.json()['date_end']), (201, None), opened.text)

    def test_only_a_settings_manager_raises_and_reads_their_own(self):
        request = self.asked()
        self.login(self.agent2)
        for response in (self.ask(), self.withdraw(request), self.get(f'/api/v1/inbox/agents/{self.agent.id}/shift-source')):
            self.assertError(response, 403, 'forbidden')
        self.login(self.manager)
        self.assertIsNone(self.source()['request'])
        with self.assertRaises(AccessError):
            request.with_user(self.manager).read(['note'])
        colleague = self.env['hr.employee'].create({'name': 'Colleague', 'company_id': self.company.id})
        with self.assertRaises(AccessError):
            self.env[REQUEST].with_user(self.manager).create({
                'employee_id': colleague.id, 'requested_by_id': self.requester.id, 'date_start': '2030-05-01', 'note': 'Forged',
            })

    def test_a_second_request_waits_for_the_first(self):
        waiting = self.asked()
        for state, close in (
            ('applied', self.apply), ('rejected', self.reject),
            ('withdrawn', lambda request: self.assertEqual(self.withdraw(request).status_code, 200)),
        ):
            with self.subTest(state=state):
                for user in (self.requester, self.manager):
                    self.login(user)
                    with mute_logger('odoo.sql_db'):
                        self.assertError(self.ask(), 409, 'shift_request_pending')
                self.assertEqual(
                    self.env[REQUEST].search([('employee_id', '=', self.worker.id), ('state', '=', 'pending')]), waiting,
                )
                self.login(self.requester)
                close(waiting)
                self.env.invalidate_all()
                self.assertEqual(waiting.state, state)
                waiting = self.asked()

    def test_the_requester_withdraws_from_the_inbox(self):
        request = self.asked()
        refused = self.withdraw(request, body={'reason': 'changed my mind'})
        self.assertError(refused, 422, 'invalid')
        self.assertEqual(refused.json()['field'], 'reason')
        self.assertPending(request)
        response = self.withdraw(request)
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual((set(body), body['state'], body['can_withdraw']), (REQUEST_KEYS, 'withdrawn', False))
        self.assertEqual(self.source()['request'], body)
        decided = self.asked()
        self.reject(decided)
        self.login(self.requester)
        self.assertError(self.withdraw(decided), 409, 'shift_request_decided')

    def test_nobody_else_withdraws(self):
        request = self.asked()
        reader = self.keys_user(
            'inbox_and_shifts_reader', 'inbox.settings.manage', 'hr.shifts.read', 'hr.employees.read',
        )
        self.login(self.manager)
        self.assertError(self.withdraw(request), 404, 'not_found')
        self.assertPending(request)
        self.login(reader)
        self.assertError(self.withdraw(request), 404, 'not_found')
        self.assertPending(request)
        self.login(self.requester)
        self.assertIsNone(self.source(self.agent2)['request'])
        self.assertError(self.withdraw(request, user=self.agent2), 404, 'not_found')
        self.assertError(self.api('POST', f'{AGENTS}/{self.agent.id}/shift-requests/0/withdraw', {}), 404, 'not_found')
        self.assertPending(request)

    def test_the_requester_reaches_their_request_after_the_employee_is_archived(self):
        request = self.asked()
        make_archivable(self.env, self.worker).active = False
        self.assertTrue(self.assertUnowned(request)['can_withdraw'])
        self.assertError(self.ask(), 422, 'agent_not_employee')
        self.login(self.manager)
        self.assertEqual(self.source(), {'managed_by': 'inbox', 'week': [], 'request': None, 'can_request': False})
        self.assertError(self.withdraw(request), 404, 'not_found')
        self.assertPending(request)
        self.login(self.requester)
        response = self.withdraw(request)
        self.assertEqual((response.status_code, response.json()['state']), (200, 'withdrawn'), response.text)
        self.assertEqual(self.assertUnowned(request), response.json())

    def test_the_requester_reaches_their_request_after_the_person_stops_replying(self):
        request = self.asked()
        self.env['liwan.access.service']._liwan_replace_assignments(self.agent, [{
            'role_id': self.keys_role('inbox_reads_only', 'inbox.conversations.read').id, 'company_id': self.company.id,
        }])
        self.assertTrue(self.assertUnowned(request)['can_withdraw'])
        self.assertError(self.ask(), 404, 'not_found')
        self.login(self.manager)
        self.assertError(self.get(f'{AGENTS}/{self.agent.id}/shift-source'), 404, 'not_found')
        self.assertError(self.withdraw(request), 404, 'not_found')
        self.assertPending(request)
        make_archivable(self.env, self.worker).active = False
        self.login(self.requester)
        self.assertUnowned(request)
        response = self.withdraw(request)
        self.assertEqual((response.status_code, response.json()['state']), (200, 'withdrawn'), response.text)

    def test_the_outcome_of_a_requester_without_hr_rights_is_an_inbox_row(self):
        applied = self.asked()
        self.apply(applied)
        rejected = self.asked()
        self.reject(rejected)
        self.login(self.requester)
        rows = {row['request_id']: row for row in self.rows(INBOX_DECIDED)}
        self.assertEqual(set(rows), {applied.id, rejected.id})
        for request, outcome, reason in ((applied, 'applied', None), (rejected, 'rejected', 'Not enough cover')):
            row = rows[request.id]
            self.assertEqual(set(row), OUTCOME_KEYS)
            self.assertEqual(
                (row['user_id'], row['title'], row['outcome'], row['reason'], row['is_read']),
                (self.agent.id, self.worker.name, outcome, reason, False),
            )
        self.assertFalse(self.messages(HR_DECIDED, applied | rejected))
        read = self.api('POST', f"{NOTIFICATIONS}/{rows[applied.id]['id']}/read")
        self.assertEqual((read.status_code, read.json()), (200, {'updated': 1}))

    def test_a_requester_with_hr_read_keeps_the_hr_row(self):
        reader = self.keys_user(
            'inbox_and_shifts_reader', 'inbox.settings.manage', 'hr.shifts.read', 'hr.employees.read',
        )
        request = self.asked(reader)
        self.reject(request)
        self.login(reader)
        self.assertEqual([row['request_id'] for row in self.rows(HR_DECIDED)], [request.id])
        self.assertFalse(self.messages(INBOX_DECIDED, request))

    def test_the_inbox_outcome_row_follows_its_features(self):
        request = self.asked()
        self.reject(request)
        self.login(self.requester)
        self.assertEqual(len(self.rows(INBOX_DECIDED)), 1)
        for key in ('hr.shifts', 'inbox.team'):
            with self.subTest(off=key):
                self.switch(key, False)
                self.assertEqual(self.rows(INBOX_DECIDED), [])
                self.open_all()
        # A row that names someone else's request is shown to nobody but that request's requester.
        self.env['liwan.notify.service']._liwan_deliver(REQUEST, request.id, INBOX_DECIDED, self.manager.partner_id, 'Decided')
        self.login(self.manager)
        self.assertEqual(self.rows(INBOX_DECIDED), [])

    def test_vendor_support_reads_the_week_and_raises_nothing(self):
        support = live_support_user(self.env, 'inbox_shift_support')
        self.authenticate(support.login, f'{support.login}_pass_123')
        source = self.source()
        self.assertEqual(
            (source['managed_by'], len(source['week']), source['request'], source['can_request']), ('hr', 7, None, False),
        )
        self.assertError(self.ask(), 403, 'support_cannot_decide')
        self.assertFalse(self.env[REQUEST].search([('employee_id', '=', self.worker.id)]))
        self.assertPending(self.asked())

    def test_shift_requests_are_read_per_company(self):
        other = self.env['res.company'].create({'name': 'Second employer'})
        reader = self.keys_user('shifts_reader_here', 'hr.shifts.read', 'hr.employees.read')
        reader.company_ids = [Command.link(other.id)]
        self.env['liwan.access.assignment'].create({
            'user_id': reader.id, 'company_id': other.id,
            'role_id': self.keys_role('settings_manager_there', 'inbox.settings.manage', company=other).id,
        })

        def raised(company, requester):
            employee = self.env['hr.employee'].create({'name': 'Somebody', 'company_id': company.id})
            return self.env[REQUEST].create({
                'company_id': company.id, 'employee_id': employee.id, 'requested_by_id': requester.id,
                'date_start': '2030-03-03', 'note': 'Please',
            })

        here, foreign, own = raised(self.company, self.requester), raised(other, self.requester), raised(other, reader)
        requests = self.env[REQUEST].with_user(reader)
        self.assertEqual(requests.with_company(self.company).search([]), here)
        self.assertEqual(requests.with_company(other).search([]), own)
        self.assertFalse(foreign.with_user(reader).with_company(other).has_access('read'))
        for request, kind in ((foreign, HR_ASKED), (foreign, HR_DECIDED), (own, HR_DECIDED)):
            self.env['liwan.notify.service']._liwan_deliver(REQUEST, request.id, kind, reader.partner_id, 'A row')
        reader.company_id = other
        self.login(reader)
        self.assertEqual(self.rows(HR_ASKED), [])
        self.assertEqual([row['request_id'] for row in self.rows(HR_DECIDED)], [own.id])
