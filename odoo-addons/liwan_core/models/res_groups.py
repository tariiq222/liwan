# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models


class ResGroups(models.Model):
    _inherit = 'res.groups'
    _liwan_account_fields = frozenset({'user_ids', 'implied_ids', 'implied_by_ids', 'rule_groups'})

    def _liwan_concerns_other_account(self, changes):
        """Only a group that opens something counts: stock turns features on and off by implying empty groups.

        A record rule linked or unlinked always counts.
        """
        if 'rule_groups' in changes:
            return True
        granted = changes.get('implied_ids', self.browse())
        if 'implied_by_ids' in changes:
            granted |= self
        if 'user_ids' in changes:
            granted |= self - self._liwan_support_managed_groups(changes['user_ids'])
        return bool(granted._liwan_bearing_access())

    def _liwan_support_managed_groups(self, users):
        """The groups of SELF that vendor support may give to or take from all of USERS right now, as a side effect of a
        change it may make; an application adds its own through super()."""
        return self.browse()

    def _liwan_bearing_access(self):
        """The groups of SELF that open something, alone or through a group they imply.

        An access right, a record rule or a LiwanOS permission on the group counts.
        """
        if not self:
            return self
        named = set(self.env['liwan.access.permission'].search([]).mapped('group_xmlid'))
        reached = self | self.all_implied_ids
        external_ids = reached._get_external_ids()
        bearing = reached.filtered(
            lambda group: group.model_access or group.rule_groups or named.intersection(external_ids.get(group.id, ())),
        )
        return self.filtered(lambda group: (group | group.all_implied_ids) & bearing)

    @api.model_create_multi
    def create(self, vals_list):
        result = super().create(vals_list)
        self.env['liwan.access.service']._liwan_clear_branch_cache()
        return result

    def write(self, vals):
        result = super().write(vals)
        # Native implication or membership changes also affect legacy capability keys.
        self.env['liwan.access.service']._liwan_clear_branch_cache()
        return result

    def unlink(self):
        result = super().unlink()
        self.env['liwan.access.service']._liwan_clear_branch_cache()
        return result
