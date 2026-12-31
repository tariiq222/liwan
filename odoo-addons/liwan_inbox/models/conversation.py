# Part of Odoo. See LICENSE file for full copyright and licensing details.
import logging
from collections import defaultdict

from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import ValidationError
from odoo.fields import Domain

from .access_service import ASSIGN, READ
from .batch import process_each
from .constants import (
    CSAT_SCORES,
    MESSAGE_KINDS,
    PREVIEW_LENGTH,
    PURGE_BATCH,
    REPLY_WINDOWS,
    STALE_UPLOAD_AGE,
    TEAM_FEATURE,
    TYPING_THROTTLE,
)
from .notification_types import KINDS

_logger = logging.getLogger(__name__)

BUS_CHANNEL = 'liwan/inbox'
# What an agent edits on a conversation; a change to any of them is a new revision (INB-114).
REVISION_FIELDS = frozenset({'state', 'priority', 'tag_ids', 'assignee_id', 'team_id'})


class LiwanInboxConversation(models.Model):
    _name = 'liwan.inbox.conversation'
    _description = 'Customer Messages conversation'
    _order = 'last_message_at desc nulls last, id desc'  # a conversation with no message yet sorts after every other
    _liwan_scope = 'company'

    company_id = fields.Many2one('res.company', required=True, index=True, ondelete='cascade',
                                 default=lambda self: self.env.company)
    channel_id = fields.Many2one('liwan.inbox.channel', required=True, index=True, ondelete='restrict')
    contact_id = fields.Many2one('liwan.inbox.contact', required=True, index=True, ondelete='restrict')
    identity_id = fields.Many2one('liwan.inbox.contact.identity', required=True, index=True, ondelete='restrict')
    # The conversation's own id at the provider (TikTok names it in every event); set by the first inbound message.
    provider_conversation_id = fields.Char(index=True, copy=False)
    # Whether the customer may be sent an image here (TikTok limits it to some country pairs).
    image_send_capable = fields.Boolean(copy=False)
    # The ad or short link the customer arrived from (D9); a referral says nothing else.
    referral_source = fields.Selection([('ad', 'Ad'), ('short_link', 'Short link')], copy=False)
    referral_ref = fields.Char(copy=False)
    team_id = fields.Many2one('liwan.inbox.team', index=True, ondelete='set null')
    assignee_id = fields.Many2one('res.users', index=True, ondelete='set null')
    state = fields.Selection(
        [('open', 'Open'), ('pending', 'Pending'), ('resolved', 'Resolved'), ('closed', 'Closed')],
        required=True, default='open', index=True,
    )
    priority = fields.Selection(
        [('low', 'Low'), ('normal', 'Normal'), ('high', 'High'), ('urgent', 'Urgent')],
        required=True, default='normal',
    )
    tag_ids = fields.Many2many('liwan.inbox.tag', 'liwan_inbox_conversation_tag_rel', 'conversation_id', 'tag_id')
    # Counts the changes of REVISION_FIELDS; a PATCH names the revision it was made from, so a second editor never overwrites the first.
    revision = fields.Integer(required=True, default=1, copy=False)
    unread = fields.Boolean(default=False)
    message_ids = fields.One2many('liwan.inbox.message', 'conversation_id')
    # Notes are internal, so they never count as the last message or as activity.
    last_message_at = fields.Datetime(compute='_compute_last_message', store=True, index=True)
    last_message_preview = fields.Char(compute='_compute_last_message', store=True)
    # What the last message is (a file without a caption has no preview text, so the list names the file by its kind).
    last_message_kind = fields.Selection(MESSAGE_KINDS, compute='_compute_last_message', store=True)
    last_inbound_at = fields.Datetime(compute='_compute_last_inbound', store=True)
    reply_window_ends_at = fields.Datetime(compute='_compute_last_inbound', store=True)
    # The last typing request (the throttle marker) and whether the outbox still has to send it.
    typing_requested_at = fields.Datetime(copy=False)
    typing_pending = fields.Boolean(default=False, index=True, copy=False)
    # Automation: when the away message was last sent, since when the customer waits for an agent (null once an
    # agent replied), whether that wait was already alerted (reset by the next agent reply), and the customer's
    # answer to the satisfaction survey.
    away_sent_at = fields.Datetime(copy=False)
    waiting_since = fields.Datetime(compute='_compute_waiting_since', store=True, index=True)
    # Whether the wait passed the company's first-response threshold: computed on read from the setting, never stored.
    waiting_overdue = fields.Boolean(compute='_compute_waiting_overdue')
    first_response_alerted = fields.Boolean(default=False, copy=False)
    csat_score = fields.Selection([('good', 'Good'), ('neutral', 'Neutral'), ('bad', 'Bad')], copy=False, index=True)
    csat_at = fields.Datetime(copy=False)

    _one_open_per_identity = models.UniqueIndex(
        "(channel_id, identity_id) WHERE state != 'closed'",
        'A customer has one open conversation per channel.',
    )
    # The list page of a company in `_order`: the page is read off the index instead of sorting every conversation.
    _liwan_list_idx = models.Index('(company_id, last_message_at DESC NULLS LAST, id DESC)')

    def write(self, vals):
        watched = [name for name in REVISION_FIELDS if name in vals] if 'revision' not in vals else []
        before = self._revision_values(watched)
        result = super().write(vals)
        # Only a real change is a new revision: saving the values a conversation already has must not stale another editor.
        changed = [record_id for record_id, values in before.items() if values != self._revision_values(watched, record_id)[record_id]]
        if changed:
            self.env.cr.execute('UPDATE liwan_inbox_conversation SET revision = revision + 1 WHERE id IN %s', [tuple(changed)])
            self.invalidate_recordset(['revision'])
        return result

    def _revision_values(self, names, only=None):
        """The watched values of each saved conversation (relations as sorted ids), to compare before and after a write."""
        records = self.browse(only) if only else self
        return {
            record.id: {name: tuple(sorted(record[name].ids)) if record._fields[name].relational else record[name] for name in names}
            for record in records if record.id
        } if names else {}

    @api.depends('message_ids.direction', 'message_ids.date', 'message_ids.body', 'message_ids.kind')
    def _compute_last_message(self):
        for conversation in self:
            customer_visible = conversation.message_ids.filtered(lambda message: message.direction != 'note')
            # The newest message without sorting the whole thread: `max` keeps the first of equal keys and
            # the pair (date, id) breaks the tie the same way the old sort did.
            last = max(customer_visible, key=lambda message: (message.date, message.id), default=None)
            conversation.last_message_at = last.date if last else False
            conversation.last_message_preview = ' '.join((last._liwan_caption() or '').split())[:PREVIEW_LENGTH] if last else False
            conversation.last_message_kind = last.kind if last else False

    @api.depends('message_ids.direction', 'message_ids.date', 'channel_id.kind')
    def _compute_last_inbound(self):
        for conversation in self:
            inbound = conversation.message_ids.filtered(lambda message: message.direction == 'in')
            last = max(inbound.mapped('date'), default=False)
            conversation.last_inbound_at = last
            conversation.reply_window_ends_at = (
                last + REPLY_WINDOWS[conversation.channel_id.kind] if last else False
            )

    @api.depends('message_ids.direction', 'message_ids.date', 'message_ids.author_id', 'message_ids.selected_option_id')
    def _compute_waiting_since(self):
        for conversation in self:
            messages = conversation.message_ids
            last_reply = max(messages.filtered(lambda m: m.direction == 'out' and m.author_id).mapped('date'), default=False)
            # A survey answer (tapping a csat_* button) asks for nothing: it never starts or backdates a wait.
            waiting = messages.filtered(
                lambda m: m.direction == 'in' and m.selected_option_id not in CSAT_SCORES and (not last_reply or m.date > last_reply),
            )
            conversation.waiting_since = min(waiting.mapped('date'), default=False)

    @api.depends('waiting_since', 'company_id')
    def _compute_waiting_overdue(self):
        now = fields.Datetime.now()
        Settings = self.env['liwan.inbox.settings']
        minutes = {company: Settings._liwan_alert_minutes(company) for company in self.company_id}
        for conversation in self:
            threshold = minutes[conversation.company_id]
            conversation.waiting_overdue = bool(
                threshold and conversation.waiting_since and conversation.waiting_since <= now - relativedelta(minutes=threshold),
            )

    def _liwan_latest_inbound(self):
        """The newest inbound message the provider knows (a read receipt or typing call names it)."""
        inbound = self.message_ids.filtered(lambda message: message.direction == 'in' and message.provider_message_id)
        return inbound.sorted(lambda message: (message.date, message.id))[-1:]

    def _liwan_replied_since(self, moment):
        """True when an agent reply was queued at or after `moment`: that reply ends the typing it followed."""
        return any(message.direction == 'out' and message.date >= moment for message in self.message_ids)

    def _liwan_request_read_receipt(self):
        """Queue the read receipt of the newest inbound message; older ones are read with it."""
        self._liwan_latest_inbound()._liwan_request_read_receipt()

    def _liwan_request_typing(self):
        """Record that an agent is typing; the outbox shows it to the customer. Throttled, inside the window only."""
        self.ensure_one()
        now = fields.Datetime.now()
        window_open = self.reply_window_ends_at and now <= self.reply_window_ends_at
        throttled = self.typing_requested_at and now - self.typing_requested_at < TYPING_THROTTLE
        if not self._liwan_latest_inbound() or not window_open or throttled:
            return
        channel = self.channel_id
        if self.state == 'closed' or channel.state == 'disabled' or channel.kind not in channel._liwan_open_kinds() or (
            channel.kind == 'whatsapp' and not channel._liwan_route().send
        ):
            return
        self.write({'typing_requested_at': now, 'typing_pending': True})
        self.env['liwan.inbox.message']._liwan_wake_outbox()

    @api.constrains('company_id', 'team_id', 'tag_ids')
    def _check_lists_of_own_company(self):
        """The team and the tags of a conversation belong to its company, never to another company of the same user."""
        for conversation in self:
            if (conversation.team_id.company_id | conversation.tag_ids.company_id) - conversation.company_id:
                raise ValidationError(self.env._('The team and tags of a conversation belong to its own company.'))

    @api.constrains('state')
    def _check_single_open(self):
        for conversation in self.filtered(lambda c: c.state != 'closed'):
            clash = self.search_count([
                ('id', '!=', conversation.id), ('channel_id', '=', conversation.channel_id.id),
                ('identity_id', '=', conversation.identity_id.id), ('state', '!=', 'closed'),
            ])
            if clash:
                raise ValidationError(self.env._('This customer already has an open conversation on the channel.'))

    # visibility

    @api.model
    def _liwan_visible_domain(self, user=None):
        """The one definition of which conversations `user` may see: each company in scope by its own policy.

        Every company of the request's scope contributes one clause that carries its own read capability and its own
        policy, so the policy of one company never decides another company's rows and the working company never widens
        the scope.
        """
        user = user or self.env.user
        companies = self.env['res.company'].browse(self.env['liwan.access.service']._liwan_pinned_company_ids())
        return Domain.OR(self._liwan_company_visible_domain(user, company) for company in companies)

    @api.model
    def _liwan_company_visible_domain(self, user, company):
        """`user`'s own rows of `company`: readable there, and visible by that company's own policy.

        The read capability, the assign capability and the policy are all resolved in `company` itself. While the team
        module is off the inbox is one shared box (owner decision 2026-12-31): the `team` policy hides nothing, and
        `assigned_only`, which names no team, keeps working. An unpaid or expired tenant still has the module.
        """
        service = self.env['liwan.access.service']
        if not service._liwan_has_capability(user, READ, company=company):
            return Domain.FALSE
        policy = 'all' if service._liwan_has_capability(user, ASSIGN, company=company) else (
            self.env['liwan.inbox.settings']._liwan_read_for_company(company).visibility_policy
        )
        if policy == 'team' and not self.env['liwan.entitlement.service']._liwan_feature_included(TEAM_FEATURE):
            policy = 'all'
        mine = Domain('assignee_id', '=', user.id)
        if policy == 'all':
            predicate = Domain.TRUE
        elif policy == 'assigned_only':
            predicate = mine
        else:
            predicate = (
                mine
                | Domain('team_id.member_ids', 'in', [user.id])
                | (Domain('assignee_id', '=', False) & Domain('team_id', '=', False))
            )
        return Domain('company_id', '=', company.id) & predicate

    @api.model
    def _liwan_search_visible(self, domain=(), **kwargs):
        return self.search(Domain.AND([Domain(list(domain)), self._liwan_visible_domain()]), **kwargs)

    @api.model
    def _liwan_count_visible(self, domain=()):
        return self.search_count(Domain.AND([Domain(list(domain)), self._liwan_visible_domain()]))

    def _liwan_notify_bus(self):
        """Tell every user who may see the conversations that they changed: one notification per user, with their ids.

        The payload names ids only, never content. A user gets one message for the whole batch, and each conversation
        is filtered by the clause of its own company, so a reader is checked once per company and never once per
        conversation.
        """
        bus = self.env['bus.bus']
        readers = self.env.ref('liwan_inbox.group_cap_inbox_conversations_read').all_user_ids.filtered('active')
        audience = defaultdict(set)
        by_company = defaultdict(list)
        for conversation in self:
            by_company[conversation.company_id].append(conversation.id)
        for company, conversation_ids in by_company.items():
            scoped = self.browse(conversation_ids).with_company(company)
            for user in readers:
                clause = scoped._liwan_company_visible_domain(user, company)
                if clause == Domain.FALSE:  # no read capability there: nothing can match, so skip the search
                    continue
                visible = scoped.filtered_domain(clause)
                if visible:
                    audience[user.partner_id] |= set(visible.ids)
        for partner, conversation_ids in audience.items():
            bus._sendone(partner, BUS_CHANNEL, {'event': 'conversation', 'ids': sorted(conversation_ids)})

    # maintenance (cron)

    @api.model
    def _liwan_idle_domain(self, cutoff):
        """The conversations idle since `cutoff`: by their last message, or by their creation when none has arrived yet.

        A conversation a TikTok referral opened before the customer's first message has no message date to age by.
        """
        return Domain('last_message_at', '<', cutoff) | (Domain('last_message_at', '=', False) & Domain('create_date', '<', cutoff))

    @api.model
    def _liwan_run_maintenance(self):
        """Close idle conversations, purge data past retention and delete processed events."""
        now = fields.Datetime.now()
        for company in self.env['res.company'].search([]):
            settings = self.env['liwan.inbox.settings']._get_for_company(company)
            if settings.auto_close_hours:
                idle = self.search(Domain.AND([
                    Domain([('company_id', '=', company.id), ('state', '!=', 'closed')]),
                    self._liwan_idle_domain(now - relativedelta(hours=settings.auto_close_hours)),
                ]))
                self.env['liwan.inbox.conversation.cycle']._liwan_end_for(idle, 'auto_closed')
                idle.write({'state': 'closed'})
            self._liwan_purge_expired(company, now - relativedelta(months=settings.retention_months))
            self.env['liwan.inbox.report.build']._liwan_purge(company, now)
        self.env['liwan.inbox.event']._liwan_purge_processed(now)
        self._liwan_purge_stale_uploads(now)
        self.env['liwan.inbox.channel']._liwan_purge_alerts(now)

    @api.model
    def _liwan_purge_stale_uploads(self, now):
        """Delete files uploaded to a conversation (for a reply) or loose (a template or campaign header file) that nothing ever used."""
        self.env['ir.attachment'].search([
            '|', ('res_model', '=', self._name),
            '&', ('res_model', 'in', ('liwan.inbox.template', 'liwan.inbox.campaign')), ('res_id', '=', 0),
            ('create_date', '<', now - STALE_UPLOAD_AGE),
        ], limit=PURGE_BATCH).unlink()

    @api.model
    def _liwan_purge_expired(self, company, cutoff):
        """Delete the company's events and marketing data past `cutoff`, and its conversations idle since then.

        The conversations go one savepoint each (`process_each`, which also stops at the cron's time budget), so
        a pass deletes at most `PURGE_BATCH` of them and the next one continues.
        """
        self.env['liwan.inbox.event']._liwan_purge_unprocessed(company, cutoff)
        expired = self.search(
            Domain.AND([Domain('company_id', '=', company.id), self._liwan_idle_domain(cutoff)]), limit=PURGE_BATCH,
        )
        process_each(expired, lambda conversation: conversation._liwan_purge_conversation(), self._liwan_purge_failed)
        self.env['liwan.inbox.campaign']._liwan_purge_marketing(company, cutoff)

    def _liwan_purge_conversation(self):
        """Delete one idle conversation with its bell rows and attachments (its messages follow the conversation)."""
        self.ensure_one()
        self.env['mail.message'].search([
            ('liwan_notification_kind', 'in', KINDS), ('liwan_inbox_conversation_id', '=', self.id),
        ]).unlink()
        self.env['ir.attachment'].search([
            '|', '&', ('res_model', '=', 'liwan.inbox.message'), ('res_id', 'in', self.message_ids.ids),
            '&', ('res_model', '=', self._name), ('res_id', '=', self.id),
        ]).unlink()
        self.unlink()

    @api.model
    def _liwan_purge_failed(self, conversation, error):
        _logger.warning('purge of conversation %s failed: %s', conversation.id, type(error).__name__)
