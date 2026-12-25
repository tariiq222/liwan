# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models


class ResCompany(models.Model):
    _inherit = 'res.company'

    # The registered legal name, kept on the company's partner like the rest of its identity.
    liwan_legal_name = fields.Char(related='partner_id.liwan_legal_name', string='Legal name', readonly=False)

    @api.model
    def _liwan_company_profile_extensions(self):
        """The legal name joins the company profile."""
        return [
            *super()._liwan_company_profile_extensions(),
            {'name': 'liwan_legal_name', 'section': 'identity', 'kind': 'text'},
        ]
