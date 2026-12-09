# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Sales datasets of the tenant export: quotations, sales orders, order lines and settings.

Every dataset uses an explicit column allowlist so portal access tokens and signature blobs are never exported.
"""
from odoo import api, models

from odoo.addons.liwan_api.models.tenant_export_hooks import (
    REASON_RUNTIME,
    model_dataset,
)

APP = 'sales'

ORDER_FIELDS = (
    'id',
    'name',
    'company_id',
    'partner_id',
    'partner_invoice_id',
    'partner_shipping_id',
    'user_id',
    'team_id',
    'state',
    'locked',
    'liwan_staff_document',
    'date_order',
    'validity_date',
    'commitment_date',
    'client_order_ref',
    'origin',
    'reference',
    'currency_id',
    'pricelist_id',
    'payment_term_id',
    'fiscal_position_id',
    'amount_untaxed',
    'amount_tax',
    'amount_total',
    'invoice_status',
    'require_payment',
    'prepayment_percent',
    'liwan_answer_mode',
    'liwan_acceptance_confirms',
    'liwan_answer',
    'liwan_answered_on',
    'liwan_decline_reason',
    'signed_by',
    'signed_on',
    'note',
    'create_date',
    'write_date',
)
ORDER_LINE_FIELDS = (
    'id',
    'order_id',
    'company_id',
    'order_partner_id',
    'salesman_id',
    'state',
    'sequence',
    'display_type',
    'is_downpayment',
    'product_id',
    'name',
    'product_uom_qty',
    'product_uom_id',
    'price_unit',
    'discount',
    'tax_ids',
    'price_subtotal',
    'price_tax',
    'price_total',
    'qty_delivered',
    'qty_invoiced',
    'qty_to_invoice',
    'invoice_status',
    'currency_id',
    'create_date',
    'write_date',
)
SETTINGS_FIELDS = (
    'id',
    'visibility',
    'validity_days',
    'discount_limit_percent',
    'default_terms',
    'customer_answer',
    'acceptance_confirms',
    'answered_resend',
    'payment_to_confirm',
    'prepayment_percent',
    'revision',
    'create_date',
    'write_date',
)


class LiwanSalesTenantExport(models.AbstractModel):
    _inherit = 'liwan.tenant.export.hooks'

    @api.model
    def _liwan_export_datasets(self):
        return [
            *super()._liwan_export_datasets(),
            model_dataset(
                self.env, APP, 'sales_orders', 'Quotations & orders', 'sale.order',
                fields=ORDER_FIELDS, attachments=True,
            ),
            model_dataset(
                self.env, APP, 'sales_order_lines', 'Order lines', 'sale.order.line',
                fields=ORDER_LINE_FIELDS,
            ),
            model_dataset(
                self.env, APP, 'sales_settings', 'Settings', 'liwan.sales.settings',
                fields=SETTINGS_FIELDS,
            ),
        ]

    @api.model
    def _liwan_export_technical_models(self):
        return {
            **super()._liwan_export_technical_models(),
            'liwan.sales.billing.guard': REASON_RUNTIME,
        }
