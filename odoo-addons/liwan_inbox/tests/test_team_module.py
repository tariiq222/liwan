# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The team module (`inbox.team`): what closes and what stays while it is off, and the company hours it shares."""
from datetime import timedelta
from unittest.mock import patch
from urllib.parse import quote

from freezegun import freeze_time

from odoo import fields
from odoo.exceptions import AccessError
from odoo.tests import tagged

from . import tiktok_payloads as tt
from .automation_common import BASE, RULE_BODY, all_day, hours
from .test_agent_availability import AgentCase
from .test_visibility import conversation_notices
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_inbox.adapters import tiktok
from odoo.addons.liwan_inbox.models.automation import (
    NOTE_PRIORITY,
    NOTE_PRIORITY_LABELS,
)
from odoo.addons.liwan_inbox.models.constants import (
    AUTOMATION_FEATURE,
    CAMPAIGNS_FEATURE,
    INBOX_FEATURE,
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

    def team_hours(self, team):
        return f'{BASE}/teams/{team.id}/working-hours'

    # routes

    def test_team_off_closes_its_routes_and_leaves_the_agent_list(self):
        self.switch(TEAM_FEATURE, enabled=False)
        self.login(self.manager)
        team, agent = f'{BASE}/teams/{self.team.id}', f'{BASE}/agents/{self.agent.id}'
        for method, path, body in (
            ('GET', f'{BASE}/teams', None),
            ('POST', f'{BASE}/teams', {'name': 'New', 'member_ids': [], 'assignment_policy': None}),
            ('PATCH', team, {'name': 'Renamed'}), ('DELETE', team, None),
            ('PATCH', agent, {'available': False}), ('GET', f'{agent}/shifts', None), ('PUT', f'{agent}/shifts', {'ranges': []}),
            ('GET', f'{team}/working-hours', None), ('PUT', f'{team}/working-hours', {'working_hours': None}),
        ):
            with self.subTest(method=method, path=path):
                self.assertNeedsTeam(self.api(method, path, body))
        self.assertTrue(self.team.exists())
        for path in (f'{BASE}/agents', agent):
            self.assertEqual(self.get(path).status_code, 200, path)

    def test_a_retained_team_key_still_reads_and_writes_nothing(self):
        self.switch(TEAM_FEATURE, enabled=False, retained=True)
        self.login(self.manager)
        for path in (f'{BASE}/teams', f'{BASE}/agents/{self.agent.id}/shifts', self.team_hours(self.team)):
            self.assertEqual(self.get(path).status_code, 200, path)
        self.assertNeedsTeam(self.api('PATCH', f'{BASE}/teams/{self.team.id}', {'name': 'Renamed'}))
        self.assertNeedsTeam(self.api('PUT', f'{BASE}/agents/{self.agent.id}/shifts', {'ranges': []}))

    def test_team_hours_need_automation_too(self):
        self.switch(AUTOMATION_FEATURE, enabled=False)
        self.login(self.manager)
        path = self.team_hours(self.team)
        self.assertError(self.get(path), 403, 'feature_not_included')
        self.assertError(self.api('PUT', path, {'working_hours': None}), 403, 'feature_not_included')

    # settings and team links

    def test_team_fields_accept_only_their_default_without_the_key(self):
        stored = {'assignment_policy': 'round_robin', 'agent_shifts_enabled': True, 'unavailable_release': 'release'}
        self.settings.write(stored)
        self.switch(TEAM_FEATURE, enabled=False)
        self.login(self.manager)
        body = self.get(SETTINGS).json()
        self.assertEqual({key: body[key] for key in stored}, stored)
        unchanged = self.api('PATCH', SETTINGS, {**stored, 'auto_close_hours': 48})
        self.assertEqual((unchanged.status_code, unchanged.json()['auto_close_hours']), (200, 48))
        cleared = self.api('PATCH', SETTINGS, TEAM_DEFAULTS)
        self.assertEqual(cleared.status_code, 200, cleared.text)
        self.assertEqual({key: cleared.json()[key] for key in TEAM_DEFAULTS}, TEAM_DEFAULTS)
        for key in ('agent_shifts_enabled', 'unavailable_release'):
            self.assertNeedsTeam(self.api('PATCH', SETTINGS, {key: stored[key]}))

    def test_a_new_team_link_needs_the_module(self):
        conversation = self.make_conversation(team_id=self.team.id)
        self.channel.team_id = self.team
        rule = self.make_rule(match_kind='any', team_id=self.team.id)
        self.switch(TEAM_FEATURE, enabled=False, retained=True)
        self.login(self.manager)
        patches = {
            'conversation': lambda value: self.patch_conversation(conversation, {'team_id': value}),
            'channel': lambda value: self.api('PATCH', f'{BASE}/channels/{self.channel.id}', {'team_id': value}),
            'rule': lambda value: self.api('PATCH', f'{BASE}/rules/{rule.id}', {'team_id': value}),
        }
        for name, change in patches.items():
            with self.subTest(target=name):
                self.assertNeedsTeam(change(self.other_team.id))
                for value in (self.team.id, None):
                    accepted = change(value)
                    self.assertEqual(accepted.status_code, 200, accepted.text)
                self.assertNeedsTeam(change(self.team.id))
        channel = {
            'name': 'Second', 'kind': 'whatsapp', 'connection_id': self.channel.connection_id.id, 'phone_number_id': '100000000077',
        }
        self.assertNeedsTeam(self.api('POST', f'{BASE}/channels', {**channel, 'team_id': self.team.id}))
        self.assertNeedsTeam(self.api('POST', f'{BASE}/rules', {**RULE_BODY, 'team_id': self.team.id}))
        self.assertEqual(self.api('POST', f'{BASE}/channels', {**channel, 'team_id': None}).status_code, 200)
        self.assertEqual(self.api('POST', f'{BASE}/rules', RULE_BODY).status_code, 201)

    def test_a_rule_names_an_assignee_only_with_the_module(self):
        rule = self.make_rule(match_kind='any', assignee_id=self.agent.id)
        self.switch(TEAM_FEATURE, enabled=False, retained=True)
        self.login(self.manager)

        def change(value):
            return self.api('PATCH', f'{BASE}/rules/{rule.id}', {'assignee_id': value})

        self.assertNeedsTeam(change(self.agent2.id))
        self.assertNeedsTeam(self.api('POST', f'{BASE}/rules', {**RULE_BODY, 'assignee_id': self.agent.id}))
        for value in (self.agent.id, None):
            accepted = change(value)
            self.assertEqual(accepted.status_code, 200, accepted.text)
        self.assertNeedsTeam(change(self.agent.id))
        # Assigning a conversation by hand is not part of the module.
        assigned = self.patch_conversation(self.make_conversation(), {'assignee_id': self.agent.id})
        self.assertEqual(assigned.status_code, 200, assigned.text)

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

    def test_a_rule_neither_assigns_nor_moves_while_the_module_is_off(self):
        self.team.member_ids = self.agent
        rule = self.make_rule(match_kind='any', reply=None, team_id=self.team.id, assignee_id=self.agent.id, priority='high')
        moving = self.make_rule(match_kind='any', reply=None, team_id=self.team.id, sequence=1, stop=False)
        self.switch(TEAM_FEATURE, enabled=False, retained=True)
        conversation = self.new_conversation(1)
        self.assertEqual((conversation.team_id.id, conversation.assignee_id.id, conversation.priority), (False, False, 'high'))
        self.assertEqual(self.notes(conversation), [NOTE_PRIORITY % (rule.name, NOTE_PRIORITY_LABELS['high'])])
        # A person assigned by hand stays, although the rule names a team that person is not in.
        conversation.assignee_id = self.agent2
        self.new_conversation(1)
        self.assertEqual((conversation.team_id.id, conversation.assignee_id), (False, self.agent2))
        # The stored actions are kept and act again when the module returns.
        self.assertEqual((rule.team_id, rule.assignee_id, moving.team_id), (self.team, self.agent, self.team))
        self.switch(TEAM_FEATURE, enabled=True)
        returned = self.new_conversation(2)
        self.assertEqual((returned.team_id, returned.assignee_id), (self.team, self.agent))

    def test_the_hours_of_a_team_apply_only_with_the_module(self):
        self.channel.team_id = self.team
        self.set_text('away', 'We are closed')
        engine = self.env['liwan.inbox.automation']
        today = fields.Datetime.now()
        for hour, minute in ((0, 1), (12, 0)):
            # The clock stands still, so the hours and the message stay on one weekday even just after midnight UTC.
            with self.subTest(utc=f'{hour:02d}:{minute:02d}'), freeze_time(today.replace(hour=hour, minute=minute)):
                self.switch(TEAM_FEATURE, enabled=True)
                self.set_company_hours(self.open_hours_now())
                self.env['liwan.inbox.working.hours']._liwan_write(self.team, self.closed_hours_now())
                now = fields.Datetime.now()
                self.assertEqual((self.settings._liwan_is_open(now, self.team), engine._liwan_dry_run(self.channel, 'Hi', None, now)[:2]), (False, (False, 'away')))
                self.switch(TEAM_FEATURE, enabled=False, retained=True)
                self.assertEqual((self.settings._liwan_is_open(now, self.team), engine._liwan_dry_run(self.channel, 'Hi', None, now)[:2]), (True, (True, None)))
                # The engine reads the hours at the message's date, so the message is from this moment.
                stored = self.make_conversation(team_id=self.team.id, minutes_ago=0)
                engine._liwan_run(stored, stored.message_ids)
                self.assertFalse(self.automated(stored))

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

    def seen_by(self, user, conversation, attachment):
        """Where `user` meets the conversation: every read route, the realtime audience and the bell of a first-reply alert."""
        self.login(user)
        base, message = f'{BASE}/conversations/{conversation.id}', conversation.message_ids[0]
        listed = self.get(f'{BASE}/conversations?limit=200&q={quote(conversation.contact_id.name)}').json()
        counts = self.get(f'{BASE}/conversations/counts')
        self.assertEqual(counts.status_code, 200, counts.text)
        self.env.cr.flush()
        self.env.cr.execute('DELETE FROM bus_bus')
        conversation._liwan_notify_bus()
        self.env.cr.flush()
        return {
            'list': conversation.id in [row['id'] for row in listed['items']],
            'counted': bool(self.env['liwan.inbox.conversation'].with_user(user)._liwan_count_visible([('id', '=', conversation.id)])),
            'detail': self.get(base).status_code == 200,
            'messages': self.get(f'{base}/messages').status_code == 200,
            'attachment': self.get(f'{BASE}/messages/{message.id}/attachments/{attachment.id}/download').status_code == 200,
            'realtime': user.partner_id.id in [partner for partner, _payload in conversation_notices(self.env)],
            'alert': user in conversation._liwan_alert_recipients(),
        }

    def with_attachment(self, conversation):
        return conversation, self.env['ir.attachment'].create({
            'name': 'photo.txt', 'raw': b'bytes', 'mimetype': 'text/plain',
            'res_model': 'liwan.inbox.message', 'res_id': conversation.message_ids[0].id,
        })

    def assertSeen(self, user, held, everywhere):
        seen = self.seen_by(user, *held)
        self.assertEqual(seen, dict.fromkeys(seen, everywhere), user.login)

    def test_the_module_off_makes_one_shared_box(self):
        self.settings.visibility_policy = 'team'
        self.channel.team_id = self.team
        stored = self.with_attachment(self.make_conversation(team_id=self.team.id))
        self.assertSeen(self.agent2, stored, False)
        self.assertSeen(self.agent, stored, True)
        self.switch(TEAM_FEATURE, enabled=False, retained=True)
        received = self.with_attachment(self.new_conversation(1))
        self.assertFalse(received[0].team_id)
        for held in (stored, received):
            for user in (self.agent, self.agent2):
                self.assertSeen(user, held, True)
        # Nothing stored is lost: the teams take effect again when the module returns.
        self.assertEqual((stored[0].team_id, self.channel.team_id, self.reload(self.settings).visibility_policy), (self.team, self.team, 'team'))
        self.switch(TEAM_FEATURE, enabled=True)
        self.assertSeen(self.agent2, stored, False)
        self.assertEqual(self.new_conversation(2).team_id, self.team)
        # The one received meanwhile stays shared until its customer writes again; then it joins the team of its channel.
        self.assertSeen(self.agent2, received, True)
        self.assertEqual(self.new_conversation(1), received[0])
        self.assertEqual(received[0].team_id, self.team)
        self.assertSeen(self.agent2, received, False)
        self.assertSeen(self.agent, received, True)

    def test_a_returning_module_moves_only_what_nobody_holds(self):
        self.switch(TEAM_FEATURE, enabled=False, retained=True)
        assigned, closed, moved, teamless = (self.new_conversation(number) for number in range(1, 5))
        assigned.assignee_id = self.agent2
        closed.state = 'closed'
        moved.team_id = self.other_team
        self.switch(TEAM_FEATURE, enabled=True)
        self.assertEqual(self.new_conversation(4), teamless)
        self.assertFalse(teamless.team_id, 'the channel has no team')
        self.channel.team_id = self.team
        self.assertEqual((self.new_conversation(1), self.new_conversation(3)), (assigned, moved))
        self.assertEqual((assigned.team_id.id, assigned.assignee_id, moved.team_id), (False, self.agent2, self.other_team))
        reopened = self.new_conversation(2)
        self.assertNotEqual(reopened, closed)
        self.assertEqual((reopened.team_id, closed.team_id.id), (self.team, False))

    def test_an_imported_history_or_a_survey_answer_moves_nothing(self):
        channel = self.make_tiktok_channel()
        inbound = self.env['liwan.inbox.inbound']

        def receive(message_id, historical=False):
            items = tiktok.parse_event(tt.receive_text(message_id=message_id), tt.BUSINESS_ID)
            with patch.object(tiktok, 'image_send_capable', return_value=False):
                return inbound._liwan_ingest_tiktok(channel, items, historical=historical)

        self.switch(TEAM_FEATURE, enabled=False, retained=True)
        conversation = receive('msg-1')
        surveyed = self.new_conversation(1)
        self.channel.csat_enabled = True
        surveyed._liwan_send_csat_survey()
        surveyed.state = 'resolved'
        channel.team_id = self.channel.team_id = self.team
        self.switch(TEAM_FEATURE, enabled=True)
        self.assertEqual(receive('msg-2', historical=True), conversation)
        self.assertFalse(conversation.team_id)
        answer, _event = self.deliver('', option=('csat_good', 'Great'), wa_id='966500030001')
        self.assertEqual((answer.conversation_id, surveyed.csat_score, surveyed.state), (surveyed, 'good', 'resolved'))
        self.assertFalse(surveyed.team_id)
        self.assertEqual((receive('msg-3'), self.new_conversation(1)), (conversation, surveyed))
        self.assertEqual((conversation.team_id, surveyed.team_id, surveyed.state), (self.team, self.team, 'open'))

    def test_the_whole_inbox_off_widens_nothing(self):
        """Switching the application off closes the team module with it, while the history stays readable."""
        self.settings.visibility_policy = 'team'
        self.channel.team_id = self.team
        self.set_company_hours(self.open_hours_now())
        self.env['liwan.inbox.working.hours']._liwan_write(self.team, self.closed_hours_now())
        stored = self.with_attachment(self.make_conversation(team_id=self.team.id))
        self.switch(INBOX_FEATURE, enabled=False, retained=True)
        entitlement = self.env['liwan.entitlement.service']
        self.assertEqual((entitlement._liwan_feature_included(TEAM_FEATURE), entitlement._liwan_feature_read(INBOX_FEATURE)), (False, True))
        self.assertSeen(self.agent2, stored, False)
        self.login(self.agent)
        self.assertEqual(self.get(f'{BASE}/conversations/{stored[0].id}').status_code, 200)
        self.assertEqual(self.channel._liwan_receiving_team(), self.team)
        self.assertFalse(self.settings._liwan_is_open(fields.Datetime.now(), self.team))

    def test_assigned_only_still_hides_with_the_module_off(self):
        self.settings.visibility_policy = 'assigned_only'
        held = self.with_attachment(self.make_conversation(team_id=self.team.id, assignee_id=self.agent.id))
        self.switch(TEAM_FEATURE, enabled=False, retained=True)
        self.assertSeen(self.agent2, held, False)
        self.assertSeen(self.agent, held, True)

    def test_an_unpaid_or_expired_tenant_keeps_its_teams(self):
        self.settings.visibility_policy = 'team'
        self.channel.team_id = self.team
        stored = self.with_attachment(self.make_conversation(team_id=self.team.id))
        profile = self.env.ref('liwan_platform.tenant_profile').sudo().with_context(**{OPERATOR_CONTEXT: True})
        for number, state in enumerate((
            {'status': 'suspended', 'suspension_reason': 'non_payment'},
            {'status': 'active', 'suspension_reason': False, 'valid_until': fields.Date.today() - timedelta(days=2)},
        ), start=1):
            with self.subTest(state=state['status']):
                profile.write(state)
                self.assertFalse(self.env['liwan.entitlement.service']._liwan_feature_write(TEAM_FEATURE))
                self.assertSeen(self.agent2, stored, False)
                self.assertEqual(self.new_conversation(number).team_id, self.team)

    # presets

    def test_a_preset_without_the_module_creates_no_teams(self):
        Team = self.env['liwan.inbox.team']
        Team.create({'name': PRESETS['store']['teams'][0]})
        before = Team.search_count([])
        self.settings.assignment_policy = 'least_open'
        self.switch(TEAM_FEATURE, enabled=False)
        self.login(self.manager)
        team_settings = {'assignment_policy': 'round_robin', 'agent_shifts_enabled': True, 'unavailable_release': 'release'}
        with patch.dict(PRESETS['store'], {'settings': {**team_settings, 'retention_months': 30}}):
            applied = self.api('POST', f'{SETTINGS}/presets/store')
        self.assertEqual(applied.status_code, 200, applied.text)
        self.assertEqual(Team.search_count([]), before)
        settings = self.reload(self.settings)
        self.assertEqual(
            (settings.assignment_policy, settings.agent_shifts_enabled, settings.unavailable_release, settings.retention_months),
            ('least_open', False, 'keep', 30),
        )
        names = [spec['name'] for spec in PRESETS['store']['automation']['rules']]
        rules = self.env['liwan.inbox.rule'].with_context(active_test=False).search([('name', 'in', names)])
        self.assertEqual((len(rules), rules.team_id), (len(names), Team))
        # The sector stays applied: turning the module on later and applying again does not add its teams.
        self.switch(TEAM_FEATURE, enabled=True)
        self.assertEqual(self.api('POST', f'{SETTINGS}/presets/store').status_code, 200)
        self.assertEqual(Team.search_count([]), before)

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

    def test_a_settings_manager_cannot_write_team_hours(self):
        self.login(self.settings_only)
        self.assertError(self.api('PUT', self.team_hours(self.team), {'working_hours': None}), 403, 'forbidden')
        weekly = {'weekday': 1, 'start_minute': 60, 'end_minute': 120}
        Range = self.env['liwan.inbox.hours.range'].with_user(self.settings_only)
        Holiday = self.env['liwan.inbox.hours.holiday']
        with self.assertRaises(AccessError):
            Range.create({**weekly, 'team_id': self.team.id})
        with self.assertRaises(AccessError):
            Holiday.with_user(self.settings_only).create({**HOLIDAY, 'team_id': self.team.id})
        self.assertTrue(Range.create({**weekly, 'settings_id': self.settings.id}))
        self.assertTrue(Holiday.with_user(self.settings_only).create({**HOLIDAY, 'settings_id': self.settings.id}))
        held = Holiday.with_user(self.manager).create({**HOLIDAY, 'team_id': self.team.id})
        with self.assertRaises(AccessError):
            held.with_user(self.settings_only).write({'name': 'Moved'})
        held.with_user(self.manager).write({'name': 'National day'})
        self.assertEqual(held.name, 'National day')
