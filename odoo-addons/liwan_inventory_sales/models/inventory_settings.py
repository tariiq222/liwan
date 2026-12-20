# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models


class LiwanInventorySettings(models.Model):
    _inherit = 'liwan.inventory.settings'

    @api.model
    def _liwan_delivery_pickings_enabled(self, company):
        """Whether confirming a sale of ``company`` creates its delivery: the Sales delivery mode in force there."""
        settings = self.env['liwan.sales.settings'].with_company(company)._liwan_current()
        return settings._liwan_effective_delivery_mode() == 'picking'
