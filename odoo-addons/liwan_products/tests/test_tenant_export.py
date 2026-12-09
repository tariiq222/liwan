# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import TransactionCase, tagged

from odoo.addons.liwan_api.tests.tenant_export_support import (
    assert_contribution,
    column,
    rows_of,
)

KEYS = (
    'product_categories',
    'products',
    'product_settings',
)


@tagged('post_install', '-at_install', 'liwan')
class TestProductsTenantExport(TransactionCase):

    def test_catalog_products_categories_and_settings_are_exported(self):
        category = self.env['product.category'].create({'name': 'Export Product Category'})
        catalog_product = self.env['product.template'].create({
            'name': 'Export Catalog Product',
            'type': 'service',
            'categ_id': category.id,
            'list_price': 120.0,
            'liwan_product': True,
        })
        internal_product = self.env['product.template'].create({
            'name': 'Export Internal Stock Product',
            'type': 'service',
            'categ_id': category.id,
            'liwan_product': False,
        })
        datasets = assert_contribution(self, KEYS, required={
            'product_categories': ('id', 'name', 'complete_name', 'parent_id'),
            'products': ('id', 'name', 'type', 'categ_id', 'list_price', 'active', 'company_id'),
            'product_settings': ('id', 'sharing', 'revision'),
        })
        self.assertIn(category.id, column(datasets['product_categories'], rows_of(datasets['product_categories']), 'id'))
        product_ids = column(datasets['products'], rows_of(datasets['products']), 'id')
        self.assertIn(catalog_product.id, product_ids)
        self.assertNotIn(internal_product.id, product_ids)
        self.assertTrue(datasets['products']['files'])
        self.assertTrue(datasets['products']['filter']['scope'])
