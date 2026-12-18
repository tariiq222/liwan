# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models


class ResCompany(models.Model):
    _inherit = 'res.company'

    @api.model_create_multi
    def create(self, vals_list):
        """A new company, branches included, gets the warehouse stock gives the first company only."""
        companies = super().create(vals_list)
        companies._liwan_ensure_warehouse()
        return companies

    def _liwan_ensure_warehouse(self):
        """Create a warehouse for each company of ``self`` that has none (an archived one counts as one).

        Stock's own ``stock.warehouse.create`` fills the name, the short name (the company name's first five
        characters, unique per company) and the address from the company, and builds its locations, operation types
        (receipts included) and routes. It runs in the caller's environment: company creation is already a
        superuser operation.
        """
        warehouses = self.env['stock.warehouse'].with_context(active_test=False).search([('company_id', 'in', self.ids)])
        missing = self - warehouses.company_id
        if missing:
            self.env['stock.warehouse'].create([{'company_id': company.id} for company in missing])
