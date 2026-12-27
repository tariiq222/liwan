# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import ValidationError


class ResCompany(models.Model):
    _inherit = 'res.company'

    # The registered legal name, kept on the company's partner like the rest of its identity.
    liwan_legal_name = fields.Char(related='partner_id.liwan_legal_name', string='Legal name', readonly=False)

    @api.constrains('partner_id')
    def _check_partner_is_not_a_party(self):
        # The other direction of ``res.partner._check_party_is_not_an_account``: staff may edit a customer record.
        if self.partner_id.filtered('liwan_party'):
            msg = 'liwan_party_account: a customer cannot be the contact of a company'
            raise ValidationError(msg)

    @api.model
    def _liwan_company_profile_extensions(self):
        """The legal name joins the company profile."""
        return [
            *super()._liwan_company_profile_extensions(),
            {'name': 'liwan_legal_name', 'section': 'identity', 'kind': 'text'},
        ]
