# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Products datasets of the tenant export: product categories, catalog products and sharing settings."""
from odoo import api, models

from odoo.addons.liwan_api.models.tenant_export_hooks import model_dataset

APP = 'products'
PRODUCT_SCOPE = 'Only LiwanOS catalog products: internal stock products are not exported.'

CATEGORY_FIELDS = (
    'id',
    'name',
    'complete_name',
    'parent_id',
    'create_date',
    'write_date',
)
PRODUCT_FIELDS = (
    'id',
    'name',
    'default_code',
    'type',
    'categ_id',
    'list_price',
    'uom_id',
    'sale_ok',
    'purchase_ok',
    'description_sale',
    'active',
    'company_id',
    'create_date',
    'write_date',
)
SETTINGS_FIELDS = (
    'id',
    'sharing',
    'revision',
    'create_date',
    'write_date',
)


class LiwanProductsTenantExport(models.AbstractModel):
    _inherit = 'liwan.tenant.export.hooks'

    @api.model
    def _liwan_export_datasets(self):
        return [
            *super()._liwan_export_datasets(),
            model_dataset(
                self.env, APP, 'product_categories', 'Product categories', 'product.category',
                fields=CATEGORY_FIELDS,
            ),
            model_dataset(
                self.env, APP, 'products', 'Products', 'product.template',
                fields=PRODUCT_FIELDS,
                domain=[('liwan_product', '=', True)],
                scope=PRODUCT_SCOPE,
                attachments=True,
            ),
            model_dataset(
                self.env, APP, 'product_settings', 'Settings', 'liwan.products.settings',
                fields=SETTINGS_FIELDS,
            ),
        ]
