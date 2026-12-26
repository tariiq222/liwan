# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models


class HelpdeskTeam(models.Model):
    _inherit = 'helpdesk.ticket.team'
    _liwan_approval_fields = frozenset({'user_ids', 'user_id'})

    @api.model_create_multi
    def create(self, vals_list):
        teams = super().create(vals_list)
        self.env['liwan.helpdesk.visibility']._liwan_forget()
        return teams

    def write(self, vals):
        result = super().write(vals)
        # An archived team leaves ``helpdesk_team_ids`` like a removed member does.
        if {'user_ids', 'active'}.intersection(vals):
            self.env['liwan.helpdesk.visibility']._liwan_forget()
        return result

    def unlink(self):
        result = super().unlink()
        self.env['liwan.helpdesk.visibility']._liwan_forget()
        return result
