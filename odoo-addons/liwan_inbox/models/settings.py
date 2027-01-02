# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import ValidationError

from .constants import AUTOMATION_FEATURE, DEFAULT_TIMEZONE, TEAM_FEATURE
from .hours_text import hours_sentence
from .presets import PRESETS, fill_hours

VISIBILITY_POLICIES = [
    ('assigned_only', 'Assigned conversations only'),
    ('team', 'Own team and unassigned'),
    ('all', 'All conversations'),
]
MANUAL_ASSIGNMENT = 'manual'
ALERT_OFF_MINUTES = 0
ASSIGNMENT_POLICIES = [
    (MANUAL_ASSIGNMENT, 'Manual'),
    ('round_robin', 'Round robin'),
    ('least_open', 'Fewest open conversations'),
]
UNAVAILABLE_RELEASES = [
    ('keep', 'Keep the conversations'),
    ('release', 'Release the open conversations'),
]
# The settings that act only while a module is writable: that module and the setting's model default, which is always accepted.
# `assignment_policy` is not one: it acts with the teams and in the shared box (`_liwan_inbox_distribution_acts`), so wherever
# the settings are writable.
FEATURE_SETTINGS = {
    'first_response_alert_minutes': (AUTOMATION_FEATURE, ALERT_OFF_MINUTES),
    'agent_shifts_enabled': (TEAM_FEATURE, False),
    'unavailable_release': (TEAM_FEATURE, 'keep'),
}
# The settings a sector preset leaves as they are while the team module is off.
PRESET_TEAM_SETTINGS = ('assignment_policy', 'agent_shifts_enabled', 'unavailable_release')
MAX_AUTO_CLOSE_HOURS = 720
MAX_ALERT_MINUTES = 1440
MAX_RETENTION_MONTHS = 120
MIN_REPORT_RETENTION_MONTHS = 12


