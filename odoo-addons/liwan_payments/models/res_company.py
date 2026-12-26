# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models


class ResCompany(models.Model):
    _inherit = 'res.company'

    @api.model_create_multi
    def create(self, vals_list):
        companies = super().create(vals_list)
        companies._liwan_invoice_once_registered()
        return companies

    def write(self, vals):
        result = super().write(vals)
        if 'liwan_vat_registered' in vals:
            self._liwan_invoice_once_registered()
        return result

    def _liwan_invoice_once_registered(self):
        """A company registered for VAT owes an invoice for every advance: registering switches "invoice when paid" on."""
        if any(company.liwan_vat_registered for company in self):
            self.env['liwan.payments.settings']._liwan_write_invoice_when_paid(True)
