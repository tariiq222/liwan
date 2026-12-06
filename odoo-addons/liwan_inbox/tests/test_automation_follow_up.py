# Part of Odoo. See LICENSE file for full copyright and licensing details.

from datetime import datetime
from zoneinfo import ZoneInfo

from odoo.tests import tagged

from .automation_common import AutomationCase
from odoo.addons.liwan_inbox.models.automation import (
    NOTE_ASSIGNED,
    NOTE_ASSIGNEE,
    NOTE_ASSIGNEE_SKIPPED,
    NOTE_UNASSIGNED_TRANSFER,
)
from odoo.addons.liwan_inbox.models.constants import FIRST_RESPONSE_CRON_BATCH
from odoo.addons.liwan_inbox.models.notification_types import FIRST_RESPONSE_KIND


@tagged('post_install', '-at_install', 'liwan')
class TestAssignmentPolicy(AutomationCase):

    def new_conversation(self, number):
        message, _event = self.deliver('Hi', wa_id=f'96650002{number:04d}')
        return message.conversation_id

    def test_manual_leaves_the_conversation_unassigned(self):
        self.assertFalse(self.new_conversation(1).assignee_id)

    def test_round_robin_cycles_through_the_department_members(self):
        self.settings.assignment_policy = 'round_robin'
        self.department.member_ids = self.agent | self.agent2
        self.channel.department_id = self.department
        order = [self.new_conversation(number).assignee_id for number in range(1, 5)]
        self.assertEqual(order, [self.agent, self.agent2, self.agent, self.agent2])
        self.assertEqual(self.department.round_robin_user_id, self.agent2)

    def test_round_robin_without_a_department_keeps_its_pointer_on_the_settings(self):
        self.settings.assignment_policy = 'round_robin'
        probe = self.new_conversation(1)
        agents = probe._liwan_agents().sorted('id')
        assigned = [probe.assignee_id] + [self.new_conversation(number).assignee_id for number in range(2, len(agents) + 2)]
        self.assertEqual(assigned, [agents[index % len(agents)] for index in range(len(agents) + 1)])
        self.assertEqual(self.settings.round_robin_user_id, assigned[-1])

    def test_least_open_picks_the_agent_with_the_fewest_open_conversations(self):
        self.settings.assignment_policy = 'least_open'
        self.department.member_ids = self.agent | self.agent2
        self.channel.department_id = self.department
        for _index in range(2):
            self.make_conversation(assignee_id=self.agent.id)
        picked = [self.new_conversation(number).assignee_id for number in range(1, 5)]
        self.assertEqual(picked, [self.agent2, self.agent2, self.agent, self.agent2])

    def test_a_conversation_assigned_by_a_rule_keeps_it_and_the_agent_is_notified(self):
        self.settings.assignment_policy = 'round_robin'
        self.make_rule(match_kind='any', reply=None, assignee_id=self.agent2.id)
        conversation = self.new_conversation(1)
        self.assertEqual(conversation.assignee_id, self.agent2)
        bell = self.env['mail.message'].search([('liwan_notification_kind', '=', 'inbox.assigned'), ('res_id', '=', conversation.id)])
        self.assertEqual(len(bell), 1)

    def test_a_rule_assignee_who_lost_the_reply_capability_is_skipped_and_auto_assignment_proceeds(self):
        self.settings.assignment_policy = 'round_robin'
        self.department.member_ids = self.agent
        self.channel.department_id = self.department
        self.make_rule(match_kind='any', reply=None, assignee_id=self.outsider.id)
        conversation = self.new_conversation(1)
        self.assertEqual(conversation.assignee_id, self.agent)
        self.assertIn(NOTE_ASSIGNEE_SKIPPED % ('rule', self.outsider.name), self.notes(conversation))

    def test_a_conversation_the_rules_resolved_is_not_auto_assigned(self):
        self.settings.assignment_policy = 'round_robin'
        self.make_rule(match_kind='any', reply=None, resolve=True)
        conversation = self.new_conversation(1)
        self.assertEqual((conversation.state, conversation.assignee_id.id), ('resolved', False))

    def test_a_department_with_members_who_cannot_reply_leaves_it_unassigned(self):
        self.settings.assignment_policy = 'least_open'
        self.department.member_ids = self.outsider
        self.channel.department_id = self.department
        self.assertEqual(self.new_conversation(1).assignee_id.id, False)

    def _outside_shift(self):
        return [{'weekday': (datetime.now(ZoneInfo('Asia/Riyadh')).weekday() + 1) % 7, 'from': '00:00', 'to': '24:00'}]

    def test_rule_department_transfer_unassigns_outside_agent_and_reassigns_with_bell(self):
        self.settings.assignment_policy = 'round_robin'
        sales = self.other_department
        sales.member_ids = self.agent2
        self.make_rule(name='To sales', keywords=['sales'], reply=None, department_id=sales.id)
        conversation = self.make_conversation(department_id=self.department.id, assignee_id=self.agent.id)
        self.deliver('sales', wa_id=conversation.identity_id.address)
        self.assertEqual((conversation.department_id, conversation.assignee_id), (sales, self.agent2))
        notes = self.notes(conversation)
        self.assertIn(NOTE_UNASSIGNED_TRANSFER % (self.agent.name, sales.name), notes)
        self.assertIn(NOTE_ASSIGNED % self.agent2.name, notes)
        bells = self.env['mail.message'].search([
            ('liwan_notification_kind', '=', 'inbox.assigned'),
            ('res_id', '=', conversation.id),
            ('liwan_notification_key', '=', f'inbox.assigned:{conversation.id}:{self.agent2.partner_id.id}'),
        ])
        self.assertEqual(len(bells), 1)

    def test_rule_department_transfer_keeps_assignee_who_is_already_a_member(self):
        self.settings.assignment_policy = 'round_robin'
        sales = self.other_department
        sales.member_ids = self.agent | self.agent2
        self.make_rule(name='To sales', keywords=['sales'], reply=None, department_id=sales.id)
        conversation = self.make_conversation(department_id=self.department.id, assignee_id=self.agent.id)
        self.deliver('sales', wa_id=conversation.identity_id.address)
        self.assertEqual((conversation.department_id, conversation.assignee_id), (sales, self.agent))
        self.assertNotIn(NOTE_UNASSIGNED_TRANSFER % (self.agent.name, sales.name), self.notes(conversation))

    def test_rule_department_transfer_stays_unassigned_when_no_target_member_is_available(self):
        self.settings.assignment_policy = 'round_robin'
        self.settings.agent_shifts_enabled = True
        sales = self.other_department
        sales.member_ids = self.agent2 | self.supervisor
        self.env['liwan.inbox.agent']._liwan_set_available(self.agent2, self.env.company, False)
        self.env['liwan.inbox.agent']._liwan_write_shifts(self.supervisor, self.env.company, self._outside_shift())
        self.make_rule(name='To sales', keywords=['sales'], reply=None, department_id=sales.id)
        conversation = self.make_conversation(department_id=self.department.id, assignee_id=self.agent.id)
        self.deliver('sales', wa_id=conversation.identity_id.address)
        self.assertEqual((conversation.department_id, conversation.assignee_id.id), (sales, False))
        self.assertIn(NOTE_UNASSIGNED_TRANSFER % (self.agent.name, sales.name), self.notes(conversation))

    def test_rule_with_both_department_and_assignee_keeps_explicit_assignee(self):
        self.settings.assignment_policy = 'round_robin'
        sales = self.other_department
        sales.member_ids = self.agent2
        self.make_rule(name='Direct sales', keywords=['sales'], reply=None, department_id=sales.id, assignee_id=self.agent2.id)
        conversation = self.make_conversation(department_id=self.department.id, assignee_id=self.agent.id)
        self.deliver('sales', wa_id=conversation.identity_id.address)
        self.assertEqual((conversation.department_id, conversation.assignee_id), (sales, self.agent2))
        notes = self.notes(conversation)
        self.assertIn(NOTE_ASSIGNEE % ('Direct sales', self.agent2.name), notes)
        self.assertNotIn(NOTE_UNASSIGNED_TRANSFER % (self.agent.name, sales.name), notes)

    def test_rule_with_department_and_skipped_assignee_clears_outside_agent_and_reassigns(self):
        self.settings.assignment_policy = 'round_robin'
        self.settings.agent_shifts_enabled = True
        sales = self.other_department
        sales.member_ids = self.supervisor | self.agent2
        self.env['liwan.inbox.agent']._liwan_write_shifts(self.supervisor, self.env.company, self._outside_shift())
        self.make_rule(name='Skipped sales', keywords=['sales'], reply=None, department_id=sales.id, assignee_id=self.supervisor.id)
        conversation = self.make_conversation(department_id=self.department.id, assignee_id=self.agent.id)
        self.deliver('sales', wa_id=conversation.identity_id.address)
        self.assertEqual((conversation.department_id, conversation.assignee_id), (sales, self.agent2))
        notes = self.notes(conversation)
        self.assertIn(NOTE_ASSIGNEE_SKIPPED % ('Skipped sales', self.supervisor.name), notes)
        self.assertIn(NOTE_UNASSIGNED_TRANSFER % (self.agent.name, sales.name), notes)
        self.assertIn(NOTE_ASSIGNED % self.agent2.name, notes)

    def test_rule_department_transfer_keeps_assignee_for_empty_or_same_department(self):
        self.settings.assignment_policy = 'round_robin'
        empty_dept = self.env['liwan.inbox.department'].create({'name': 'General'})
        self.make_rule(name='To general', keywords=['general'], reply=None, department_id=empty_dept.id)
        conv_empty = self.make_conversation(department_id=self.department.id, assignee_id=self.agent.id)
        self.deliver('general', wa_id=conv_empty.identity_id.address)
        self.assertEqual((conv_empty.department_id, conv_empty.assignee_id), (empty_dept, self.agent))
        self.assertNotIn(NOTE_UNASSIGNED_TRANSFER % (self.agent.name, empty_dept.name), self.notes(conv_empty))

        sales = self.other_department
        sales.member_ids = self.agent2
        self.make_rule(name='Stay sales', keywords=['stay'], reply=None, department_id=sales.id)
        conv_same = self.make_conversation(department_id=sales.id, assignee_id=self.agent.id)
        self.deliver('stay', wa_id=conv_same.identity_id.address)
        self.assertEqual((conv_same.department_id, conv_same.assignee_id), (sales, self.agent))
        self.assertNotIn(NOTE_UNASSIGNED_TRANSFER % (self.agent.name, sales.name), self.notes(conv_same))

    def test_two_departments_keep_independent_round_robin_pointers(self):
        self.settings.assignment_policy = 'manual'
        self.department.write({'member_ids': [(6, 0, (self.agent | self.agent2).ids)], 'assignment_policy': 'round_robin'})
        self.other_department.write({'member_ids': [(6, 0, (self.agent | self.agent2).ids)], 'assignment_policy': 'round_robin'})
        self.make_rule(name='Support route', keywords=['sup'], reply=None, department_id=self.department.id)
        self.make_rule(name='Sales route', keywords=['sal'], reply=None, department_id=self.other_department.id)

        def send(body, number):
            message, _event = self.deliver(body, wa_id=f'96650003{number:04d}')
            return message.conversation_id.assignee_id

        self.assertEqual(send('sup', 1), self.agent)
        self.assertEqual(send('sal', 2), self.agent)
        self.assertEqual(send('sup', 3), self.agent2)
        self.assertEqual(send('sal', 4), self.agent2)
        self.assertEqual(send('sup', 5), self.agent)
        self.assertEqual((self.department.round_robin_user_id, self.other_department.round_robin_user_id), (self.agent, self.agent2))

    def test_department_assignment_policy_overrides_and_inherits_company_policy(self):
        self.department.member_ids = self.agent | self.agent2
        self.channel.department_id = self.department

        # Inherit (False) follows the company policy.
        self.settings.assignment_policy = 'round_robin'
        self.department.assignment_policy = False
        self.assertEqual([self.new_conversation(n).assignee_id for n in (1, 2)], [self.agent, self.agent2])

        # Department manual skips auto-assign even when company is round_robin.
        self.department.assignment_policy = 'manual'
        self.assertFalse(self.new_conversation(3).assignee_id)

        # Department least_open overrides both company manual and company round_robin.
        for _ in range(2):
            self.make_conversation(assignee_id=self.agent.id)
        self.settings.assignment_policy = 'manual'
        self.department.assignment_policy = 'least_open'
        self.assertEqual(self.new_conversation(4).assignee_id, self.agent2)
        self.settings.assignment_policy = 'round_robin'
        self.assertEqual(self.new_conversation(5).assignee_id, self.agent2)

        # Department round_robin cycles its own pointer even when company is manual.
        self.settings.assignment_policy = 'manual'
        self.department.write({'assignment_policy': 'round_robin', 'round_robin_user_id': False})
        order = [self.new_conversation(n).assignee_id for n in (6, 7, 8)]
        self.assertEqual(order, [self.agent, self.agent2, self.agent])
        self.assertEqual(self.department.round_robin_user_id, self.agent)

    def test_department_assignment_policy_respects_availability_and_agent_shifts(self):
        self.settings.assignment_policy = 'manual'
        self.settings.agent_shifts_enabled = True
        self.department.write({'member_ids': [(6, 0, (self.agent | self.agent2).ids)], 'assignment_policy': 'round_robin'})
        self.channel.department_id = self.department
        # agent is outside shift -> only agent2 receives assignments.
        self.env['liwan.inbox.agent']._liwan_write_shifts(self.agent, self.env.company, self._outside_shift())
        self.assertEqual([self.new_conversation(n).assignee_id for n in (1, 2)], [self.agent2, self.agent2])
        # agent2 manually unavailable -> nobody available, stays unassigned.
        self.env['liwan.inbox.agent']._liwan_set_available(self.agent2, self.env.company, False)
        self.assertFalse(self.new_conversation(3).assignee_id)


