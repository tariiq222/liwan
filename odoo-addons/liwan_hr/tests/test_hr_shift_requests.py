# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import date
from unittest.mock import patch

from psycopg2.errors import CheckViolation

from odoo.exceptions import ConcurrencyError, LockError, ValidationError
from odoo.fields import Command
from odoo.tests import new_test_user, tagged
from odoo.tools import mute_logger

from .common import LiwanHrCase, live_support_user, make_archivable, set_hr_feature
from odoo.addons.liwan_api.tests.common import SWITCH

REQUEST = 'liwan.hr.shift.request'
KIND = 'hr.shift_change_requested'
DECIDED_KIND = 'hr.shift_request_decided'
ROUTE = '/api/v1/hr/shifts/requests'
START = date(2026, 11, 2)
END = date(2026, 11, 30)
MONDAY_ONLY = {'dayofweek': '0', 'day_period': 'morning', 'hour_from': 8, 'hour_to': 12, 'week_type': False}
REQUEST_KEYS = {
    'id', 'employee', 'requested_by', 'date_start', 'date_end', 'note', 'state', 'rejection_reason', 'decided_by',
    'decided_at', 'assignment_id', 'can_withdraw', 'created_at',
}


@tagged('post_install', '-at_install', 'liwan')
class TestHrShiftRequests(LiwanHrCase):
    """A shift change is asked for once, and the company's shift managers apply or reject it."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.manager = cls._manager('hr_request_mgr', 'Request Manager')
        cls.second_manager = cls._manager('hr_request_mgr2', 'Second Manager')
        cls.requester = new_test_user(
            cls.env, login='hr_request_asker', password='hr_request_asker_pass_123',
            name='Request Asker', groups='liwan_core.group_employee',
        )
        cls.worker = cls.env['hr.employee'].create({'name': 'Request Worker', 'company_id': cls.company.id})
        cls.schedule = cls.env['resource.calendar'].create({
            'name': 'Requested Shift', 'company_id': cls.company.id, 'tz': 'UTC',
            'attendance_ids': [(0, 0, {'name': 'Requested Shift', **MONDAY_ONLY})],
        })
        cls.other_company = cls.env['res.company'].create({'name': 'Request Other Company'})
        cls.other_employee = cls.env['hr.employee'].create({
            'name': 'Request Other Employee', 'company_id': cls.other_company.id,
        })

    @classmethod
    def _manager(cls, login, name):
        user = new_test_user(
            cls.env, login=login, password=f'{login}_pass_123', name=name, groups='liwan_core.group_employee',
        )
        cls.env['liwan.access.service']._liwan_replace_assignments(user, [{
            'role_id': cls.env.ref('liwan_hr.role_hr_manager').id,
            'company_id': cls.company.id,
        }])
        return user

    def _reader(self):
        """A user who reads the shifts and manages none."""
        user = new_test_user(
            self.env, login='hr_request_reader', password='hr_request_reader_pass_123', name='Request Reader',
            groups='liwan_core.group_employee',
        )
        role = self.env['liwan.access.role'].create({
            'key': 'hr_request_reader', 'name_ar': 'hr_request_reader', 'name_en': 'hr_request_reader',
            'type': 'custom', 'assignable': True,
            'permission_ids': [Command.set(self.env['liwan.access.permission'].search([
                ('key', 'in', ('hr.shifts.read', 'hr.employees.read')),
            ]).ids)],
        })
        self.env['liwan.access.service']._liwan_replace_assignments(user, [{
            'role_id': role.id, 'company_id': self.company.id,
        }])
        return user

    def _homed_elsewhere(self, user):
        """``user`` with another home company, still a member of this one: the manager's own rules hide the account."""
        user.write({
            'company_id': self.other_company.id, 'company_ids': [Command.set((self.company | self.other_company).ids)],
        })
        self.assertFalse(user.with_user(self.manager).with_company(self.company).has_access('read'))
        return user

    def _login(self, user):
        self.authenticate(user.login, f'{user.login}_pass_123')

    def _submit(self, employee=None, user=None, company=None, date_end=END):
        """A pending request. No group creates one yet, so the requester's environment is elevated."""
        requests = self.env[REQUEST].with_user(user or self.requester).sudo().with_company(company or self.company)
        request = requests._liwan_submit((employee or self.worker).id, START, date_end, 'Mornings only, please')
        return request.with_env(self.env)

    def _apply(self, request, schedule=None):
        return self.api('POST', f'{ROUTE}/{request.id}/apply', {'schedule_id': (schedule or self.schedule).id})

    def _reject(self, request, body=None):
        return self.api('POST', f'{ROUTE}/{request.id}/reject', {'reason': 'Not enough cover'} if body is None else body)

    def _withdraw(self, request, body=None):
        return self.api('POST', f'{ROUTE}/{request.id}/withdraw', body or {})

    def _outcome_messages(self, request):
        return self.env['mail.message'].search([
            ('liwan_notification_kind', '=', DECIDED_KIND), ('model', '=', REQUEST), ('res_id', 'in', request.ids),
        ])

    def _outcome_rows(self):
        response = self.api('GET', '/api/v1/notifications')
        self.assertEqual(response.status_code, 200, response.text)
        return [row for row in response.json()['items'] if row['kind'] == DECIDED_KIND]

    def _planning(self, employee=None):
        rows = self.env['hr.employee.calendar'].search([('employee_id', '=', (employee or self.worker).id)], order='id')
        return [(row.id, row.calendar_id.id, row.date_start, row.date_end) for row in rows]

    def assert_refused(self, response, status, code, field=None):
        body = response.json()
        self.assertEqual((response.status_code, body['code'], body.get('field')), (status, code, field), response.text)

    def assert_pending(self, request):
        self.env.invalidate_all()
        self.assertEqual(request.state, 'pending')
        self.assertFalse(request.decided_by_id or request.decided_at or request.assignment_id)

    def test_mine_lists_only_the_callers_own_requests(self):
        colleague = self._submit()
        reader = self._reader()
        self._login(reader)
        self.assertEqual(self.api('GET', f'{ROUTE}?mine=true').json(), {'items': [], 'total': 0})
        own = self._submit(user=reader)
        for query, expected in (
            ('mine=true', [own]), ('mine=true&state=pending', [own]), ('mine=true&state=applied', []),
            ('mine=false', [own, colleague]), ('', [own, colleague]),
        ):
            body = self.api('GET', f'{ROUTE}?{query}').json()
            self.assertEqual(
                ([item['id'] for item in body['items']], body['total']),
                ([request.id for request in expected], len(expected)), query,
            )
        self.assert_refused(self.api('GET', f'{ROUTE}?mine=yes'), 422, 'invalid', 'mine')

    def test_apply_creates_the_assignment_and_closes_the_request(self):
        request = self._submit()
        self._login(self.manager)
        pending = self.api('GET', f'{ROUTE}/{request.id}').json()
        self.assertEqual(set(pending), REQUEST_KEYS)
        self.assertEqual(pending['employee'], {'id': self.worker.id, 'name': 'Request Worker'})
        self.assertEqual(pending['requested_by'], {'id': self.requester.id, 'name': 'Request Asker'})
        self.assertEqual(
            (pending['state'], pending['date_start'], pending['date_end'], pending['note']),
            ('pending', '2026-11-02', '2026-11-30', 'Mornings only, please'),
        )
        for key in ('rejection_reason', 'decided_by', 'decided_at', 'assignment_id'):
            self.assertIsNone(pending[key], key)
        self.assertIs(pending['can_withdraw'], False)
        response = self._apply(request)
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body['state'], 'applied')
        self.assertEqual(body['decided_by'], {'id': self.manager.id, 'name': 'Request Manager'})
        self.assertTrue(body['decided_at'])
        assignment = self.env['hr.employee.calendar'].browse(body['assignment_id'])
        self.assertEqual(
            (assignment.employee_id, assignment.calendar_id, assignment.date_start, assignment.date_end),
            (self.worker, self.schedule, START, END),
        )

    def test_a_request_without_an_end_date_plans_an_open_ended_assignment(self):
        request = self._submit(date_end=None)
        self._login(self.manager)
        response = self._apply(request)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIsNone(response.json()['date_end'])
        self.assertFalse(self.env['hr.employee.calendar'].browse(response.json()['assignment_id']).date_end)

    def test_apply_refuses_an_overlapping_period(self):
        self.env['hr.employee.calendar'].search([('employee_id', '=', self.worker.id)]).unlink()
        self.env['hr.employee.calendar'].create({
            'employee_id': self.worker.id, 'calendar_id': self.schedule.id,
            'date_start': date(2026, 11, 20), 'date_end': date(2026, 12, 20),
        })
        request = self._submit()
        before = self._planning()
        self._login(self.manager)
        self.assert_refused(self._apply(request), 422, 'assignment_overlap', 'date_start')
        self.assert_pending(request)
        self.assertEqual(self._planning(), before)

    def test_apply_refuses_a_schedule_it_cannot_assign_and_an_unknown_field(self):
        request = self._submit()
        foreign = self.env['resource.calendar'].create({'name': 'Foreign', 'company_id': self.other_company.id})
        self._login(self.manager)
        archived = self.schedule.copy({'name': 'Archived Shift', 'active': False})
        for schedule in (foreign, archived):
            self.assert_refused(self._apply(request, schedule), 422, 'shift_request_schedule_unavailable', 'schedule_id')
        self.assert_refused(self.api('POST', f'{ROUTE}/{request.id}/apply', {}), 422, 'invalid', 'schedule_id')
        extra = self.api('POST', f'{ROUTE}/{request.id}/apply', {'schedule_id': self.schedule.id, 'date_start': '2026-11-03'})
        self.assert_refused(extra, 422, 'invalid', 'date_start')
        self.assert_pending(request)

    def test_an_archived_employee_gets_no_assignment_but_the_request_can_be_rejected(self):
        request = self._submit()
        make_archivable(self.env, self.worker).active = False
        before = self._planning()
        self._login(self.manager)
        self.assert_refused(self._apply(request), 422, 'shift_request_employee_unavailable', 'employee_id')
        self.assert_pending(request)
        self.assertEqual(self._planning(), before)
        self.assertEqual(self._reject(request).status_code, 200)

    def test_a_decided_request_cannot_be_decided_again(self):
        self._login(self.manager)
        for decide in (self._apply, self._reject):
            request = self._submit(self.env['hr.employee'].create({'name': 'Decided', 'company_id': self.company.id}))
            self.assertEqual(decide(request).status_code, 200)
            self.env.invalidate_all()
            decided = request.read()
            planning = self._planning(request.employee_id)
            for again in (self._apply, self._reject):
                self.assert_refused(again(request), 409, 'shift_request_decided')
            self.env.invalidate_all()
            self.assertEqual(request.read(), decided)
            self.assertEqual(self._planning(request.employee_id), planning)

    def test_reject_needs_a_reason_and_records_it(self):
        request = self._submit()
        before = self._planning()
        self._login(self.manager)
        for body in ({}, {'reason': ''}, {'reason': '   '}, {'reason': 5}, {'reason': 'x' * 1001}):
            self.assert_refused(self._reject(request, body), 422, 'invalid', 'reason')
        self.assert_refused(self._reject(request, {'reason': 'No', 'state': 'applied'}), 422, 'invalid', 'state')
        self.assert_pending(request)
        response = self._reject(request, {'reason': ' Not enough cover '})
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual((body['state'], body['rejection_reason']), ('rejected', 'Not enough cover'))
        self.assertEqual(body['decided_by']['id'], self.manager.id)
        self.assertIsNone(body['assignment_id'])
        self.env.invalidate_all()
        self.assertEqual(request.rejection_reason, 'Not enough cover')
        self.assertEqual(self._planning(), before)

    def test_a_requester_homed_in_another_company_is_named_and_answered(self):
        requester = self._homed_elsewhere(self.requester)
        applied, rejected = self._submit(user=requester), self._submit(user=requester)
        self._login(self.manager)
        for response in (
            self.api('GET', f'{ROUTE}/{applied.id}'), self._apply(applied), self._reject(rejected),
        ):
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()['requested_by'], {'id': requester.id, 'name': 'Request Asker'})
        for request in (applied, rejected):
            self.assertEqual(self._outcome_messages(request).notified_partner_ids, requester.partner_id)
        listed = self.api('GET', ROUTE)
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual(
            [(item['state'], item['requested_by']['name']) for item in listed.json()['items']],
            [('rejected', 'Request Asker'), ('applied', 'Request Asker')],
        )

    def test_a_decider_homed_in_another_company_is_named(self):
        decider = self._homed_elsewhere(self.second_manager)
        applied, rejected = self._submit(), self._submit()
        self._login(decider)
        self.assertEqual(self.api('POST', SWITCH, {'company_id': self.company.id}).status_code, 200)
        named = {'id': decider.id, 'name': 'Second Manager'}
        for response in (self._apply(applied), self._reject(rejected)):
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()['decided_by'], named)
        self._login(self.manager)
        for path in (f'{ROUTE}/{applied.id}', f'{ROUTE}/{rejected.id}'):
            response = self.api('GET', path)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()['decided_by'], named)
        listed = self.api('GET', ROUTE)
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual([item['decided_by'] for item in listed.json()['items']], [named, named])

    def test_the_requester_the_employee_and_support_decide_nothing(self):
        own_record = self.env['hr.employee'].create({
            'name': 'Second Manager', 'user_id': self.second_manager.id, 'company_id': self.company.id,
        })
        support = live_support_user(self.env, 'hr_request_support')
        for user, request, code in (
            (self.manager, self._submit(user=self.manager), 'shift_request_own_decision'),
            (self.second_manager, self._submit(own_record), 'shift_request_own_decision'),
            (support, self._submit(), 'support_cannot_decide'),
        ):
            self._login(user)
            for decide in (self._apply, self._reject):
                with self.subTest(user=user.login, decide=decide.__name__):
                    self.assert_refused(decide(request), 403, code)
                    self.assert_pending(request)

    def test_a_requester_with_read_rights_only_withdraws_a_waiting_request(self):
        reader = self._reader()
        request = self._submit(user=reader)
        self.assertFalse(request.with_user(reader).has_access('write'))
        before = self._planning()
        self._login(reader)
        self.assertIs(self.api('GET', f'{ROUTE}/{request.id}').json()['can_withdraw'], True)
        self.assertEqual([item['can_withdraw'] for item in self.api('GET', ROUTE).json()['items']], [True])
        self.assert_refused(self._withdraw(request, {'reason': 'No'}), 422, 'invalid', 'reason')
        self.assert_pending(request)
        response = self._withdraw(request)
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(set(body), REQUEST_KEYS)
        self.assertEqual((body['state'], body['can_withdraw']), ('withdrawn', False))
        for key in ('rejection_reason', 'decided_by', 'decided_at', 'assignment_id'):
            self.assertIsNone(body[key], key)
        self.env.invalidate_all()
        self.assertEqual(request.state, 'withdrawn')
        self.assertFalse(request.decided_by_id or request.decided_at or request.assignment_id)
        self.assertEqual(self._planning(), before)
        self.assertFalse(self._outcome_messages(request))

    def test_a_withdrawn_request_is_neither_decided_nor_withdrawn_again(self):
        reader = self._reader()
        request = self._submit(user=reader)
        self._login(reader)
        self.assertEqual(self._withdraw(request).status_code, 200)
        self.assert_refused(self._withdraw(request), 409, 'shift_request_decided')
        self._login(self.manager)
        for decide in (self._apply, self._reject):
            self.assert_refused(decide(request), 409, 'shift_request_decided')
        self.env.invalidate_all()
        self.assertEqual(request.state, 'withdrawn')
        self.assertFalse(request.decided_by_id or request.decided_at or request.assignment_id)

    def test_a_decided_request_is_not_withdrawn(self):
        reader = self._reader()
        for state, decide in (('applied', self._apply), ('rejected', self._reject)):
            employee = self.env['hr.employee'].create({'name': state, 'company_id': self.company.id})
            request = self._submit(employee, user=reader)
            self._login(self.manager)
            self.assertEqual(decide(request).status_code, 200)
            self._login(reader)
            self.assertIs(self.api('GET', f'{ROUTE}/{request.id}').json()['can_withdraw'], False)
            self.assert_refused(self._withdraw(request), 409, 'shift_request_decided')
            self.env.invalidate_all()
            self.assertEqual(request.state, state)

    def test_only_the_requester_withdraws_and_support_never(self):
        concerned = self.env['hr.employee'].create({
            'name': 'Second Manager', 'user_id': self.second_manager.id, 'company_id': self.company.id,
        })
        support = live_support_user(self.env, 'hr_request_withdraw_support')
        for user, request, code in (
            (self.manager, self._submit(), 'shift_request_not_requester'),
            (self.second_manager, self._submit(concerned), 'shift_request_not_requester'),
            (support, self._submit(user=support), 'support_cannot_decide'),
        ):
            with self.subTest(user=user.login):
                self._login(user)
                self.assertIs(self.api('GET', f'{ROUTE}/{request.id}').json()['can_withdraw'], False)
                self.assert_refused(self._withdraw(request), 403, code)
                self.assert_pending(request)

    def test_a_withdrawal_waits_for_a_decision_that_holds_the_request(self):
        reader = self._reader()
        request = self._submit(user=reader).with_user(reader)
        with (
            patch.object(type(request), 'lock_for_update', side_effect=LockError('held')),
            self.assertRaises(ConcurrencyError),
        ):
            request._liwan_withdraw()
        self.assert_pending(request)

    def test_the_outcome_rings_the_requester(self):
        reader = self._reader()
        applied, rejected = self._submit(user=reader), self._submit(user=reader)
        self._login(self.manager)
        self.assertEqual(self._apply(applied).status_code, 200)
        self.assertEqual(self._reject(rejected).status_code, 200)
        self.assertEqual(self._outcome_rows(), [])
        for request in (applied, rejected):
            message = self._outcome_messages(request)
            self.assertEqual(message.notified_partner_ids, reader.partner_id)
            self.assertEqual(
                message.mapped('liwan_notification_key'), [f'{DECIDED_KIND}:{request.id}:{reader.partner_id.id}'],
            )
        self._login(reader)
        rows = self._outcome_rows()
        self.assertEqual(
            [(row['request_id'], row['title'], row['outcome'], row['reason']) for row in rows],
            [
                (rejected.id, 'Request Worker', 'rejected', 'Not enough cover'),
                (applied.id, 'Request Worker', 'applied', None),
            ],
        )
        for row in rows:
            self.assertEqual(
                set(row), {'id', 'kind', 'request_id', 'title', 'outcome', 'reason', 'created_at', 'is_read'},
            )
        set_hr_feature(self, 'hr.shifts', False)
        self.assertEqual(self._outcome_rows(), [])

    def test_the_outcome_never_rings_support(self):
        support = live_support_user(self.env, 'hr_request_outcome_support')
        applied, rejected = self._submit(user=support), self._submit(user=support)
        self._login(self.manager)
        self.assertEqual(self._apply(applied).status_code, 200)
        self.assertEqual(self._reject(rejected).status_code, 200)
        self.assertFalse(self._outcome_messages(applied | rejected))

    def test_a_requester_who_reads_no_employee_reads_the_outcome(self):
        # The row a bridge brings for the people who may ask: no HR right comes with it.
        self.env['ir.model.access'].create({
            'name': 'shift request requester', 'model_id': self.env['ir.model']._get_id(REQUEST),
            'group_id': self.env.ref('liwan_core.group_employee').id, 'perm_read': True,
        })
        request = self._submit()
        self._login(self.manager)
        self.assertEqual(self._reject(request).status_code, 200)
        self._login(self.requester)
        self.assertEqual(
            [(row['title'], row['reason']) for row in self._outcome_rows()], [('Request Worker', 'Not enough cover')],
        )

    def test_reading_needs_the_capability_and_the_feature(self):
        request = self._submit()
        reads = (('GET', ROUTE, None), ('GET', f'{ROUTE}/{request.id}', None))
        writes = (
            ('POST', f'{ROUTE}/{request.id}/apply', {'schedule_id': self.schedule.id}),
            ('POST', f'{ROUTE}/{request.id}/reject', {'reason': 'No'}),
            ('POST', f'{ROUTE}/{request.id}/withdraw', {}),
        )
        self._login(self.requester)
        for method, path, body in (*reads, *writes):
            self.assert_refused(self.api(method, path, body), 403, 'forbidden')
        self._login(self.manager)
        for method, path, body in reads:
            self.assertEqual(self.api(method, path, body).status_code, 200, path)
        set_hr_feature(self, 'hr.shifts', False)
        for method, path, body in (*reads, *writes):
            self.assert_refused(self.api(method, path, body), 403, 'feature_not_included')
        self.assert_pending(request)

    def test_a_feature_kept_for_reading_takes_no_withdrawal(self):
        reader = self._reader()
        request = self._submit(user=reader)
        set_hr_feature(self, 'hr.shifts', False, retained=True)
        self._login(reader)
        self.assertEqual(self.api('GET', f'{ROUTE}/{request.id}').status_code, 200)
        self.assertEqual(self._withdraw(request).status_code, 403)
        self.assert_pending(request)

    def test_another_company_is_not_found(self):
        own = self._submit()
        foreign = self._submit(self.other_employee, company=self.other_company)
        self._login(self.manager)
        self.assert_refused(self.api('GET', f'{ROUTE}/{foreign.id}'), 404, 'not_found')
        self.assert_refused(self._apply(foreign), 404, 'not_found')
        self.assert_refused(self._reject(foreign), 404, 'not_found')
        self.assert_refused(self._withdraw(foreign), 404, 'not_found')
        self.assert_pending(foreign)
        body = self.api('GET', ROUTE).json()
        self.assertEqual(([item['id'] for item in body['items']], body['total']), ([own.id], 1))

    def test_the_list_filters_by_state_pages_and_starts_with_the_newest(self):
        first, second, third = self._submit(), self._submit(), self._submit()
        self._login(self.manager)
        self.assertEqual(self._reject(second).status_code, 200)

        def listed(query):
            body = self.api('GET', f'{ROUTE}{query}').json()
            return [item['id'] for item in body['items']], body['total']

        self.assertEqual(listed(''), ([third.id, second.id, first.id], 3))
        self.assertEqual(listed('?state=pending'), ([third.id, first.id], 2))
        self.assertEqual(listed('?state=rejected'), ([second.id], 1))
        self.assertEqual(listed('?limit=1&offset=1'), ([second.id], 3))
        third.with_user(self.requester).sudo()._liwan_withdraw()
        self.assertEqual(listed('?state=withdrawn'), ([third.id], 1))
        self.assertEqual(listed('?state=pending'), ([first.id], 1))
        self.assert_refused(self.api('GET', f'{ROUTE}?state=open'), 422, 'invalid', 'state')

    def test_submit_rings_the_shift_managers_only(self):
        asker = self._manager('hr_request_asking_mgr', 'Asking Manager')
        support = live_support_user(self.env, 'hr_request_bell_support')
        concerned = self._manager('hr_request_concerned', 'Concerned Manager')
        concerned_record = self.env['hr.employee'].create({
            'name': 'Concerned Manager', 'user_id': concerned.id, 'company_id': self.company.id,
        })
        request = self._submit(concerned_record, user=asker)
        rows = self.env['mail.message'].search([
            ('liwan_notification_kind', '=', KIND), ('model', '=', REQUEST), ('res_id', '=', request.id),
        ])
        partners = rows.notified_partner_ids
        holders = self.env['liwan.access.service']._liwan_users_with_capability(self.company, 'hr.shifts.manage')
        self.assertEqual(partners, (holders - asker - concerned).partner_id)
        self.assertEqual(len(rows), len(partners))
        for manager in (self.manager, self.second_manager):
            self.assertIn(manager.partner_id, partners)
        for user in (asker, concerned, self.requester, support):
            self.assertNotIn(user.partner_id, partners)
        self.assertEqual(
            set(rows.mapped('liwan_notification_key')), {f'{KIND}:{request.id}:{partner.id}' for partner in partners},
        )
        self._login(self.manager)
        bell = [row for row in self.api('GET', '/api/v1/notifications').json()['items'] if row['kind'] == KIND]
        self.assertEqual([(row['request_id'], row['title']) for row in bell], [(request.id, 'Concerned Manager')])
        set_hr_feature(self, 'hr.shifts', False)
        hidden = self.api('GET', '/api/v1/notifications').json()['items']
        self.assertNotIn(KIND, {row['kind'] for row in hidden})

    def test_a_requester_who_reads_no_employee_still_rings_the_managers(self):
        # The row a bridge brings for the people who may ask: no HR right comes with it.
        self.env['ir.model.access'].create({
            'name': 'shift request requester', 'model_id': self.env['ir.model']._get_id(REQUEST),
            'group_id': self.env.ref('liwan_core.group_employee').id, 'perm_read': True, 'perm_create': True,
        })
        requests = self.env[REQUEST].with_user(self.requester)
        request = requests._liwan_submit(self.worker.id, START, END, 'Mornings only, please')
        rows = self.env['mail.message'].search([('liwan_notification_kind', '=', KIND), ('res_id', '=', request.id)])
        self.assertLessEqual((self.manager | self.second_manager).partner_id, rows.notified_partner_ids)

    def test_an_employee_with_a_shift_request_cannot_move_company(self):
        request = self._submit()
        with self.assertRaises(ValidationError):
            self.worker.write({'company_id': self.other_company.id})
        self.assertEqual(self.worker.company_id, self.company)
        self._login(self.manager)
        for path in (ROUTE, f'{ROUTE}/{request.id}', '/api/v1/notifications'):
            self.assertEqual(self.api('GET', path).status_code, 200, path)

    def test_the_record_refuses_what_a_request_cannot_be(self):
        values = {
            'employee_id': self.worker.id, 'requested_by_id': self.requester.id, 'date_start': START, 'note': 'Please',
        }
        with self.assertRaises(ValidationError):
            self.env[REQUEST].create({**values, 'employee_id': self.other_employee.id})
        for refused in (
            {'date_end': date(2026, 11, 1)},
            {'note': ''},
            {'note': '  '},
            {'decided_at': '2026-11-01 08:00:00'},
            {'state': 'rejected', 'decided_at': '2026-11-01 08:00:00', 'rejection_reason': ' '},
            {'state': 'rejected', 'decided_at': '2026-11-01 08:00:00'},
            {'state': 'withdrawn', 'decided_at': '2026-11-01 08:00:00'},
        ):
            with (
                self.subTest(refused=refused), mute_logger('odoo.sql_db'), self.assertRaises(CheckViolation),
                self.env.cr.savepoint(),
            ):
                self.env[REQUEST].create({**values, **refused})
