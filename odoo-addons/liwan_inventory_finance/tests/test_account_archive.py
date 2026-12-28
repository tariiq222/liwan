# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""An account the stock valuation posts to cannot be archived."""
from itertools import count

from odoo import Command
from odoo.tests import tagged

from .common import InventoryFinanceCase
from odoo.addons.liwan_inventory_finance.models.account_account import INVENTORY_USES


@tagged('post_install', '-at_install', 'liwan')
class TestAccountArchive(InventoryFinanceCase):

    def test_every_stock_account_blocks_the_archive(self):
        codes = count(779201)
        records = {
            'res.company': self.branch,
            'account.account': self.stock_account,
            'stock.location': self.env['stock.location'].create({'name': 'Scrap', 'usage': 'inventory', 'company_id': self.company.id}),
            'product.category': self.env['product.category'].create({'name': 'Stocked'}).with_company(self.company),
            'product.template': self.env['product.template'].create({'name': 'Stocked'}).with_company(self.company),
        }
        self.assertEqual({use.model for use in INVENTORY_USES}, set(records))
        for use in INVENTORY_USES:
            for name in use.fields:
                with self.subTest(model=use.model, field=name):
                    code = str(next(codes))
                    account = self.env['account.account'].with_company(self.company).create({
                        'code': code, 'name': f'Stock {code}', 'account_type': 'asset_current', 'company_ids': [Command.set(self.company.ids)],
                    })
                    path = f'/api/v1/finance/accounts/{account.id}'
                    records[use.model][name] = account
                    result = self.api_as(self.finance_only, 'POST', f'{path}/archive')
                    self.assertEqual((result.status_code, result.json()['code']), (422, 'account_in_use'), result.text)
                    self.assertEqual(result.json()['details'], {'reason': 'account_inventory'}, result.text)
                    records[use.model][name] = False
                    self.assertEqual(self.api_as(self.finance_only, 'POST', f'{path}/archive').status_code, 200)