@tagged('post_install', '-at_install', 'liwan')
class TestFirstResponseAlert(AutomationCase):

    def alerts(self, conversation):
        return self.env['mail.message'].search([
            ('liwan_notification_kind', '=', FIRST_RESPONSE_KIND), ('res_id', '=', conversation.id),
        ])

    def run_cron(self):
        self.env['liwan.inbox.conversation']._liwan_run_first_response_alerts()

    def test_the_assignee_is_alerted_once_per_waiting_period(self):
        self.settings.first_response_alert_minutes = 10
        conversation = self.make_conversation(minutes_ago=15, assignee_id=self.agent.id)
        self.run_cron()
        self.assertEqual(len(self.alerts(conversation)), 1)
        self.assertTrue(conversation.first_response_alerted)
        before = self.alerts(conversation)
        self.run_cron()
        self.assertEqual(self.alerts(conversation), before)

    def test_a_new_waiting_period_is_alerted_again(self):
        self.settings.first_response_alert_minutes = 10
        conversation = self.make_conversation(minutes_ago=60, assignee_id=self.agent.id)
        self.run_cron()
        self.assertTrue(conversation.first_response_alerted)
        self.env['liwan.inbox.message'].create({
            'conversation_id': conversation.id, 'company_id': conversation.company_id.id, 'direction': 'out', 'body': 'Hi',
            'author_id': self.agent.id, 'delivery_state': 'sent', 'date': self.minutes_ago(40),
        })
        self.assertFalse(conversation.first_response_alerted)
        self.assertFalse(conversation.waiting_since)
        self.env['liwan.inbox.message'].create({
            'conversation_id': conversation.id, 'company_id': conversation.company_id.id, 'direction': 'in', 'body': 'And?',
            'delivery_state': 'received', 'date': self.minutes_ago(20),
        })
        self.assertEqual(conversation.waiting_since, self.reload(conversation).waiting_since)
        self.run_cron()
        self.assertTrue(conversation.first_response_alerted)
        self.assertEqual(len(self.alerts(conversation)), 1)

    def test_no_alert_when_off_when_recent_or_when_an_agent_replied(self):
        waiting = self.make_conversation(minutes_ago=15, assignee_id=self.agent.id)
        self.run_cron()
        self.assertFalse(self.alerts(waiting))
        self.settings.first_response_alert_minutes = 30
        self.run_cron()
        self.assertFalse(self.alerts(waiting))
        self.settings.first_response_alert_minutes = 10
        answered = self.make_conversation(minutes_ago=20, assignee_id=self.agent.id)
        self.env['liwan.inbox.message'].create({
            'conversation_id': answered.id, 'company_id': answered.company_id.id, 'direction': 'out', 'body': 'Hi',
            'author_id': self.agent.id, 'delivery_state': 'sent', 'date': self.minutes_ago(5),
        })
        self.run_cron()
        self.assertFalse(self.alerts(answered))
        self.assertTrue(self.alerts(waiting))

    def test_an_unassigned_conversation_alerts_its_department_members(self):
        self.settings.first_response_alert_minutes = 10
        self.department.member_ids = self.agent | self.agent2
        conversation = self.make_conversation(minutes_ago=15, department_id=self.department.id)
        self.run_cron()
        self.assertEqual(
            set(self.alerts(conversation).mapped('liwan_notification_key')),
            {f'{FIRST_RESPONSE_KIND}:{conversation.id}:{user.partner_id.id}' for user in self.agent | self.agent2},
        )

    def alerted_users(self, conversation):
        keys = set(self.alerts(conversation).mapped('liwan_notification_key'))
        return (self.agent | self.agent2).filtered(lambda user: f'{FIRST_RESPONSE_KIND}:{conversation.id}:{user.partner_id.id}' in keys)

    def waiting_pair(self, **values):
        self.settings.first_response_alert_minutes = 10
        self.department.member_ids = self.agent | self.agent2
        return self.make_conversation(minutes_ago=15, department_id=self.department.id, **values)

    def set_available(self, user, available):
        self.env['liwan.inbox.agent']._liwan_set_available(user, self.env.company, available)

    def test_an_available_assignee_is_the_only_one_alerted(self):
        conversation = self.waiting_pair(assignee_id=self.agent.id)
        self.run_cron()
        self.assertEqual(self.alerted_users(conversation), self.agent)

    def test_an_unavailable_assignee_hands_the_alert_to_the_available_peers(self):
        conversation = self.waiting_pair(assignee_id=self.agent.id)
        self.set_available(self.agent, False)
        self.run_cron()
        self.assertEqual(self.alerted_users(conversation), self.agent2)
        self.assertTrue(conversation.first_response_alerted)

    def test_an_unassigned_conversation_alerts_only_the_available_agents(self):
        conversation = self.waiting_pair()
        self.set_available(self.agent2, False)
        self.run_cron()
        self.assertEqual(self.alerted_users(conversation), self.agent)

    def test_assigned_only_alerts_just_the_assignee_even_when_unavailable(self):
        self.settings.visibility_policy = 'assigned_only'
        conversation = self.waiting_pair(assignee_id=self.agent.id)
        self.set_available(self.agent, False)
        self.run_cron()
        self.assertEqual(self.alerted_users(conversation), self.agent)

    def test_assigned_only_hands_the_alert_to_an_available_peer_who_can_assign(self):
        self.settings.visibility_policy = 'assigned_only'
        conversation = self.waiting_pair(assignee_id=self.agent.id)
        self.department.member_ids = self.agent | self.supervisor
        self.set_available(self.agent, False)
        self.run_cron()
        keys = set(self.alerts(conversation).mapped('liwan_notification_key'))
        self.assertEqual(keys, {f'{FIRST_RESPONSE_KIND}:{conversation.id}:{self.supervisor.partner_id.id}'})

    def test_department_policy_hands_the_alert_to_the_available_department_member(self):
        self.settings.visibility_policy = 'department'
        conversation = self.waiting_pair(assignee_id=self.agent.id)
        self.set_available(self.agent, False)
        self.run_cron()
        self.assertEqual(self.alerted_users(conversation), self.agent2)

    def test_an_agent_outside_the_shift_counts_only_while_shifts_are_on(self):
        outside = [{'weekday': (datetime.now(ZoneInfo('Asia/Riyadh')).weekday() + 1) % 7, 'from': '00:00', 'to': '24:00'}]
        self.env['liwan.inbox.agent']._liwan_write_shifts(self.agent, self.env.company, outside)
        conversation = self.waiting_pair(assignee_id=self.agent.id)
        self.run_cron()
        self.assertEqual(self.alerted_users(conversation), self.agent)
        conversation.first_response_alerted = False
        self.settings.agent_shifts_enabled = True
        self.run_cron()
        self.assertEqual(self.alerted_users(conversation), self.agent | self.agent2)
        self.assertEqual(len(self.alerts(conversation)), 2)

    def test_nobody_available_falls_back_to_the_assignee_else_every_agent(self):
        assigned = self.waiting_pair(assignee_id=self.agent.id)
        unassigned = self.waiting_pair()
        self.set_available(self.agent, False)
        self.set_available(self.agent2, False)
        self.run_cron()
        self.assertEqual(self.alerted_users(assigned), self.agent)
        self.assertEqual(self.alerted_users(unassigned), self.agent | self.agent2)
        self.assertTrue(assigned.first_response_alerted and unassigned.first_response_alerted)

    def test_resolved_conversations_and_a_closed_sub_feature_do_not_alert(self):
        self.settings.first_response_alert_minutes = 10
        resolved = self.make_conversation(minutes_ago=15, assignee_id=self.agent.id, state='resolved')
        self.run_cron()
        self.assertFalse(self.alerts(resolved))

    def test_many_recent_conversations_do_not_hide_a_waiting_one(self):
        self.settings.first_response_alert_minutes = 10
        for _index in range(FIRST_RESPONSE_CRON_BATCH + 5):
            self.make_conversation(minutes_ago=2, assignee_id=self.agent.id)
        waiting = self.make_conversation(minutes_ago=15, assignee_id=self.agent.id)
        self.run_cron()
        self.assertEqual(len(self.alerts(waiting)), 1)

    def test_waiting_since_is_the_first_unanswered_message(self):
        conversation = self.make_conversation(minutes_ago=30)
        second = self.env['liwan.inbox.message'].create({
            'conversation_id': conversation.id, 'company_id': conversation.company_id.id, 'direction': 'in', 'body': 'again',
            'delivery_state': 'received', 'date': self.minutes_ago(10),
        })
        self.assertEqual(conversation.waiting_since, conversation.message_ids.filtered(lambda m: m.direction == 'in').sorted('date')[0].date)
        self.env['liwan.inbox.message'].create({
            'conversation_id': conversation.id, 'company_id': conversation.company_id.id, 'direction': 'out', 'body': 'hi',
            'author_id': self.agent.id, 'delivery_state': 'sent', 'date': self.minutes_ago(5),
        })
        self.assertFalse(conversation.waiting_since)
        self.assertTrue(second.exists())

    def add_message(self, conversation, direction, minutes, **values):
        return self.env['liwan.inbox.message'].create({
            'conversation_id': conversation.id, 'company_id': conversation.company_id.id, 'direction': direction, 'body': 'x',
            'delivery_state': 'received' if direction == 'in' else 'sent', 'date': self.minutes_ago(minutes), **values,
        })

    def test_a_survey_answer_never_starts_or_backdates_a_wait(self):
        self.settings.first_response_alert_minutes = 10
        conversation = self.make_conversation(minutes_ago=60, assignee_id=self.agent.id)
        self.add_message(conversation, 'out', 50, author_id=self.agent.id)
        self.add_message(conversation, 'in', 15, selected_option_id='csat_good')
        self.assertFalse(conversation.waiting_since)
        self.run_cron()
        self.assertFalse(self.alerts(conversation))
        question = self.add_message(conversation, 'in', 5)
        self.assertEqual(conversation.waiting_since, question.date)

    def test_the_alert_shows_in_the_bell(self):
        self.settings.first_response_alert_minutes = 10
        conversation = self.make_conversation(minutes_ago=15, assignee_id=self.agent.id)
        self.run_cron()
        self.login(self.agent)
        items = self.get('/api/v1/notifications').json()['items']
        self.assertIn((FIRST_RESPONSE_KIND, conversation.id), {(item['kind'], item.get('conversation_id')) for item in items})


