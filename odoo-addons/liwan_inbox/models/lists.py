# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The small tenant-managed lists: teams, tags and canned replies."""
from odoo import fields, models

from .constants import DEFAULT_TIMEZONE
from .settings import ASSIGNMENT_POLICIES


class LiwanInboxTeam(models.Model):
    _name = 'liwan.inbox.team'
    _description = 'Customer Messages team'
    _order = 'name, id'
    _liwan_scope = 'company'
    # Under the team visibility a member reads its conversations.
    _liwan_approval_fields = frozenset({'member_ids'})

    company_id = fields.Many2one('res.company', required=True, index=True, ondelete='cascade',
                                 default=lambda self: self.env.company)
    name = fields.Char(required=True)
    member_ids = fields.Many2many('res.users', 'liwan_inbox_team_user_rel', 'team_id', 'user_id')
    # Working hours of its own (replacing the company's, when `hours_own`) and the round robin pointer among its members.
    hours_own = fields.Boolean(default=False)
    hours_timezone = fields.Char(required=True, default=DEFAULT_TIMEZONE)
    hours_range_ids = fields.One2many('liwan.inbox.hours.range', 'team_id')
    holiday_ids = fields.One2many('liwan.inbox.hours.holiday', 'team_id')
    # Optional override of the company's auto-assignment policy (False inherits company policy).
    assignment_policy = fields.Selection(ASSIGNMENT_POLICIES)
    round_robin_user_id = fields.Many2one('res.users', ondelete='set null')

    _name_unique = models.Constraint('UNIQUE(company_id, name)', 'A team name is unique per company.')

    def _liwan_approval_changes(self, vals):
        """Deleting a team empties the team of its conversations and channels, through the foreign key: under the
        team visibility every reader then sees them, and what the channels receive next. While one of them names it,
        its members count as changed even if it has none."""
        changes = super()._liwan_approval_changes(vals)
        if changes or vals is not None:
            return changes
        # bypass_access: vendor support reads no conversation. Nothing names a team just created.
        if not any(
            self.env[model]._search([('team_id', '=', self.id)], bypass_access=True, limit=1)
            for model in ('liwan.inbox.conversation', 'liwan.inbox.channel')
        ):
            return changes
        return {'member_ids': (self.member_ids.browse(), self.member_ids)}

    def _liwan_moves_only_itself(self, name, before, after):
        """A team without an active member hands its conversations to every agent (``_liwan_agents``), so support leaving
        the last place counts."""
        # bypass_access: a member may be an account support does not see. The fence reads archived ones too, so active is asked for.
        return super()._liwan_moves_only_itself(name, before, after) and bool(self.env['res.users']._search(
            [('id', 'in', after.ids), ('active', '=', True)], bypass_access=True, limit=1,
        ))


class LiwanInboxTag(models.Model):
    _name = 'liwan.inbox.tag'
    _description = 'Customer Messages tag'
    _order = 'name, id'
    _liwan_scope = 'company'

    company_id = fields.Many2one('res.company', required=True, index=True, ondelete='cascade',
                                 default=lambda self: self.env.company)
    name = fields.Char(required=True)

    _name_unique = models.Constraint('UNIQUE(company_id, name)', 'A tag name is unique per company.')


class LiwanInboxCannedReply(models.Model):
    _name = 'liwan.inbox.canned.reply'
    _description = 'Customer Messages canned reply'
    _order = 'shortcut, id'
    _liwan_scope = 'company'

    company_id = fields.Many2one('res.company', required=True, index=True, ondelete='cascade',
                                 default=lambda self: self.env.company)
    shortcut = fields.Char(required=True)
    body = fields.Text(required=True)

    _shortcut_unique = models.Constraint('UNIQUE(company_id, shortcut)', 'A shortcut is unique per company.')
