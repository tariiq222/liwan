# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import date

from odoo import api, fields, models
from odoo.exceptions import ValidationError

from .flow import CHOICE_KINDS
from .normalization import normalize_text, word_tokens

MATCH_KINDS = [
    ('any', 'Any message'), ('contains', 'Contains'), ('exact', 'Exact'), ('starts_with', 'Starts with'),
    ('option', 'Chosen option'), ('flow', 'Submitted form'), ('order', 'Cart order'),
]
HOURS_CONDITIONS = [('any', 'Any time'), ('inside', 'Inside working hours'), ('outside', 'Outside working hours')]
PRIORITIES = [('low', 'Low'), ('normal', 'Normal'), ('high', 'High'), ('urgent', 'Urgent')]
TEXT_MATCHERS = {
    # Whole words or phrases, so "لا" does not match inside "السلام".
    'contains': lambda keyword, text: f' {word_tokens(keyword)} ' in f' {word_tokens(text)} ',
    'exact': lambda keyword, text: keyword == text,
    'starts_with': lambda keyword, text: text.startswith(keyword),
}
# The message kinds whose text a keyword can match: a typed text, or the title of the chosen option.
TEXT_KINDS = ('text', 'interactive')


class LiwanInboxRule(models.Model):
    """An ordered automation rule: when an inbound message matches, reply and/or act on the conversation."""
    _name = 'liwan.inbox.rule'
    _description = 'Customer Messages automation rule'
    _order = 'sequence, id'
    _liwan_scope = 'company'

    company_id = fields.Many2one('res.company', required=True, index=True, ondelete='cascade',
                                 default=lambda self: self.env.company)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    name = fields.Char(required=True)
    channel_id = fields.Many2one('liwan.inbox.channel', index=True, ondelete='cascade')
    match_kind = fields.Selection(MATCH_KINDS, required=True, default='contains')
    keyword_ids = fields.One2many('liwan.inbox.rule.keyword', 'rule_id')
    option_id = fields.Char()
    # The form whose submission triggers the rule (match_kind flow), optionally narrowed to one field answer.
    flow_id = fields.Many2one('liwan.inbox.flow', index=True, ondelete='cascade')
    flow_field_key = fields.Char()
    flow_answer_value = fields.Char()
    hours_condition = fields.Selection(HOURS_CONDITIONS, required=True, default='any')
    stop = fields.Boolean(default=True)
    reply_ids = fields.One2many('liwan.inbox.auto.message', 'rule_id')
    department_id = fields.Many2one('liwan.inbox.department', ondelete='set null')
    assignee_id = fields.Many2one('res.users', ondelete='set null')
    tag_ids = fields.Many2many('liwan.inbox.tag', 'liwan_inbox_rule_tag_rel', 'rule_id', 'tag_id')
    priority = fields.Selection(PRIORITIES)
    resolve = fields.Boolean(default=False)

    def _liwan_set_reply(self, content):
        """Store the reply of the rule (model values; None removes it)."""
        self.ensure_one()
        Auto = self.env['liwan.inbox.auto.message']
        if self.active and content is not None:
            Auto._liwan_check_twilio_content(self._liwan_reply_channels(), content)
        Auto._liwan_upsert(self.reply_ids, {'purpose': 'rule', 'rule_id': self.id}, content)

    def _liwan_reply_channels(self):
        self.ensure_one()
        return self.channel_id or self.flow_id.channel_id or self.env['liwan.inbox.channel'].search([
            ('owner_company_id', '=', self.company_id.id), ('kind', '=', 'whatsapp'), ('connection_id.provider', '=', 'twilio'),
        ])

    @staticmethod
    def _liwan_flow_condition_problem(flow, field_key, answer_value):
        """Return `(field_name, message)` when a form-answer condition is invalid for `flow`, else None."""
        if not field_key and not answer_value:
            return None
        if bool(field_key) != bool(answer_value):
            if field_key:
                return ('flow_answer_value', 'flow_answer_value is required when flow_field_key is set')
            return ('flow_field_key', 'flow_field_key is required when flow_answer_value is set')
        if not flow or not flow.supported:
            return ('flow_field_key', 'flow_field_key does not match an input field of this form')
        field = flow._liwan_input_fields().filtered(lambda f: f.key == field_key)[:1]
        if not field:
            return ('flow_field_key', 'flow_field_key does not match an input field of this form')
        if field.kind in CHOICE_KINDS:
            if answer_value not in field.option_ids.mapped('key'):
                return ('flow_answer_value', 'flow_answer_value must match an option key of this field')
            return None
        if field.kind == 'opt_in':
            if answer_value not in ('true', 'false'):
                return ('flow_answer_value', 'flow_answer_value must be true or false')
            return None
        if field.kind == 'date':
            try:
                valid = len(answer_value) == 10 and date.fromisoformat(answer_value).isoformat() == answer_value
            except ValueError:
                valid = False
            if not valid:
                return ('flow_answer_value', 'flow_answer_value must be a date as YYYY-MM-DD')
            return None
        if field.kind in ('text_input', 'text_area'):
            if not normalize_text(answer_value):
                return ('flow_answer_value', 'flow_answer_value must contain at least one letter, digit, or symbol')
            return None
        return ('flow_field_key', 'flow_field_key does not match a supported input field')

    @api.constrains('match_kind', 'flow_id', 'flow_field_key', 'flow_answer_value')
    def _check_flow(self):
        for rule in self:
            if (rule.match_kind == 'flow') != bool(rule.flow_id):
                raise ValidationError(self.env._('A form rule names its form, and only a form rule does.'))
            if (rule.flow_field_key or rule.flow_answer_value) and rule.match_kind != 'flow':
                raise ValidationError(self.env._('A form field condition can only be set on a form rule.'))
            if rule.flow_field_key or rule.flow_answer_value:
                problem = self._liwan_flow_condition_problem(rule.flow_id, rule.flow_field_key, rule.flow_answer_value)
                if problem:
                    raise ValidationError(problem[1])

    def _liwan_matches_flow_answer(self, flow_answers):
        """Whether `flow_answers` satisfies this rule's `(flow_field_key, flow_answer_value)` condition."""
        self.ensure_one()
        if not flow_answers or self.flow_field_key not in flow_answers:
            return False
        raw = flow_answers[self.flow_field_key]
        if raw is None:
            return False
        field = self.flow_id._liwan_input_fields().filtered(lambda f: f.key == self.flow_field_key)[:1]
        if not field:
            return False
        if field.kind in CHOICE_KINDS:
            if isinstance(raw, list):
                return self.flow_answer_value in raw
            if isinstance(raw, str):
                return raw == self.flow_answer_value
            return False
        if field.kind == 'opt_in':
            if isinstance(raw, bool):
                return ('true' if raw else 'false') == self.flow_answer_value
            if isinstance(raw, str) and raw in ('true', 'false'):
                return raw == self.flow_answer_value
            return False
        if field.kind in ('text_input', 'text_area'):
            return isinstance(raw, str) and normalize_text(raw) == normalize_text(self.flow_answer_value)
        if field.kind == 'date':
            return isinstance(raw, str) and raw == self.flow_answer_value
        return False

    def _liwan_matches(self, text, option_id, inside, flow_id=None, is_order=False, flow_answers=None):
        """Whether the rule fires for an inbound message with this text (None for a file or location), chosen option, submitted form and cart."""
        self.ensure_one()
        if self.hours_condition != 'any' and (self.hours_condition == 'inside') != inside:
            return False
        if self.match_kind == 'any':
            return True
        if self.match_kind == 'order':
            return is_order
        if self.match_kind == 'option':
            return option_id is not None and option_id == self.option_id
        if self.match_kind == 'flow':
            if flow_id is None or flow_id != self.flow_id.id:
                return False
            return True if not self.flow_field_key else self._liwan_matches_flow_answer(flow_answers)
        if text is None:
            return False
        matcher, normalized = TEXT_MATCHERS[self.match_kind], normalize_text(text)
        return any(matcher(keyword.normalized, normalized) for keyword in self.keyword_ids if word_tokens(keyword.value))

    @api.model
    def _liwan_triggered(self, channel, text, option_id, inside, flow_id=None, is_order=False, flow_answers=None):
        """The rules (in order) that fire for a message on `channel`, up to and including the first one that stops."""
        triggered = self.browse()
        rules = self.search([
            ('company_id', '=', channel.owner_company_id.id), '|', ('channel_id', '=', False), ('channel_id', '=', channel.id),
        ])
        for rule in rules:
            if rule._liwan_matches(text, option_id, inside, flow_id=flow_id, is_order=is_order, flow_answers=flow_answers):
                triggered |= rule
                if rule.stop:
                    break
        return triggered


class LiwanInboxRuleKeyword(models.Model):
    """A word or phrase of a rule, kept with its normalized form (what the inbound text is compared with)."""
    _name = 'liwan.inbox.rule.keyword'
    _description = 'Customer Messages rule keyword'
    _order = 'id'
    _liwan_scope = 'company'

    rule_id = fields.Many2one('liwan.inbox.rule', required=True, index=True, ondelete='cascade')
    company_id = fields.Many2one(related='rule_id.company_id', store=True, index=True)
    value = fields.Char(required=True)
    normalized = fields.Char(compute='_compute_normalized', store=True)

    @api.depends('value')
    def _compute_normalized(self):
        for keyword in self:
            keyword.normalized = normalize_text(keyword.value)

    @api.constrains('value')
    def _check_words(self):
        if any(not word_tokens(keyword.value) for keyword in self):
            raise ValidationError(self.env._('A keyword needs at least one letter or digit.'))
