# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Purchasing datasets of the tenant export: purchase orders, their lines and settings.

Every dataset uses an explicit column allowlist. Receipts are transfers of Inventory's own ``inventory_pickings`` dataset.
"""
from odoo import api, models

from odoo.addons.liwan_api.models.tenant_export_hooks import model_dataset

APP = 'purchase'

ORDER_FIELDS = (
    'id', 'name', 'company_id', 'partner_id', 'dest_address_id', 'user_id', 'state', 'locked', 'priority', 'date_order',
    'date_approve', 'date_planned', 'effective_date', 'partner_ref', 'origin', 'currency_id', 'currency_rate',
    'fiscal_position_id', 'payment_term_id', 'incoterm_id', 'picking_type_id', 'amount_untaxed', 'amount_tax',
    'amount_total', 'invoice_status', 'receipt_status', 'note', 'create_date', 'write_date',
)
ORDER_LINE_FIELDS = (
    'id', 'order_id', 'company_id', 'partner_id', 'state', 'sequence', 'display_type', 'product_id', 'name',
    'product_qty', 'product_uom_id', 'price_unit', 'discount', 'tax_ids', 'price_subtotal', 'price_tax', 'price_total',
    'date_planned', 'qty_received_method', 'qty_received', 'qty_invoiced', 'qty_to_invoice', 'currency_id',
    'create_date', 'write_date',
)
SETTINGS_FIELDS = ('id', 'order_approval', 'order_threshold', 'receipt_mode', 'revision', 'create_date', 'write_date')


class LiwanPurchaseTenantExport(models.AbstractModel):
    _inherit = 'liwan.tenant.export.hooks'

    @api.model
    def _liwan_export_datasets(self):
        return [
            *super()._liwan_export_datasets(),
            model_dataset(
                self.env, APP, 'purchase_orders', 'Purchase orders', 'purchase.order',
                fields=ORDER_FIELDS, attachments=True,
            ),
            model_dataset(
                self.env, APP, 'purchase_order_lines', 'Purchase order lines', 'purchase.order.line',
                fields=ORDER_LINE_FIELDS,
            ),
            model_dataset(self.env, APP, 'purchase_settings', 'Settings', 'liwan.purchase.settings', fields=SETTINGS_FIELDS),
        ]
