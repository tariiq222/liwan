# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

from .sale_order import TERMS_FIELDS
from odoo.addons.liwan_api.models.tenant_export_hooks import model_dataset


class LiwanSalesSubscriptionsTenantExport(models.AbstractModel):
    _inherit = 'liwan.tenant.export.hooks'

    @api.model
    def _liwan_export_datasets(self):
        return [
            *super()._liwan_export_datasets(),
            model_dataset(
                self.env, 'sales', 'sales_subscription_terms', 'Subscription terms of quotations', 'sale.order',
                fields=('id', *TERMS_FIELDS, 'liwan_subscription_id'), domain=[('liwan_subscription_cycle', '!=', False)],
                scope='the quotations and orders that carry subscription terms',
            ),
        ]
