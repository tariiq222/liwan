# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from .common import ExpenseFinanceCase
from .tenant_export_columns import ADDED
from odoo.addons.liwan_api.tests.tenant_export_support import (
    assert_columns_pinned,
    assert_contribution,
    column,
    datasets_by_key,
    rows_of,
)
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT


@tagged('post_install', '-at_install', 'liwan')
class TestExpenseFinanceTenantExport(ExpenseFinanceCase):

    def test_the_columns_this_addon_adds_to_the_export_are_pinned(self):
        assert_columns_pinned(self, ADDED, added=True)

    def test_the_accounting_mapping_and_links_are_exported(self):
        custody = self.issued_custody(300.0)
        claim = self.claim((40.0,))
        self.assertEqual(self.book(self.officer, f'claims/{claim.id}/post', claim).status_code, 200)
        spent = self.claim((50.0,), funding='custody', custody=custody)
        self.assertEqual(self.book(self.officer, f'claims/{spent.id}/post', spent).status_code, 200)
        datasets = assert_contribution(self, tuple(ADDED))

        def mapped(key, name):
            dataset = datasets[key]
            rows = rows_of(dataset)
            return dict(zip(column(dataset, rows, 'id'), column(dataset, rows, name), strict=True))

        self.assertEqual(mapped('hr_expense_categories', 'account_id')[self.travel.id], self.travel_account.id)
        self.assertEqual(mapped('hr_expense_settings', 'custody_account_id')[self.settings.id], self.custody_account.id)
        links = mapped('hr_expense_claims', 'liwan_move_id')
        self.assertEqual((links[claim.id], links[spent.id]), (claim.liwan_move_id.id, spent.liwan_move_id.id))
        self.assertEqual(mapped('hr_custody', 'liwan_payment_id')[custody.id], custody.liwan_payment_id.id)

    def test_the_receipts_of_the_claim_lines_are_exported_as_files(self):
        self.assertTrue(datasets_by_key(self.env)['hr_expense_lines']['files'])

    def test_the_accounting_columns_leave_the_export_when_finance_is_closed_and_not_retained(self):
        profile = self.env.ref('liwan_platform.tenant_profile')
        retained = [key for key in profile.retained_read_features if key != 'finance.enabled']
        profile.with_context(**{OPERATOR_CONTEXT: True}).write({
            'features': {**profile.features, 'finance.enabled': False}, 'retained_read_features': retained,
        })
        claims = datasets_by_key(self.env)['hr_expense_claims']
        self.assertNotIn('liwan_move_id', claims['header'])
        self.assertNotIn('liwan_payment_id', claims['header'])
