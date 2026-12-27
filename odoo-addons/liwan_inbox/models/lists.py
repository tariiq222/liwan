# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The small tenant-managed lists: departments, tags and canned replies."""
from odoo import fields, models

from .constants import DEFAULT_TIMEZONE
from .settings import ASSIGNMENT_POLICIES


class LiwanInboxDepartment(models.Model):
    _name = 'liwan.inbox.department'
    _description = 'Customer Messages department'
    _order = 'name, id'
    _liwan_scope = 'company'
    # Under the department visibility a member reads its conversations.
    _liwan_approval_fields = frozenset({'member_ids'})

    company_id = fields.Many2one('res.company', required=True, index=True, ondelete='cascade',
                                 default=lambda self: self.env.company)
    name = fields.Char(required=True)
    member_ids = fields.Many2many('res.users', 'liwan_inbox_department_user_rel', 'department_id', 'user_id')
    # Working hours of its own (replacing the company's, when `hours_own`) and the round robin pointer among its members.
    hours_own = fields.Boolean(default=False)
    hours_timezone = fields.Char(required=True, default=DEFAULT_TIMEZONE)
    hours_range_ids = fields.One2many('liwan.inbox.hours.range', 'department_id')
    holiday_ids = fields.One2many('liwan.inbox.hours.holiday', 'department_id')
    # Optional override of the company's auto-assignment policy (False inherits company policy).
    assignment_policy = fields.Selection(ASSIGNMENT_POLICIES)
    round_robin_user_id = fields.Many2one('res.users', ondelete='set null')

    _name_unique = models.Constraint('UNIQUE(company_id, name)', 'A department name is unique per company.')

    def _liwan_approval_changes(self, vals):
        """Deleting a department empties the department of its conversations and channels, through the foreign key: under the
        department visibility every reader then sees them, and what the channels receive next. While one of them names it,
        its members count as changed even if it has none."""
        changes = super()._liwan_approval_changes(vals)
        if changes or vals is not None:
            return changes
        # bypass_access: vendor support reads no conversation. Nothing names a department just created.
        if not any(
            self.env[model]._search([('department_id', '=', self.id)], bypass_access=True, limit=1)
            for model in ('liwan.inbox.conversation', 'liwan.inbox.channel')
        ):
            return changes
        return {'member_ids': (self.member_ids.browse(), self.member_ids)}

    def _liwan_moves_only_itself(self, name, before, after):
        """A department without an active member hands its conversations to every agent (``_liwan_agents``), so support leaving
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
