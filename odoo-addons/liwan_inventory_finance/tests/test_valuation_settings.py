# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.exceptions import ValidationError
from odoo.tests import tagged

from .common import EXTRA_KEYS, MODES, PRESETS, InventoryFinanceCase
from odoo.addons.liwan_api.tests.common import set_probe_feature

SPEC_TABLE = {
    'services': ('periodic', 'standard'), 'trading': ('real_time', 'average'),
    'contracting': ('periodic', 'standard'), 'import_distribution': ('real_time', 'fifo'),
}


@tagged('post_install', '-at_install', 'liwan')
class TestValuationSettings(InventoryFinanceCase):

    def effective(self, company):
        """The valuation and cost method a product of the default category has in ``company``."""
        product = self.env['product.product'].with_company(company).create({'name': f'Probe {company.id}', 'is_storable': True})
        return product.valuation, product.cost_method

    def stored(self, company):
        """What every category stores for ``company``: ``{(valuation, cost_method)}``."""
        categories = self.env['product.category'].with_company(company).search([])
        return {(category.property_valuation, category.property_cost_method) for category in categories}

    def test_the_defaults_are_periodic_and_standard_and_the_keys_ride_on_the_settings(self):
        for mode in MODES:
            with self.subTest(mode=mode):
                self.set_mode(mode)
                body = self.read(self.owner)
                self.assertEqual((body['valuation'], body['cost_method'], body['can_manage_valuation']), ('periodic', 'standard', True))
                self.assertEqual(set(body), {'negative_stock', 'can_manage', 'revision', *EXTRA_KEYS})

    def test_a_write_moves_the_root_every_branch_and_every_category(self):
        body = self.patch_settings(self.owner, valuation='real_time', cost_method='average')
        self.assertEqual((body['valuation'], body['cost_method']), ('real_time', 'average'))
        self.fresh()
        for company in (self.company, self.branch):
            with self.subTest(company=company.name):
                self.assertEqual((company.inventory_valuation, company.cost_method), ('real_time', 'average'))
                self.assertEqual(self.stored(company), {('real_time', 'average')})
                self.assertEqual(self.effective(company), ('real_time', 'average'))
        self.assertEqual(self.read(self.owner)['revision'], body['revision'])
        event = self.env['liwan.finance.audit.event'].search([('action', '=', 'company_written')], limit=1)
        self.assertEqual((event.create_uid, event.company_id), (self.owner, self.company))

    def test_each_key_is_written_alone_and_the_same_value_changes_nothing(self):
        self.patch_settings(self.owner, cost_method='fifo')
        self.fresh()
        self.assertEqual((self.company.inventory_valuation, self.company.cost_method), ('periodic', 'fifo'))
        self.assertEqual(self.stored(self.branch), {('periodic', 'fifo')})
        before = self.read(self.owner)
        again = self.patch_settings(self.owner, cost_method='fifo', revision=before['revision'])
        self.assertEqual((again['valuation'], again['cost_method'], again['revision']), ('periodic', 'fifo', before['revision'] + 1))

    def test_a_stale_revision_is_a_409_and_a_bad_value_a_422_on_its_field(self):
        stale = self.patch_settings(self.owner, expect=409, valuation='real_time', revision=99)
        self.assertEqual(stale['code'], 'conflict')
        for key, value in (('valuation', 'perpetual'), ('cost_method', 'lifo'), ('valuation', None), ('cost_method', 3)):
            with self.subTest(key=key, value=value):
                refused = self.patch_settings(self.owner, expect=422, **{key: value})
                self.assertEqual((refused['code'], refused['field']), ('invalid', key))
        self.assertEqual(self.fresh().company.inventory_valuation, 'periodic')

    def test_real_time_lists_exactly_the_stock_parts_that_are_not_set(self):
        company = self.company
        company.write({'account_stock_journal_id': False})
        refused = self.patch_settings(self.owner, expect=422, valuation='real_time')
        self.assertEqual((refused['code'], refused['field'], refused['details']), ('stock_accounts_missing', 'valuation', {'missing': ['stock_journal']}))
        company.write({'account_stock_valuation_id': False})
        refused = self.patch_settings(self.owner, expect=422, valuation='real_time')
        self.assertEqual(refused['details']['missing'], ['stock_journal', 'stock_valuation_account', 'stock_variation_account'])
        self.assertEqual(self.fresh().company.inventory_valuation, 'periodic')
        self.assertEqual(self.patch_settings(self.owner, cost_method='average')['cost_method'], 'average')

    def test_the_four_presets_are_the_spec_table_and_drop_without_finance(self):
        presets = self.api_as(self.owner, 'GET', PRESETS).json()
        self.assertEqual(presets['total'], 4)
        for item in presets['items']:
            with self.subTest(preset=item['key']):
                valuation, method = SPEC_TABLE[item['key']]
                self.assertEqual((item['values']['valuation'], item['values']['cost_method']), (valuation, method))
        set_probe_feature(self, key='finance.enabled', enabled=False)
        for item in self.api_as(self.owner, 'GET', PRESETS).json()['items']:
            self.assertFalse({'valuation', 'cost_method'} & set(item['values']), item)

    def test_a_manager_without_the_finance_capability_gets_presets_without_the_valuation_keys(self):
        items = self.api_as(self.inventory_only, 'GET', PRESETS).json()['items']
        self.assertEqual([set(item['values']) for item in items], [{'negative_stock'}] * 4)
        applied = self.patch_settings(self.inventory_only, **next(item for item in items if item['key'] == 'contracting')['values'])
        self.assertEqual(applied['negative_stock'], 'allow')

    def test_a_preset_is_an_ordinary_write(self):
        values = next(item for item in self.api_as(self.owner, 'GET', PRESETS).json()['items'] if item['key'] == 'import_distribution')['values']
        body = self.patch_settings(self.owner, **values)
        self.assertEqual((body['valuation'], body['cost_method']), ('real_time', 'fifo'))
        matching = {item['key']: item['matches'] for item in self.api_as(self.owner, 'GET', PRESETS).json()['items']}
        self.assertTrue(matching['import_distribution'])
        self.assertFalse(matching['services'])

    def test_a_new_branch_starts_from_its_root_and_a_branch_cannot_differ(self):
        self.patch_settings(self.owner, valuation='real_time', cost_method='fifo')
        branch = self.env['res.company'].create({'name': 'Late branch', 'parent_id': self.company.id})
        self.assertEqual((branch.inventory_valuation, branch.cost_method), ('real_time', 'fifo'))
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            self.branch.write({'cost_method': 'standard'})

    def test_a_reactivated_branch_takes_its_roots_values_again(self):
        branch = self.env['res.company'].create({'name': 'Sleeping branch', 'parent_id': self.company.id})
        self.env.flush_all()
        branch.active = False
        self.env.flush_all()
        self.patch_settings(self.owner, valuation='real_time', cost_method='average')
        self.fresh()
        self.assertEqual((branch.inventory_valuation, branch.cost_method), ('periodic', 'standard'))
        branch.write({'active': True})
        self.assertEqual((branch.inventory_valuation, branch.cost_method), ('real_time', 'average'))
        self.assertEqual(self.stored(branch), {('real_time', 'average')})

    def test_a_refused_write_changes_nothing_not_even_the_revision(self):
        self.company.write({'account_stock_valuation_id': False})
        before = self.read(self.owner)
        self.patch_settings(self.owner, expect=422, negative_stock='allow', valuation='real_time', cost_method='fifo')
        self.fresh()
        self.assertEqual(self.read(self.owner), before)
        self.assertEqual((self.company.cost_method, self.settings().negative_stock), ('standard', 'block'))

    def test_the_inventory_period_cannot_leave_manual(self):
        for value in ('daily', 'monthly'):
            with self.subTest(value=value), self.assertRaises(ValidationError), self.env.cr.savepoint():
                self.company.write({'inventory_period': value})
        self.assertEqual(self.company.inventory_period, 'manual')
