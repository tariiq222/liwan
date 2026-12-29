# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The team module (`inbox.team`): what closes and what stays while it is off, and the company hours it shares."""
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import AccessError
from odoo.tests import tagged

from .automation_common import BASE, RULE_BODY, all_day, hours
from .test_agent_availability import AgentCase
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_inbox.models.constants import (
    AUTOMATION_FEATURE,
    CAMPAIGNS_FEATURE,
    TEAM_FEATURE,
)
from odoo.addons.liwan_inbox.models.presets import PRESETS
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

SETTINGS = '/api/v1/settings/inbox'
HOURS = f'{BASE}/working-hours'
HOLIDAY = {'name': 'Eid', 'date_from': '2026-03-20', 'date_to': '2026-03-22'}
TEAM_DEFAULTS = {'assignment_policy': 'manual', 'agent_shifts_enabled': False, 'unavailable_release': 'keep'}


@tagged('post_install', '-at_install', 'liwan')
class TestInboxTeamModule(AgentCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.settings_only = cls._capability_user('inbox_settings_only', 'inbox.settings.manage')

    def switch(self, key, enabled, retained=False):
        set_probe_feature(self, key=key, enabled=enabled, retained=retained)

    def assertNeedsTeam(self, response):
        self.assertError(response, 403, 'feature_not_included')
        self.assertEqual(response.json()['details']['feature'], TEAM_FEATURE)

    def department_hours(self, department):
        return f'{BASE}/departments/{department.id}/working-hours'

    # routes

    def test_team_off_closes_its_routes_and_leaves_the_agent_list(self):
        self.switch(TEAM_FEATURE, enabled=False)
        self.login(self.manager)
        department, agent = f'{BASE}/departments/{self.department.id}', f'{BASE}/agents/{self.agent.id}'
        for method, path, body in (
            ('GET', f'{BASE}/departments', None),
            ('POST', f'{BASE}/departments', {'name': 'New', 'member_ids': [], 'assignment_policy': None}),
            ('PATCH', department, {'name': 'Renamed'}), ('DELETE', department, None),
            ('PATCH', agent, {'available': False}), ('GET', f'{agent}/shifts', None), ('PUT', f'{agent}/shifts', {'ranges': []}),
            ('GET', f'{department}/working-hours', None), ('PUT', f'{department}/working-hours', {'working_hours': None}),
        ):
            with self.subTest(method=method, path=path):
                self.assertNeedsTeam(self.api(method, path, body))
        self.assertTrue(self.department.exists())
        for path in (f'{BASE}/agents', agent):
            self.assertEqual(self.get(path).status_code, 200, path)

    def test_a_retained_team_key_still_reads_and_writes_nothing(self):
        self.switch(TEAM_FEATURE, enabled=False, retained=True)
        self.login(self.manager)
        for path in (f'{BASE}/departments', f'{BASE}/agents/{self.agent.id}/shifts', self.department_hours(self.department)):
            self.assertEqual(self.get(path).status_code, 200, path)
        self.assertNeedsTeam(self.api('PATCH', f'{BASE}/departments/{self.department.id}', {'name': 'Renamed'}))
        self.assertNeedsTeam(self.api('PUT', f'{BASE}/agents/{self.agent.id}/shifts', {'ranges': []}))

    def test_department_hours_need_automation_too(self):
        self.switch(AUTOMATION_FEATURE, enabled=False)
        self.login(self.manager)
        path = self.department_hours(self.department)
        self.assertError(self.get(path), 403, 'feature_not_included')
        self.assertError(self.api('PUT', path, {'working_hours': None}), 403, 'feature_not_included')

    # settings and department links

    def test_team_fields_accept_only_their_default_without_the_key(self):
        stored = {'assignment_policy': 'round_robin', 'agent_shifts_enabled': True, 'unavailable_release': 'release'}
        self.settings.write(stored)
        self.switch(TEAM_FEATURE, enabled=False)
        self.login(self.manager)
        body = self.get(SETTINGS).json()
        self.assertEqual({key: body[key] for key in stored}, stored)
        self.assertNeedsTeam(self.api('PATCH', SETTINGS, {'assignment_policy': 'least_open'}))
        unchanged = self.api('PATCH', SETTINGS, {**stored, 'auto_close_hours': 48})
        self.assertEqual((unchanged.status_code, unchanged.json()['auto_close_hours']), (200, 48))
        cleared = self.api('PATCH', SETTINGS, TEAM_DEFAULTS)
        self.assertEqual(cleared.status_code, 200, cleared.text)
        self.assertEqual({key: cleared.json()[key] for key in TEAM_DEFAULTS}, TEAM_DEFAULTS)
        for key, value in stored.items():
            self.assertNeedsTeam(self.api('PATCH', SETTINGS, {key: value}))

    def test_a_new_department_link_needs_team(self):
        conversation = self.make_conversation(department_id=self.department.id)
        self.channel.department_id = self.department
        rule = self.make_rule(match_kind='any', department_id=self.department.id)
        self.switch(TEAM_FEATURE, enabled=False)
        self.login(self.manager)
        patches = {
            'conversation': lambda value: self.patch_conversation(conversation, {'department_id': value}),
            'channel': lambda value: self.api('PATCH', f'{BASE}/channels/{self.channel.id}', {'department_id': value}),
            'rule': lambda value: self.api('PATCH', f'{BASE}/rules/{rule.id}', {'department_id': value}),
        }
        for name, change in patches.items():
            with self.subTest(target=name):
                self.assertNeedsTeam(change(self.other_department.id))
                for value in (self.department.id, None):
                    accepted = change(value)
                    self.assertEqual(accepted.status_code, 200, accepted.text)
                self.assertNeedsTeam(change(self.department.id))
        channel = {
            'name': 'Second', 'kind': 'whatsapp', 'connection_id': self.channel.connection_id.id, 'phone_number_id': '100000000077',
        }
        self.assertNeedsTeam(self.api('POST', f'{BASE}/channels', {**channel, 'department_id': self.department.id}))
        self.assertNeedsTeam(self.api('POST', f'{BASE}/rules', {**RULE_BODY, 'department_id': self.department.id}))
        self.assertEqual(self.api('POST', f'{BASE}/channels', {**channel, 'department_id': None}).status_code, 200)
        self.assertEqual(self.api('POST', f'{BASE}/rules', RULE_BODY).status_code, 201)

    # assignment and availability

    def test_auto_assignment_runs_without_automation(self):
        self.distribute('round_robin', self.agent)
        self.set_text('welcome', 'Welcome!')
        self.make_rule(match_kind='any', priority='high')
        self.switch(AUTOMATION_FEATURE, enabled=False)
        conversation = self.new_conversation(1)
        self.assertEqual(conversation.assignee_id, self.agent)
        self.assertFalse(self.automated(conversation))
        self.assertEqual(conversation.priority, 'normal')
        late, _event = self.deliver('late', wa_id='966500030002', at=fields.Datetime.now() - timedelta(days=2))
        self.assertFalse(late.conversation_id.assignee_id)

    def test_no_auto_assignment_without_team(self):
        self.distribute('round_robin', self.agent)
        self.switch(TEAM_FEATURE, enabled=False)
        self.assertFalse(self.new_conversation(1).assignee_id)

    def test_a_rule_keeps_its_department_action_while_team_is_off(self):
        self.make_rule(match_kind='any', reply=None, department_id=self.department.id)
        self.switch(TEAM_FEATURE, enabled=False)
        self.assertEqual(self.new_conversation(1).department_id, self.department)

    def test_every_agent_is_available_while_team_is_off(self):
        self.settings.agent_shifts_enabled = True
        self.set_available(self.agent, False)
        self.set_shifts(self.agent, [all_day((self.today_in_riyadh() + 1) % 7)])
        self.assertEqual(self.state(self.agent), (False, False))
        self.switch(TEAM_FEATURE, enabled=False)
        self.assertEqual(self.state(self.agent), (True, True))
        self.switch(TEAM_FEATURE, enabled=True)
        self.assertEqual(self.state(self.agent), (False, False))

    def test_an_unpaid_tenant_with_team_keeps_the_stored_availability(self):
        self.distribute('round_robin', self.agent | self.agent2)
        self.set_available(self.agent, False)
        self.env.ref('liwan_platform.tenant_profile').sudo().with_context(**{OPERATOR_CONTEXT: True}).write({
            'status': 'suspended', 'suspension_reason': 'non_payment',
        })
        self.login(self.manager)

        def available():
            items = self.get(f'{BASE}/agents').json()['items']
            return {item['id']: item['effective_available'] for item in items if item['id'] in (self.agent.id, self.agent2.id)}

        self.assertEqual(available(), {self.agent.id: False, self.agent2.id: True})
        # Distribution is a write: it waits for payment although an agent is available.
        self.assertFalse(self.new_conversation(1).assignee_id)
        self.switch(TEAM_FEATURE, enabled=False, retained=True)
        self.assertEqual(available(), {self.agent.id: True, self.agent2.id: True})

    # visibility

    def test_team_off_keeps_a_department_conversation_hidden_from_non_members(self):
        self.settings.visibility_policy = 'department'
        stored = self.make_conversation(department_id=self.department.id)
        self.channel.department_id = self.department
        self.switch(TEAM_FEATURE, enabled=False)
        received = self.new_conversation(1)
        self.assertEqual(received.department_id, self.department)
        for conversation in (stored, received):
            path = f'{BASE}/conversations/{conversation.id}'
            self.login(self.agent2)
            self.assertError(self.get(path), 404, 'not_found')
            self.login(self.agent)
            self.assertEqual(self.get(path).status_code, 200)

    # presets

    def test_a_preset_without_team_creates_no_departments(self):
        Department = self.env['liwan.inbox.department']
        Department.create({'name': PRESETS['store']['departments'][0]})
        before = Department.search_count([])
        self.settings.assignment_policy = 'least_open'
        self.switch(TEAM_FEATURE, enabled=False)
        self.login(self.manager)
        team_settings = {'assignment_policy': 'round_robin', 'agent_shifts_enabled': True, 'unavailable_release': 'release'}
        with patch.dict(PRESETS['store'], {'settings': {**team_settings, 'retention_months': 30}}):
            applied = self.api('POST', f'{SETTINGS}/presets/store')
        self.assertEqual(applied.status_code, 200, applied.text)
        self.assertEqual(Department.search_count([]), before)
        settings = self.reload(self.settings)
        self.assertEqual(
            (settings.assignment_policy, settings.agent_shifts_enabled, settings.unavailable_release, settings.retention_months),
            ('least_open', False, 'keep', 30),
        )
        names = [spec['name'] for spec in PRESETS['store']['automation']['rules']]
        rules = self.env['liwan.inbox.rule'].with_context(active_test=False).search([('name', 'in', names)])
        self.assertEqual((len(rules), rules.department_id), (len(names), Department))
        # The sector stays applied: turning the module on later and applying again does not add its departments.
        self.switch(TEAM_FEATURE, enabled=True)
        self.assertEqual(self.api('POST', f'{SETTINGS}/presets/store').status_code, 200)
        self.assertEqual(Department.search_count([]), before)

    # working hours

    def test_company_hours_open_for_any_of_the_three_modules(self):
        modules = (AUTOMATION_FEATURE, CAMPAIGNS_FEATURE, TEAM_FEATURE)
        body = hours([all_day(6)], timezone='Asia/Riyadh', holidays=[HOLIDAY])
        self.login(self.settings_only)
        for opened in modules:
            for key in modules:
                self.switch(key, enabled=key == opened)
            with self.subTest(module=opened):
                saved = self.api('PUT', HOURS, body)
                self.assertEqual((saved.status_code, saved.json()), (200, body), saved.text)
                self.assertEqual(self.get(HOURS).json(), body)
        for key in modules:
            self.switch(key, enabled=False)
        self.assertError(self.get(HOURS), 403, 'feature_not_included')
        self.assertError(self.api('PUT', HOURS, body), 403, 'feature_not_included')

    def test_company_hours_need_one_of_the_two_capabilities(self):
        for user in (self.agent, self.supervisor, self.reader_only, self.outsider):
            self.login(user)
            self.assertError(self.get(HOURS), 403, 'forbidden')
            self.assertError(self.api('PUT', HOURS, hours()), 403, 'forbidden')

    def test_a_settings_manager_cannot_write_department_hours(self):
        self.login(self.settings_only)
        self.assertError(self.api('PUT', self.department_hours(self.department), {'working_hours': None}), 403, 'forbidden')
        weekly = {'weekday': 1, 'start_minute': 60, 'end_minute': 120}
        Range = self.env['liwan.inbox.hours.range'].with_user(self.settings_only)
        Holiday = self.env['liwan.inbox.hours.holiday']
        with self.assertRaises(AccessError):
            Range.create({**weekly, 'department_id': self.department.id})
        with self.assertRaises(AccessError):
            Holiday.with_user(self.settings_only).create({**HOLIDAY, 'department_id': self.department.id})
        self.assertTrue(Range.create({**weekly, 'settings_id': self.settings.id}))
        self.assertTrue(Holiday.with_user(self.settings_only).create({**HOLIDAY, 'settings_id': self.settings.id}))
        held = Holiday.with_user(self.manager).create({**HOLIDAY, 'department_id': self.department.id})
        with self.assertRaises(AccessError):
            held.with_user(self.settings_only).write({'name': 'Moved'})
        held.with_user(self.manager).write({'name': 'National day'})
        self.assertEqual(held.name, 'National day')
