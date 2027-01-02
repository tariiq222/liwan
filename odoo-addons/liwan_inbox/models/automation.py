# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The automation engine: runs once per inbound message, inside inbound processing, in the same transaction."""
from datetime import timedelta
from functools import partial

from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import ValidationError

from .abstract_interactive import COMMERCE_TYPES
from .access_service import REPLY
from .constants import (
    AGENT_ACTIVE_WINDOW,
    AUTOMATED_RATE_WINDOW,
    AUTOMATION_FEATURE,
    CSAT_SCORES,
    MAX_AUTOMATED_PER_HOUR,
    REPLY_WINDOWS,
)
from .rule import TEXT_KINDS
from .settings import MANUAL_ASSIGNMENT
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

# The system notes that tell agents what the automation did (the thread shows them without an author).
NOTE_WELCOME = 'رد آلي: رسالة الترحيب'
NOTE_AWAY = 'رد آلي: رسالة خارج أوقات الدوام'
NOTE_RULE_REPLY = 'رد آلي: القاعدة «%s»'
NOTE_TEAM = 'القاعدة «%s» حوّلت المحادثة إلى الفريق «%s»'
NOTE_UNASSIGNED_TRANSFER = 'أُلغي إسناد المحادثة من %s بعد نقلها إلى الفريق «%s» لإعادة توزيعها'
NOTE_ASSIGNEE = 'القاعدة «%s» أسندت المحادثة إلى %s'
NOTE_ASSIGNEE_SKIPPED = 'القاعدة «%s» لم تسند المحادثة إلى %s لأنه غير متاح أو لم يعد يملك صلاحية الرد في هذه الشركة'
NOTE_TAGS = 'القاعدة «%s» أضافت الوسوم: %s'
NOTE_PRIORITY = 'القاعدة «%s» ضبطت الأولوية: %s'
NOTE_PRIORITY_LABELS = {'low': 'منخفضة', 'normal': 'عادية', 'high': 'عالية', 'urgent': 'عاجلة'}
NOTE_RESOLVE = 'القاعدة «%s» حلّت المحادثة'
NOTE_LIMIT = 'لم يُرسل الرد الآلي لأن حد الرسائل الصادرة للاشتراك قد بلغ'
NOTE_NO_CATALOG = 'لم تُرسل رسالة المنتجات الآلية: لا كتالوج متصل بالقناة أو أحد المنتجات غير متاح'
NOTE_ASSIGNED = 'سياسة الإسناد الآلي أسندت المحادثة إلى %s'
NOTE_FLOW_UNAVAILABLE = 'لم يُرسل النموذج «%s» لأنه غير متاح'


