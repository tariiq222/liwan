# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import date, datetime

from odoo import Command
from odoo.tests import new_test_user

from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_inbox.tests.common import PASSWORD, LiwanInboxCase

AGENTS = '/api/v1/inbox/agents'
OWNERSHIP = '/api/v1/inbox/hr/shift-ownership'
HR_REQUESTS = '/api/v1/hr/shifts/requests'
REQUEST = 'liwan.hr.shift.request'
FEATURES = ('inbox.enabled', 'inbox.team', 'hr.enabled', 'hr.shifts')
REQUEST_KEYS = {'id', 'date_start', 'date_end', 'note', 'state', 'rejection_reason', 'can_withdraw', 'created_at'}
# 2026-01-04 is a Sunday: 06:00 UTC is 09:00 in Riyadh (UTC+3), 14:00 UTC is 17:00.
IN_SHIFT = datetime(2026, 1, 4, 6, 0)
OFF_SHIFT = datetime(2026, 1, 4, 14, 0)
BODY = {'date_start': '2030-03-03', 'date_end': '2030-03-28', 'note': 'Evenings only, please'}


def sunday_schedule(env, company, lines=(('6', 'morning', 9, 17),)):
    """A Riyadh schedule of ``(day of the week, period, from, to)`` lines; Sunday 09:00 to 17:00 by default."""
    return env['resource.calendar'].create({
        'name': 'Agent shift', 'company_id': company.id, 'tz': 'Asia/Riyadh',
        'attendance_ids': [
            (0, 0, {'name': 'Agent shift', 'dayofweek': day, 'day_period': period, 'hour_from': start, 'hour_to': end})
            for day, period, start, end in lines
        ],
    })


def employ(env, user, company, schedule):
    """An employee of ``company`` with the account ``user``, planned on ``schedule`` from the start of 2026."""
    employee = env['hr.employee'].create({'name': f'Employee {user.login}', 'user_id': user.id, 'company_id': company.id})
    env['hr.employee.calendar']._liwan_plan(employee, schedule, date(2026, 1, 1), None)
    return employee


class HrInboxCase(LiwanInboxCase):
    """The inbox fixture with HR: ``agent`` is an employee who works on Sundays, the other agents are no employees."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        for key in FEATURES:
            set_probe_feature(cls, key)
        cls.settings.agent_shifts_enabled = True
        cls.schedule = sunday_schedule(cls.env, cls.company)
        cls.worker = employ(cls.env, cls.agent, cls.company, cls.schedule)
        cls.requester = cls.keys_user('inbox_shift_requester', 'inbox.settings.manage')
        cls.hr_manager = new_test_user(
            cls.env, login='inbox_hr_manager', password=PASSWORD, name='HR manager', groups='liwan_core.group_employee',
        )
        cls.env['liwan.access.service']._liwan_replace_assignments(cls.hr_manager, [{
            'role_id': cls.env.ref('liwan_hr.role_hr_manager').id, 'company_id': cls.company.id,
        }])

    @classmethod
    def keys_role(cls, key, *capabilities, company=None):
        return cls.env['liwan.access.role'].with_company(company or cls.company).create({
            'key': key, 'name_ar': key, 'name_en': key, 'type': 'custom', 'assignable': True,
            'permission_ids': [Command.set(cls.env['liwan.access.permission'].search([('key', 'in', capabilities)]).ids)],
        })

    @classmethod
    def keys_user(cls, login, *capabilities):
        """An employee account whose only rights are ``capabilities``."""
        user = new_test_user(cls.env, login=login, password=PASSWORD, name=login, groups='liwan_core.group_employee')
        cls.env['liwan.access.service']._liwan_replace_assignments(user, [{
            'role_id': cls.keys_role(login, *capabilities).id, 'company_id': cls.company.id,
        }])
        return user

    def switch(self, key, enabled):
        set_probe_feature(self, key, enabled=enabled)

    def open_all(self):
        for key in FEATURES:
            self.switch(key, True)

    def store_ranges(self, user, days=None):
        """Ranges the inbox holds for ``user``, whoever owns their time; the whole week by default."""
        row = self.env['liwan.inbox.agent']._liwan_row(user, self.company)
        days = days or [{'weekday': day, 'from': '00:00', 'to': '24:00'} for day in range(7)]
        row.hours_range_ids = self.env['liwan.inbox.working.hours']._liwan_range_commands(days)
        return row

    def in_shift(self, user, at):
        return self.env['liwan.inbox.agent']._liwan_availability(user, self.company, at)[user.id][1]

    def source(self, user=None):
        response = self.get(f'{AGENTS}/{(user or self.agent).id}/shift-source')
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def ask(self, body=None, user=None):
        return self.api('POST', f'{AGENTS}/{(user or self.agent).id}/shift-requests', BODY if body is None else body)

    def asked(self, requester=None):
        """The pending request ``requester`` raises for the agent."""
        self.login(requester or self.requester)
        response = self.ask()
        self.assertEqual(response.status_code, 201, response.text)
        return self.env[REQUEST].browse(response.json()['id'])

    def assertUnowned(self, request):
        """What the requester reads of the agent once HR no longer owns their time: the request, and no week."""
        source = self.source()
        self.assertEqual(
            (source['managed_by'], source['week'], source['request']['id'], source['can_request']),
            ('inbox', [], request.id, False),
        )
        return source['request']

    def withdraw(self, request, user=None, body=None):
        return self.api('POST', f'{AGENTS}/{(user or self.agent).id}/shift-requests/{request.id}/withdraw', body or {})

    def decide(self, request, action, body):
        """The HR manager's decision on HR's own route."""
        self.login(self.hr_manager)
        response = self.api('POST', f'{HR_REQUESTS}/{request.id}/{action}', body)
        self.assertEqual(response.status_code, 200, response.text)
        self.env.invalidate_all()

    def apply(self, request):
        self.decide(request, 'apply', {'schedule_id': self.schedule.id})

    def reject(self, request):
        self.decide(request, 'reject', {'reason': 'Not enough cover'})
