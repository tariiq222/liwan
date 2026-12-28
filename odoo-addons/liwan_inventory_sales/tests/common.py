# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command

from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_inventory.tests.stock_support import (
    put_stock,
    storable_product,
    validate,
)
from odoo.addons.liwan_sales.tests.common import QuotationCase

SETTINGS = '/api/v1/sales/settings'
PRESETS = f'{SETTINGS}/presets'
SALES_MANAGER = 'liwan_sales.role_sales_manager'
INVENTORY_MANAGER = 'liwan_inventory.role_inventory_manager'
DELIVERY_KEYS = {'delivery_mode', 'goods_invoice_policy_default', 'can_manage_delivery'}


class InventorySalesCase(QuotationCase):
    """Sales users and Inventory managers in the root company and a branch, a goods product and a warehouse in each company."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.warehouse = cls.warehouse_of(cls.company, 'ISR')
        cls.branch_warehouse = cls.warehouse_of(cls.branch, 'ISB')
        # The tenant owner manages both settings in the root; the branch holder manages both only in the branch.
        cls.owner = cls.holder('is_owner', cls.company)
        cls.branch_owner = cls.holder('is_branch_owner', cls.branch)
        cls.stock_manager = cls._member('is_stock_manager', cls.company, INVENTORY_MANAGER)
        cls.goods = storable_product(cls.env, 'Bridge goods', list_price=10.0)

    @classmethod
    def warehouse_of(cls, company, code):
        """The warehouse of ``company``: the one the company already has, else a new one."""
        found = cls.env['stock.warehouse'].search([('company_id', '=', company.id)], limit=1)
        return found or cls.env['stock.warehouse'].with_company(company).create({
            'name': f'Warehouse {code}', 'code': code, 'company_id': company.id,
        })

    @classmethod
    def holder(cls, login, company):
        """A user of ``company`` who manages the Sales and the Inventory settings there and nowhere else."""
        user = cls._member(login, company, SALES_MANAGER)
        cls.env['liwan.access.assignment'].create({
            'user_id': user.id, 'role_id': cls.env.ref(INVENTORY_MANAGER).id, 'company_id': company.id,
        })
        return user

    @classmethod
    def settings(cls):
        settings = cls.env['liwan.sales.settings']._liwan_current()
        settings.invalidate_recordset()
        return settings

    @classmethod
    def set_delivery(cls, mode, policy=None):
        """Write the delivery settings directly (``policy`` defaults to the one the mode needs)."""
        policy = policy or ('delivered' if mode == 'picking' else 'ordered')
        cls.settings().write({'delivery_mode': mode, 'goods_invoice_policy_default': policy})
        cls.env.registry.clear_cache()

    @classmethod
    def goods_line(cls, quantity=2.0):
        return Command.create({'product_id': cls.goods.id, 'product_uom_qty': quantity, 'price_unit': 10.0})

    @classmethod
    def goods_order(cls, company=None, quantity=2.0, confirm=True):
        """An order of goods of ``company`` (default: the root), confirmed as the superuser unless ``confirm`` is false."""
        company = company or cls.company
        order = cls.make_order(None, company, lines=[cls.goods_line(quantity)])
        if confirm:
            order.action_confirm()
        return order

    def feature(self, key, enabled, retained=False):
        set_probe_feature(self, key=key, enabled=enabled, retained=retained)

    def read(self, user, expect=200):
        response = self.api_as(user, 'GET', SETTINGS)
        self.assertEqual(response.status_code, expect, response.text)
        return response.json()

    def patch_settings(self, user, expect=200, revision=None, **payload):
        """PATCH the settings with ``payload`` at ``revision`` (default: the current one); the body is checked against ``expect``."""
        revision = revision or self.settings().revision
        response = self.api_as(user, 'PATCH', SETTINGS, {'revision': revision, **payload})
        self.assertEqual(response.status_code, expect, response.text)
        return response.json()

    def deliver(self, picking):
        """Validate ``picking`` whole: stock is put in its source first."""
        for move in picking.move_ids:
            put_stock(self.env, move.product_id, picking.location_id, move.product_uom_qty)
        picking.action_assign()
        for move in picking.move_ids:
            move.quantity = move.product_uom_qty
            move.picked = True
        return validate(picking)
