# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

from .purchase_approval_process import FEATURE


class LiwanPurchaseCompany(models.Model):
    _inherit = 'res.company'
    # Stock's own second approval of an order and its amount, which confirming an order still asks.
    _liwan_approval_fields = frozenset({'po_double_validation', 'po_double_validation_amount'})

    @api.model_create_multi
    def create(self, vals_list):
        companies = super().create(vals_list)
        # Only provisioning (the superuser environment) seeds; the settings manager creates the process of any other company.
        if self.env.su:
            companies._purchase_seed_default_process()
        return companies

    def _purchase_seed_default_process(self):
        """Publish the default purchase approval process of new companies while the policy sends orders to one."""
        if (
            not self.env['liwan.entitlement.service']._liwan_feature_write(FEATURE)
            or self.env['liwan.purchase.settings']._liwan_current().order_approval == 'off'
        ):
            return
        processes = self.env['liwan.operation.process']
        values, steps = processes._purchase_default_process()
        for company in self:
            processes._operations_seed(company, values, steps)
