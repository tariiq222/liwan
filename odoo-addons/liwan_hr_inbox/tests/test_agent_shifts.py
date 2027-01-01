# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Who owns an agent's working time, what HR's roster answers for the inbox, and what the bridge deletes."""
from datetime import timedelta

from odoo import Command, fields
from odoo.tests import tagged

from .common import (
    AGENTS,
    BODY,
    IN_SHIFT,
    OFF_SHIFT,
    OWNERSHIP,
    HrInboxCase,
    employ,
    sunday_schedule,
)
from odoo.addons.liwan_hr.tests.common import make_archivable
from odoo.addons.liwan_hr_inbox.hooks import post_init_hook
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

# A shift the inbox stores: 09:00 to 17:00 on Monday, so Sunday is off.
MONDAY = [{'weekday': 0, 'from': '09:00', 'to': '17:00'}]


@tagged('post_install', '-at_install', 'liwan')
class TestHrInboxAgentShifts(HrInboxCase):

    def owner(self, user=None, company=None):
        return self.env['liwan.inbox.agent']._liwan_hr_shift_owner(user or self.agent, company or self.company)

    def put_shifts(self, user, ranges=MONDAY):
        return self.api('PUT', f'{AGENTS}/{user.id}/shifts', {'ranges': ranges})

    def test_hr_roster_decides_in_shift_and_inbox_write_is_refused(self):
        self.store_ranges(self.agent)
        self.assertEqual((self.in_shift(self.agent, IN_SHIFT), self.in_shift(self.agent, OFF_SHIFT)), (True, False))
        self.store_ranges(self.agent2)
        states = self.env['liwan.inbox.agent']._liwan_availability(self.agent | self.agent2, self.company, OFF_SHIFT)
        self.assertEqual(states, {self.agent.id: (True, False), self.agent2.id: (True, True)})
        self.login(self.manager)
        self.assertError(self.put_shifts(self.agent), 409, 'shifts_managed_by_hr')
        self.assertEqual(self.put_shifts(self.agent2).status_code, 200)

    def test_an_agent_without_hr_rights_gets_the_answer_of_the_roster(self):
        states = self.env['liwan.inbox.agent'].with_user(self.agent2)._liwan_availability(self.agent, self.company, OFF_SHIFT)
        self.assertEqual(states, {self.agent.id: (True, False)})

    def assertInboxOwned(self, user):
        self.assertEqual(self.owner(user), {})
        response = self.put_shifts(user)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual((self.in_shift(user, IN_SHIFT), self.in_shift(user, IN_SHIFT + timedelta(days=1))), (False, True))

    def test_ownership_needs_the_three_modules_and_an_active_employee(self):
        self.assertEqual(self.owner(), {self.agent.id: self.worker.id})
        self.login(self.manager)
        for key in ('hr.shifts', 'hr.enabled'):
            with self.subTest(off=key):
                self.switch(key, False)
                self.assertInboxOwned(self.agent)
                self.open_all()
        with self.subTest(off='inbox.team'):
            self.switch('inbox.team', False)
            self.assertEqual(self.owner(), {})
            self.assertError(self.put_shifts(self.agent), 403, 'feature_not_included')
            self.assertEqual((self.in_shift(self.agent, IN_SHIFT), self.in_shift(self.agent, OFF_SHIFT)), (True, True))
            self.open_all()
        with self.subTest(employee='none'):
            self.assertInboxOwned(self.agent2)
        with self.subTest(employee='archived'):
            make_archivable(self.env, self.worker).active = False
            self.assertInboxOwned(self.agent)

    def test_an_employee_of_another_company_keeps_inbox_shifts(self):
        other = self.env['res.company'].create({'name': 'Second employer'})
        self.agent2.company_ids = [Command.link(other.id)]
        employee = employ(self.env, self.agent2, other, sunday_schedule(self.env, other))
        self.login(self.manager)
        self.assertInboxOwned(self.agent2)
        self.assertEqual(self.owner(self.agent2, other), {self.agent2.id: employee.id})

    def test_an_unpaid_tenant_stays_on_hr(self):
        request = self.asked()
        self.env.ref('liwan_platform.tenant_profile').sudo().with_context(**{OPERATOR_CONTEXT: True}).write({
            'status': 'suspended', 'suspension_reason': 'non_payment',
        })
        service = self.env['liwan.inbox.agent']
        self.assertEqual(service._liwan_in_shift(self.agent, self.company, OFF_SHIFT), {self.agent.id: False})
        self.assertEqual(self.source()['managed_by'], 'hr')
        for response in (self.ask(), self.withdraw(request)):
            self.assertEqual(response.status_code, 403, response.text)
        self.env.invalidate_all()
        self.assertEqual(self.env[request._name].search([('employee_id', '=', self.worker.id)]), request)
        self.assertEqual(request.state, 'pending')

    def test_shifts_do_not_count_while_the_company_setting_is_off(self):
        self.settings.agent_shifts_enabled = False
        self.assertEqual((self.in_shift(self.agent, IN_SHIFT), self.in_shift(self.agent, OFF_SHIFT)), (True, True))

    def test_install_and_maintenance_delete_only_owned_ranges(self):
        service = self.env['liwan.inbox.agent']
        service._liwan_set_available(self.agent, self.company, False)
        kept = self.store_ranges(self.agent2)
        for name, run in (
            ('maintenance', self.env['liwan.inbox.conversation']._liwan_run_maintenance),
            ('install', lambda: post_init_hook(self.env)),
        ):
            for key in ('hr.shifts', 'inbox.team'):
                with self.subTest(run=name, off=key):
                    row = self.store_ranges(self.agent)
                    self.switch(key, False)
                    run()
                    self.assertEqual(len(row.hours_range_ids), 7)
                    self.open_all()
            with self.subTest(run=name):
                row = self.store_ranges(self.agent)
                run()
                self.assertFalse(row.hours_range_ids)
                self.assertFalse(row.available)
                self.assertEqual(len(kept.hours_range_ids), 7)
        self.store_ranges(self.agent)
        self.assertEqual(service._liwan_purge_hr_owned_shifts(), 7)

    def test_switching_hr_shifts_off_returns_an_empty_inbox_editor(self):
        self.store_ranges(self.agent)
        self.env['liwan.inbox.agent']._liwan_purge_hr_owned_shifts()
        self.switch('hr.shifts', False)
        self.login(self.manager)
        response = self.get(f'{AGENTS}/{self.agent.id}/shifts')
        self.assertEqual((response.status_code, response.json()), (200, {'ranges': []}))
        self.assertEqual((self.in_shift(self.agent, IN_SHIFT), self.in_shift(self.agent, OFF_SHIFT)), (True, True))

    def test_the_week_has_days_and_times_only(self):
        split = sunday_schedule(self.env, self.company, (
            ('6', 'morning', 9, 17), ('0', 'morning', 8, 12), ('0', 'lunch', 12, 13), ('0', 'afternoon', 13, 16.5),
        ))
        self.env['hr.employee.calendar'].search([('employee_id', '=', self.worker.id)]).calendar_id = split
        self.login(self.requester)
        source = self.source()
        self.assertEqual(set(source), {'managed_by', 'week', 'request', 'can_request'})
        self.assertEqual((source['managed_by'], source['request'], source['can_request']), ('hr', None, True))
        today = fields.Date.context_today(self.env['res.users'].with_user(self.requester))
        days = {today + timedelta(days=offset): [] for offset in range(7)}
        for day in days:
            if day.weekday() == 6:
                days[day] = [{'from': '09:00', 'to': '17:00'}]
            elif day.weekday() == 0:
                days[day] = [{'from': '08:00', 'to': '12:00'}, {'from': '13:00', 'to': '16:30'}]
        self.assertEqual(source['week'], [{'date': day.isoformat(), 'shifts': shifts} for day, shifts in days.items()])

    def test_an_agent_without_an_employee_cannot_be_requested(self):
        self.login(self.requester)
        self.assertEqual(self.source(self.agent2), {'managed_by': 'inbox', 'week': [], 'request': None, 'can_request': False})
        self.assertError(self.ask(user=self.agent2), 422, 'agent_not_employee')
        self.assertFalse(self.env['liwan.hr.shift.request'].search([('requested_by_id', '=', self.requester.id)]))

    def test_a_person_who_does_not_reply_is_not_found(self):
        employ(self.env, self.outsider, self.company, self.schedule)
        self.login(self.requester)
        self.assertError(self.get(f'{AGENTS}/{self.outsider.id}/shift-source'), 404, 'not_found')
        self.assertError(self.ask(user=self.outsider), 404, 'not_found')

    def test_ownership_counts_the_agents_hr_owns(self):
        self.login(self.requester)
        agents = self.get(AGENTS).json()
        self.assertLessEqual({self.agent.id, self.agent2.id}, {item['id'] for item in agents['items']})
        response = self.get(OWNERSHIP)
        self.assertEqual((response.status_code, response.json()), (200, {'agents': agents['total'], 'managed_by_hr': 1}))

    def test_each_of_the_four_features_closes_the_routes(self):
        request = self.asked()
        agent = f'{AGENTS}/{self.agent.id}'
        for key in ('inbox.enabled', 'inbox.team', 'hr.enabled', 'hr.shifts'):
            self.switch(key, False)
            for method, path, body in (
                ('GET', f'{agent}/shift-source', None), ('GET', OWNERSHIP, None), ('POST', f'{agent}/shift-requests', BODY),
                ('POST', f'{agent}/shift-requests/{request.id}/withdraw', {}),
            ):
                with self.subTest(off=key, method=method, path=path):
                    self.assertError(self.api(method, path, body), 403, 'feature_not_included')
            self.open_all()
        self.env.invalidate_all()
        self.assertEqual(request.state, 'pending')