class LiwanInboxAutomation(models.AbstractModel):
    _name = 'liwan.inbox.automation'
    _description = 'Customer Messages automation engine'
    _liwan_scope = 'global'

    # entry points (inbound processing)

    @api.model
    def _liwan_record_csat(self, conversation, message):
        """Store a customer's answer to a survey asked in this conversation (the latest answer wins).

        True when `message` is one: it never reopens the conversation and runs no rule, whenever it is tapped.
        """
        score = CSAT_SCORES.get(message.selected_option_id)
        if not score:
            return False
        asked = self.env['liwan.inbox.message.option'].search_count([
            ('option_id', '=', message.selected_option_id), ('message_id.conversation_id', '=', conversation.id),
            ('message_id.automated', '=', True),
        ])
        if not asked:
            return False
        conversation.write({'csat_score': score, 'csat_at': message.date})
        self.env['liwan.inbox.conversation.cycle']._liwan_record_csat(conversation, score, message.date)
        message.automation_done = True
        return True

    @api.model
    def _liwan_run(self, conversation, message):
        """Welcome or away message and the rules (automation module), then the auto-assignment, for one inbound message."""
        if message.automation_done:
            return
        message.automation_done = True
        if fields.Datetime.now() - message.date > REPLY_WINDOWS[conversation.channel_id.kind]:
            return  # an old message (a late delivery) is never answered
        settings = self.env['liwan.inbox.settings']._get_for_company(conversation.company_id)
        entitlement = self.env['liwan.entitlement.service']
        if entitlement._liwan_feature_write(AUTOMATION_FEATURE):
            self._liwan_answer(conversation, message, settings)
        if entitlement._liwan_inbox_distribution_acts():
            self._liwan_auto_assign(conversation, settings)

    @api.model
    def _liwan_answer(self, conversation, message, settings):
        """Send the welcome or away message, then apply the triggered rules in order."""
        inside = settings._liwan_is_open(message.date, conversation.team_id)
        if message.kind != 'flow_response':
            self._liwan_greet(conversation, message, inside)
        text = message.body if message.kind in TEXT_KINDS else None
        submission = message.flow_submission_ids[:1]
        rules = self.env['liwan.inbox.rule']._liwan_triggered(
            conversation.channel_id, text, message.selected_option_id or None, inside,
            flow_id=submission.flow_id.id or None, is_order=message.kind == 'order',
            flow_answers=submission._liwan_answer_map() if submission else None,
        )
        agent_active = self._liwan_agent_active(conversation, message.date)
        for rule in rules:
            self._liwan_apply_rule(conversation, message, rule, agent_active)

    @api.model
    def _liwan_dry_run(self, channel, text, option_id, at, flow_id=None, flow_answers=None):
        """(inside working hours, the greeting, the rules) for a customer message (or form answer) on `channel`; writes nothing."""
        settings = self.env['liwan.inbox.settings']._get_for_company(channel.owner_company_id)
        inside = settings._liwan_is_open(at or fields.Datetime.now(), channel.team_id)
        greeting = self._liwan_greeting(channel, inside, away_due=True, welcome_due=True)
        return inside, greeting, self.env['liwan.inbox.rule']._liwan_triggered(
            channel, text, option_id, inside, flow_id, flow_answers=flow_answers,
        )

    # welcome and away

    @api.model
    def _liwan_greeting(self, channel, inside, away_due, welcome_due):
        """'away', 'welcome' or None: the automatic message the channel sends before the rules (away suppresses welcome)."""
        if channel.kind == 'tiktok':
            welcome_due = False  # TikTok sends its own WELCOME_MESSAGE there (D10)
        if not inside and channel.away_enabled and channel._liwan_auto_message('away'):
            return 'away' if away_due else None
        if channel.welcome_enabled and channel._liwan_auto_message('welcome') and welcome_due:
            return 'welcome'
        return None

    @api.model
    def _liwan_greet(self, conversation, message, inside):
        channel = conversation.channel_id
        away_sent = conversation.away_sent_at
        away_due = not away_sent or message.date >= away_sent + relativedelta(hours=channel.away_repeat_hours)
        kind = self._liwan_greeting(channel, inside, away_due, self._liwan_welcome_due(conversation, message))
        if not kind:
            return
        if self._liwan_send(conversation, message, channel._liwan_auto_message(kind), NOTE_AWAY if kind == 'away' else NOTE_WELCOME) \
                and kind == 'away':
            conversation.away_sent_at = message.date

    @api.model
    def _liwan_welcome_due(self, conversation, message):
        """A new conversation, or one whose previous message is at least `welcome_idle_days` old."""
        earlier = conversation.message_ids.filtered(lambda other: other.direction != 'note' and other.id != message.id)
        if not earlier:
            return True
        idle_days = conversation.channel_id.welcome_idle_days
        return bool(idle_days) and message.date - max(earlier.mapped('date')) >= timedelta(days=idle_days)

    # sending and guards

    @api.model
    def _liwan_agent_active(self, conversation, moment):
        """True when an agent replied in the last minutes: the conversation is being handled, rules stay quiet."""
        return bool(self.env['liwan.inbox.message'].search_count([
            ('conversation_id', '=', conversation.id), ('direction', '=', 'out'), ('author_id', '!=', False),
            ('automated', '=', False), ('date', '>=', moment - AGENT_ACTIVE_WINDOW),
        ]))

    @api.model
    def _liwan_send(self, conversation, message, auto_message, note):
        """Queue `auto_message` as an automated reply to `message` and note why. False when a guard or the limit skipped it."""
        channel = conversation.channel_id
        if channel.kind not in channel._liwan_open_kinds():
            return False
        Message = self.env['liwan.inbox.message']
        values = auto_message._liwan_message_values()
        flow = self.env['liwan.inbox.flow'].browse(values.get('flow_id'))
        if values.get('interactive_type') == 'flow' and not flow._liwan_sendable_in(channel):
            Message._liwan_post_system_note(conversation, NOTE_FLOW_UNAVAILABLE % (flow.name or ''))
            return False
        recent = Message.search_count([
            ('conversation_id', '=', conversation.id), ('direction', '=', 'out'), ('automated', '=', True),
            ('date', '>=', message.date - AUTOMATED_RATE_WINDOW),
        ])
        if recent >= MAX_AUTOMATED_PER_HOUR:
            return False
        try:
            with self.env.cr.savepoint():
                Message._liwan_queue_automated(conversation, values)
        except LiwanAccessRule:
            Message._liwan_post_system_note(conversation, NOTE_LIMIT)
            return False
        except ValidationError as error:
            if auto_message.interactive_type in COMMERCE_TYPES:
                Message._liwan_post_system_note(conversation, NOTE_NO_CATALOG)
            elif channel._liwan_is_twilio():
                Message._liwan_post_system_note(
                    conversation, self.env._('Twilio did not queue the automatic reply: %s', str(error)),
                )
            return False
        Message._liwan_post_system_note(conversation, note)
        return True

    # rules

    @api.model
    def _liwan_apply_rule(self, conversation, message, rule, agent_active):
        """Reply and act as `rule` says. In one shared box its stored assignee and team are kept and do nothing."""
        note = partial(self.env['liwan.inbox.message']._liwan_post_system_note, conversation)
        teams_act = self.env['liwan.entitlement.service']._liwan_inbox_teams_act()
        if rule.reply_ids and not agent_active:
            self._liwan_send(conversation, message, rule.reply_ids, NOTE_RULE_REPLY % rule.name)
        values = {}
        if teams_act and rule.assignee_id:
            if self._liwan_can_take(rule.assignee_id, conversation):
                values['assignee_id'] = rule.assignee_id.id
                note(NOTE_ASSIGNEE % (rule.name, rule.assignee_id.name))
            else:
                note(NOTE_ASSIGNEE_SKIPPED % (rule.name, rule.assignee_id.name))
        if teams_act and rule.team_id:
            values['team_id'] = rule.team_id.id
            note(NOTE_TEAM % (rule.name, rule.team_id.name))
            if (
                'assignee_id' not in values
                and rule.team_id != conversation.team_id
                and conversation.assignee_id
                and rule.team_id.member_ids
                and conversation.assignee_id not in rule.team_id.member_ids
            ):
                values['assignee_id'] = False
                note(NOTE_UNASSIGNED_TRANSFER % (conversation.assignee_id.name, rule.team_id.name))
        if rule.tag_ids:
            values['tag_ids'] = [(4, tag.id) for tag in rule.tag_ids]
            note(NOTE_TAGS % (rule.name, '، '.join(rule.tag_ids.mapped('name'))))
        if rule.priority:
            values['priority'] = rule.priority
            note(NOTE_PRIORITY % (rule.name, NOTE_PRIORITY_LABELS[rule.priority]))
        if rule.resolve:
            values['state'] = 'resolved'
            note(NOTE_RESOLVE % rule.name)
        if values:
            previous = conversation.assignee_id
            conversation.write(values)
            if conversation.assignee_id != previous:
                conversation._liwan_notify_assigned()

    @api.model
    def _liwan_can_take(self, user, conversation):
        """True when `user` is active, still holds the reply capability in the conversation's company (a rule stores the user, not
        the grant) and is effectively available there now."""
        company = conversation.company_id
        return (
            user.active and self.env['liwan.access.service']._liwan_has_capability(user, REPLY, company=company)
            and bool(self.env['liwan.inbox.agent']._liwan_available_agents(user, company))
        )

    # auto-assignment

    @api.model
    def _liwan_auto_assign(self, conversation, settings):
        """Give an unassigned conversation to an agent by the team's or company's policy (round robin or fewest open).

        In one shared box the policy and the turn are the company's: a team stored on the conversation does nothing.
        """
        teams_act = self.env['liwan.entitlement.service']._liwan_inbox_teams_act()
        team = conversation.team_id if teams_act else conversation.team_id.browse()
        policy = team.assignment_policy or settings.assignment_policy
        if conversation.assignee_id or policy == MANUAL_ASSIGNMENT or conversation.state != 'open':
            return
        agents = self.env['liwan.inbox.agent']._liwan_available_agents(conversation._liwan_agents(), conversation.company_id).sorted('id')
        if not agents:
            return
        holder = team or settings
        if policy == 'round_robin':
            pointer = holder.round_robin_user_id
            chosen = next((agent for agent in agents if pointer and agent.id > pointer.id), agents[0])
            holder.round_robin_user_id = chosen
        else:
            chosen = min(agents, key=lambda agent: (self._liwan_open_count(agent, conversation.company_id), agent.id))
        conversation.assignee_id = chosen
        self.env['liwan.inbox.message']._liwan_post_system_note(conversation, NOTE_ASSIGNED % chosen.name)
        conversation._liwan_notify_assigned()

    @api.model
    def _liwan_open_count(self, agent, company):
        return self.env['liwan.inbox.conversation'].search_count([
            ('company_id', '=', company.id), ('assignee_id', '=', agent.id), ('state', 'in', ('open', 'pending')),
        ])
