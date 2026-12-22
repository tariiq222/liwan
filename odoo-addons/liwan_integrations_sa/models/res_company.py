# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command, api, models

from .constants import INTEGRATION_USER


class LiwanIntegrationsResCompany(models.Model):
    _inherit = 'res.company'

    @api.model_create_multi
    def create(self, vals_list):
        """A new company is one more company the technical user of integration keys may be pinned to.

        Only a system administrator (or the platform) creates a company, and the same caller writes the membership.
        """
        companies = super().create(vals_list)
        machine = self.env.ref(INTEGRATION_USER, raise_if_not_found=False)
        if machine:
            machine.write({'company_ids': [Command.link(company.id) for company in companies]})
        return companies
