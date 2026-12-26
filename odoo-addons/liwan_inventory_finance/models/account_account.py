# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import models

from odoo.addons.liwan_finance.models.account_account import AccountUse

INVENTORY = 'account_inventory'
INVENTORY_USES = (
    AccountUse('res.company', ('account_stock_valuation_id',), (), INVENTORY, 'the account is the stock valuation account of the company or of one of its branches'),
    AccountUse(
        'account.account', ('account_stock_variation_id', 'account_stock_expense_id'), (),
        INVENTORY, 'the account is the stock variation or expense account of a stock valuation account',
    ),
    AccountUse('stock.location', ('valuation_account_id',), (), INVENTORY, 'the account is the valuation account of a stock location'),
    AccountUse(
        'product.category', ('property_stock_valuation_account_id', 'property_price_difference_account_id'), (),
        INVENTORY, 'the account is a stock account of a product category, or their default',
    ),
    AccountUse(
        'product.template', ('property_price_difference_account_id',), (),
        INVENTORY, 'the account is the price difference account of a product, or their default',
    ),
)


class AccountAccount(models.Model):
    _inherit = 'account.account'

    def _liwan_account_uses(self):
        return super()._liwan_account_uses() + INVENTORY_USES