class LiwanInboxSettings(models.Model):
    """One row per company; created on first use with the stated defaults."""
    _name = 'liwan.inbox.settings'
    _description = 'Customer Messages settings'
    _liwan_scope = 'company'
    _liwan_approval_fields = frozenset({'visibility_policy'})

    company_id = fields.Many2one('res.company', required=True, index=True, ondelete='cascade',
                                 default=lambda self: self.env.company)
    visibility_policy = fields.Selection(VISIBILITY_POLICIES, required=True, default='team')
    auto_close_hours = fields.Integer(default=72, help='Idle hours before a conversation closes; 0 never closes.')
    retention_months = fields.Integer(default=24)
    applied_preset_ids = fields.One2many('liwan.inbox.applied.preset', 'settings_id')
    # Working hours: weekly ranges and holidays (local dates) in a timezone; no ranges means always open.
    hours_timezone = fields.Char(required=True, default=DEFAULT_TIMEZONE)
    hours_range_ids = fields.One2many('liwan.inbox.hours.range', 'settings_id')
    holiday_ids = fields.One2many('liwan.inbox.hours.holiday', 'settings_id')
    assignment_policy = fields.Selection(ASSIGNMENT_POLICIES, required=True, default=MANUAL_ASSIGNMENT)
    # Agent availability: with shifts on, an agent is available only inside their own weekly ranges (none means always);
    # `release` takes the open conversations off an agent who is switched to unavailable.
    agent_shifts_enabled = fields.Boolean(default=False)
    unavailable_release = fields.Selection(UNAVAILABLE_RELEASES, required=True, default='keep')
    # The agent who got the last conversation distributed without a team (the round robin pointer).
    round_robin_user_id = fields.Many2one('res.users', ondelete='set null')
    # How long the daily report rows are kept, and the timezone they were built in (a change rebuilds them).
    report_retention_months = fields.Integer(default=36)
    reports_built_timezone = fields.Char()
    first_response_alert_minutes = fields.Integer(default=ALERT_OFF_MINUTES, help='Minutes a customer may wait for a first reply; 0 turns the alert off.')

    _company_unique = models.Constraint('UNIQUE(company_id)', 'A company has one inbox settings row.')

    @api.constrains('auto_close_hours', 'retention_months', 'first_response_alert_minutes')
    def _check_ranges(self):
        for settings in self:
            if not 0 <= settings.first_response_alert_minutes <= MAX_ALERT_MINUTES:
                raise ValidationError(self.env._(
                    'first_response_alert_minutes must be between 0 and %(max)s', max=MAX_ALERT_MINUTES,
                ))
            if not 0 <= settings.auto_close_hours <= MAX_AUTO_CLOSE_HOURS:
                raise ValidationError(self.env._('auto_close_hours must be between 0 and %(max)s', max=MAX_AUTO_CLOSE_HOURS))
            if not 1 <= settings.retention_months <= MAX_RETENTION_MONTHS:
                raise ValidationError(self.env._('retention_months must be between 1 and %(max)s', max=MAX_RETENTION_MONTHS))

    @api.constrains('report_retention_months')
    def _check_report_retention(self):
        for settings in self:
            if not MIN_REPORT_RETENTION_MONTHS <= settings.report_retention_months <= MAX_RETENTION_MONTHS:
                raise ValidationError(self.env._(
                    'report_retention_months must be between %(min)s and %(max)s',
                    min=MIN_REPORT_RETENTION_MONTHS, max=MAX_RETENTION_MONTHS,
                ))

    @api.model
    def _get_for_company(self, company=None):
        company = company or self.env.company
        settings = self.search([('company_id', '=', company.id)], limit=1)
        return settings or self.create({'company_id': company.id})

    @api.model
    def _liwan_read_for_company(self, company=None):
        """The company's row, or an unsaved one at the stated defaults when it has none yet. Never writes."""
        company = company or self.env.company
        return self.search([('company_id', '=', company.id)], limit=1) or self.new({'company_id': company.id})

    @api.model
    def _liwan_alert_minutes(self, company):
        """Minutes a customer may wait for a first reply in `company`; 0 when the alert is off or the automation feature is not writable."""
        if not self.env['liwan.entitlement.service']._liwan_feature_write(AUTOMATION_FEATURE):
            return ALERT_OFF_MINUTES
        return self._liwan_read_for_company(company).first_response_alert_minutes

    def _liwan_is_open(self, at, team=None):
        """Whether the UTC moment `at` is inside the working hours that apply: the team's while teams act, else the company's."""
        self.ensure_one()
        team_hours = team and team.hours_own and self.env['liwan.entitlement.service']._liwan_inbox_teams_act()
        owner = team if team_hours else self
        return self.env['liwan.inbox.working.hours']._liwan_is_open(owner, at)

    def _liwan_apply_preset(self, key, automation=True, flows=False, team=True):
        """Create the missing teams, tags and canned replies of a sector preset the first time, set its policy and fill its
        opt-out keywords and empty confirmation replies.

        The preset is recorded as applied, so a later application does not bring back items the company renamed or deleted.

        `automation` also fills the channels' welcome and away messages and adds the menu rules, on the first application
        that has it: a sector applied without the automation module, or by someone who may not write it, gets them later;
        `flows` adds the sector's missing starter forms to the channels as drafts, whenever it is asked for. Without `team` no
        team is created or named by a rule, and the distribution and availability settings keep their values.
        """
        self.ensure_one()
        preset = self._liwan_preset(key)
        applied = self.applied_preset_ids.filtered(lambda row: row.key == key)
        if not applied:
            self._liwan_seed_preset_items(preset, team)
        self.write({name: value for name, value in preset.get('settings', {}).items() if team or name not in PRESET_TEAM_SETTINGS})
        if not applied:
            applied = applied.create({'settings_id': self.id, 'key': key})
            self._liwan_fill_campaigns(preset.get('campaigns', {}))
        if automation and not applied.automation_created:
            self._liwan_seed_automation(preset.get('automation', {}), team)
            applied.automation_created = True
        if flows:
            self.env['liwan.inbox.flow']._liwan_seed_starters(self.company_id, key)
        return self

    def _liwan_preset(self, key):
        """The sector preset with the company's working hours written into its texts."""
        self.ensure_one()
        ranges = [(row.weekday, row.start_minute, row.end_minute) for row in self.hours_range_ids]
        return fill_hours(PRESETS[key], hours_sentence(ranges))

    def _liwan_preset_preview(self, key):
        """What applying the sector preset would add or set: the preset itself and, per item, whether the company already has it."""
        self.ensure_one()
        preset = self._liwan_preset(key)
        company = [('company_id', '=', self.company_id.id)]
        Rule = self.env['liwan.inbox.rule'].with_context(active_test=False)
        existing = {
            'teams': set(self.env['liwan.inbox.team'].search(company).mapped('name')),
            'tags': set(self.env['liwan.inbox.tag'].search(company).mapped('name')),
            'canned_replies': set(self.env['liwan.inbox.canned.reply'].search(company).mapped('shortcut')),
            'rules': set(Rule.search(company).mapped('name')),
        }
        return {'preset': preset, 'existing': existing, 'applied': key in self.applied_preset_ids.mapped('key')}

    def _liwan_seed_preset_items(self, preset, team):
        """Create the teams (with `team` only), tags and canned replies of `preset` that the company lacks."""
        company_id = self.company_id.id
        for model, field, names in (
            ('liwan.inbox.team', 'name', preset['teams'] if team else []),
            ('liwan.inbox.tag', 'name', preset['tags']),
        ):
            Model = self.env[model]
            existing = set(Model.search([('company_id', '=', company_id)]).mapped(field))
            Model.create([{field: name, 'company_id': company_id} for name in names if name not in existing])
        Canned = self.env['liwan.inbox.canned.reply']
        existing = set(Canned.search([('company_id', '=', company_id)]).mapped('shortcut'))
        Canned.create([
            {'shortcut': shortcut, 'body': body, 'company_id': company_id}
            for shortcut, body in preset['canned_replies'] if shortcut not in existing
        ])

    def _liwan_seed_automation(self, automation, team):
        """Fill the missing welcome and away messages of the company's channels and add the missing menu rules, switched off.

        A rule names a receiving team only when the `team` module is on.
        """
        company = self.company_id
        channels = self.env['liwan.inbox.channel'].search([('owner_company_id', '=', company.id)])
        for channel in channels:
            channel._liwan_fill_automation(automation.get('welcome'), automation.get('away'))
        Rule = self.env['liwan.inbox.rule'].with_context(active_test=False)
        existing = set(Rule.search([('company_id', '=', company.id)]).mapped('name'))
        sequence = max(Rule.search([('company_id', '=', company.id)]).mapped('sequence'), default=0)
        for spec in automation.get('rules', []):
            if spec['name'] in existing:
                continue
            sequence += 10
            rule = Rule.create({
                'company_id': company.id, 'sequence': sequence, 'name': spec['name'], 'match_kind': 'option', 'active': False,
                'option_id': spec['option_id'],
                'team_id': team and self._liwan_named('liwan.inbox.team', spec.get('team')),
                'tag_ids': [(6, 0, list(filter(None, (self._liwan_named('liwan.inbox.tag', name) for name in spec.get('tags', [])))))],
            })
            rule._liwan_set_reply(spec['reply'])

    def _liwan_named(self, model, name):
        """The id of the company's team or tag called `name` (False without a name)."""
        return self.env[model].search([('company_id', '=', self.company_id.id), ('name', '=', name)], limit=1).id if name else False