@tagged('post_install', '-at_install', 'liwan')
class TestSatisfactionSurvey(AutomationCase):

    def setUp(self):
        super().setUp()
        self.channel.csat_enabled = True
        self.conversation = self.make_conversation(minutes_ago=30, assignee_id=self.agent.id)
        self.login(self.agent)

    def resolve(self):
        return self.patch_conversation(self.conversation, {'state': 'resolved'})

    def survey(self):
        return self.automated(self.conversation)

    def test_resolving_queues_three_reply_buttons(self):
        self.assertEqual(self.resolve().status_code, 200)
        survey = self.survey()
        self.assertEqual(len(survey), 1)
        self.assertEqual((survey.kind, survey.author_id.id, survey.delivery_state), ('interactive', False, 'queued'))
        self.assertEqual(survey._liwan_interactive(), {
            'type': 'buttons', 'body': self.channel.csat_question, 'header': None, 'footer': None,
            'buttons': [
                {'id': 'csat_good', 'title': self.channel.csat_good}, {'id': 'csat_neutral', 'title': self.channel.csat_neutral},
                {'id': 'csat_bad', 'title': self.channel.csat_bad},
            ],
        })

    def test_the_answer_is_stored_and_neither_reopens_nor_triggers_rules(self):
        self.make_rule(match_kind='any', reply={'body': 'rule reply'}, stop=False)
        self.resolve()
        wa_id = self.conversation.identity_id.address
        answer, _event = self.deliver('', option=('csat_good', 'Great'), wa_id=wa_id)
        self.assertEqual(answer.conversation_id, self.conversation)
        self.assertEqual((self.conversation.state, self.conversation.csat_score), ('resolved', 'good'))
        self.assertEqual(self.conversation.csat_at, answer.date)
        self.assertEqual(len(self.survey()), 1)
        self.assertFalse(self.conversation.unread)
        detail = self.get(f'/api/v1/inbox/conversations/{self.conversation.id}').json()
        self.assertEqual(detail['csat'], {'score': 'good', 'at': answer.date.strftime('%Y-%m-%dT%H:%M:%SZ')})

    def test_the_list_filters_by_score(self):
        self.resolve()
        self.deliver('', option=('csat_bad', 'Bad'), wa_id=self.conversation.identity_id.address)
        other = self.make_conversation(assignee_id=self.agent.id)
        for score, expected in (('bad', [self.conversation.id]), ('good', []), ('neutral', [])):
            items = self.get(f'/api/v1/inbox/conversations?csat={score}').json()['items']
            self.assertEqual([item['id'] for item in items], expected, score)
        self.assertEqual(other.csat_score, False)
        self.assertError(self.get('/api/v1/inbox/conversations?csat=meh'), 422, 'invalid')

    def test_no_survey_when_off_or_outside_the_window_or_for_a_rule_resolution(self):
        self.channel.csat_enabled = False
        self.resolve()
        self.assertFalse(self.survey())
        self.channel.csat_enabled = True
        old = self.make_conversation(minutes_ago=25 * 60, assignee_id=self.agent.id)
        self.assertEqual(self.patch_conversation(old, {'state': 'resolved'}).status_code, 200)
        self.assertFalse(self.automated(old))
        self.make_rule(match_kind='any', reply=None, resolve=True)
        message, _event = self.deliver('done', wa_id='966500003001')
        self.assertFalse(self.automated(message.conversation_id))

    def test_a_second_tap_replaces_the_answer_and_never_reopens_or_runs_rules(self):
        self.make_rule(match_kind='any', reply={'body': 'rule reply'}, stop=False)
        self.resolve()
        wa_id = self.conversation.identity_id.address
        self.deliver('', option=('csat_good', 'Great'), wa_id=wa_id)
        later, _event = self.deliver('', option=('csat_bad', 'Bad'), wa_id=wa_id)
        self.assertEqual((self.conversation.state, self.conversation.csat_score, self.conversation.csat_at), ('resolved', 'bad', later.date))
        self.conversation.state = 'open'
        self.deliver('', option=('csat_neutral', 'Meh'), wa_id=wa_id)
        self.assertEqual((self.conversation.state, self.conversation.csat_score), ('open', 'neutral'))
        self.assertEqual(len(self.survey()), 1)

    def test_a_csat_button_without_a_survey_is_an_ordinary_reply(self):
        self.conversation.state = 'resolved'
        self.deliver('', option=('csat_good', 'Great'), wa_id=self.conversation.identity_id.address)
        self.assertEqual((self.conversation.state, self.conversation.csat_score), ('open', False))
