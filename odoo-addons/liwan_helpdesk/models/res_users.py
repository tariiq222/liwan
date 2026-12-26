# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The companies whose tickets a user reads in each visibility mode.

Record rules evaluate SQL domains, so each mode is one computed company set per user, exactly as
Sales does for its order book. The sets are not stored, but the rules cache the domain they end up in,
so a change of the setting or of the team members clears it (``liwan.helpdesk.visibility._liwan_forget``).
"""
from odoo import api, fields, models

from .access_service import ASSIGN, READ


class ResUsers(models.Model):
    _inherit = 'res.users'

    liwan_helpdesk_own_company_ids = fields.Many2many('res.company', compute='_compute_liwan_helpdesk_company_ids')
    liwan_helpdesk_team_company_ids = fields.Many2many('res.company', compute='_compute_liwan_helpdesk_company_ids')
    liwan_helpdesk_all_company_ids = fields.Many2many('res.company', compute='_compute_liwan_helpdesk_company_ids')

    @api.model_create_multi
    def create(self, vals_list):
        users = super().create(vals_list)
        if any('helpdesk_team_ids' in vals for vals in vals_list):
            self.env['liwan.helpdesk.visibility']._liwan_forget()
        return users

    def write(self, vals):
        result = super().write(vals)
        if 'helpdesk_team_ids' in vals:
            self.env['liwan.helpdesk.visibility']._liwan_forget()
        return result

    def _compute_liwan_helpdesk_company_ids(self):
        service = self.env['liwan.access.service']
        settings_model = self.env['liwan.helpdesk.settings']
        for user in self:
            own, team, everything = self.env['res.company'], self.env['res.company'], self.env['res.company']
            for company in user.company_ids:
                keys = service._liwan_capability_keys(user, company=company)
                if READ not in keys:
                    continue
                if ASSIGN in keys:
                    everything |= company
                    continue
                visibility = settings_model._liwan_for(company).visibility
                if visibility == 'all':
                    everything |= company
                elif visibility == 'own':
                    own |= company
                else:
                    team |= company
            user.liwan_helpdesk_own_company_ids = own
            user.liwan_helpdesk_team_company_ids = team
            user.liwan_helpdesk_all_company_ids = everything
