# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import fields

from odoo.addons.liwan_inventory.tests.common import MODES, LiwanInventoryCase
from odoo.addons.liwan_inventory.tests.stock_support import (
    make_receipt,
    storable_product,
    validate,
)

SETTINGS = '/api/v1/inventory/settings'
PRESETS = f'{SETTINGS}/presets'
SAUDI_VAT = '300000000000003'
INVENTORY_MANAGER = 'liwan_inventory.role_inventory_manager'
INVENTORY_KEEPER = 'liwan_inventory.role_inventory_keeper'
FINANCE_MANAGER = 'liwan_finance.role_finance_manager'
FINANCE_ACCOUNTANT = 'liwan_finance.role_finance_accountant'
EXTRA_KEYS = {'valuation', 'cost_method', 'can_manage_valuation'}

__all__ = ['MODES', 'PRESETS', 'SETTINGS', 'InventoryFinanceCase']


class InventoryFinanceCase(LiwanInventoryCase):
    """Inventory's fixture with the Saudi chart (and so the stock journal and accounts) in the root company and its branch,
    and people who hold Inventory roles, finance roles, both, or both in one company only."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company.write({'country_id': cls.env.ref('base.sa').id, 'currency_id': cls.env.ref('base.SAR').id, 'vat': SAUDI_VAT})
        for company in (cls.company, cls.branch):
            cls.env['account.chart.template'].try_loading('sa', company)
        # Stock's ``ir.default`` propagation gives a branch its parent's stock journal, whose record the branch's
        # company-scoped journal rules hide and whose company a branch entry cannot carry; each company keeps its own.
        for company in (cls.company, cls.branch):
            if company.account_stock_journal_id.company_id != company:
                company.account_stock_journal_id = cls.env['account.journal'].create({
                    'name': cls.env._('Inventory Valuation'), 'code': 'STJ', 'type': 'general', 'company_id': company.id,
                })
        cls.stock_account = cls.company.account_stock_valuation_id
        cls.owner = cls.holder('ivf_owner', cls.company, INVENTORY_MANAGER, FINANCE_MANAGER)
        cls.inventory_only = cls.holder('ivf_inventory_only', cls.company, INVENTORY_MANAGER)
        cls.finance_only = cls.holder('ivf_finance_only', cls.company, FINANCE_MANAGER)
        cls.accountant = cls.holder('ivf_accountant', cls.company, FINANCE_ACCOUNTANT)
        cls.branch_owner = cls.holder('ivf_branch_owner', cls.branch, INVENTORY_MANAGER, FINANCE_MANAGER)

    @classmethod
    def holder(cls, login, company, *roles):
        """A user homed in ``company`` who holds every role of ``roles`` there and nowhere else."""
        user = cls._member(login, company, roles[0])
        for role in roles[1:]:
            cls.env['liwan.access.assignment'].create({
                'user_id': user.id, 'role_id': cls.env.ref(role).id, 'company_id': company.id,
            })
        return user

    def read(self, user):
        response = self.api_as(user, 'GET', SETTINGS)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def patch_settings(self, user, expect=200, **payload):
        """PATCH the settings with the revision the user just read; returns the body."""
        payload.setdefault('revision', self.read(user)['revision'])
        response = self.api_as(user, 'PATCH', SETTINGS, payload)
        self.assertEqual(response.status_code, expect, response.text)
        return response.json()

    def fresh(self):
        """Forget what this test's environment cached while a request wrote through another one."""
        self.env.invalidate_all()
        return self

    @classmethod
    def sell_stock(cls, product_name='Valued goods', quantity=10, price=10.0, warehouse=None):
        """A storable product valued at ``price`` that ``warehouse`` (default: the root one) now holds: one valued move into stock.

        The root receives it from a supplier; a branch is counted in (a branch has no supplier location of its own here).
        """
        company = warehouse.company_id if warehouse else cls.company
        product = storable_product(cls.env['product.product'].with_company(company).env, product_name, standard_price=price)
        if company == cls.company:
            validate(make_receipt(cls.env, warehouse or cls.warehouse, [(product, quantity)]))
        else:
            cls.env['stock.quant'].with_company(company).with_context(inventory_mode=True).create({
                'product_id': product.id, 'location_id': warehouse.lot_stock_id.id, 'inventory_quantity': quantity,
            }).action_apply_inventory()
        return product

    @classmethod
    def post_closing(cls, company):
        """The stock closing of ``company`` posted the way its route posts it: marked ``stock_closing``."""
        marked = cls.env['account.move']._liwan_as_posting_kind('stock_closing')
        return company.with_env(marked.env).action_close_stock_valuation(auto_post=True)

    @classmethod
    def lock_through(cls, company, day):
        """Lock ``company`` through ``day`` directly (a test fixture, so no check refuses it)."""
        cls.env.flush_all()
        cls.env.cr.execute('UPDATE res_company SET fiscalyear_lock_date = %s WHERE id = %s', (fields.Date.to_date(day), company.id))
        cls.env['res.company'].invalidate_model()

    @classmethod
    def set_valuation(cls, valuation='periodic', cost_method='standard'):
        """Set the root company's values and every category's, as the settings write does (a fixture, no route)."""
        cls.company.write({'inventory_valuation': valuation, 'cost_method': cost_method})
        cls.env['res.company'].search([('id', 'child_of', cls.company.id)])._liwan_align_categories()
