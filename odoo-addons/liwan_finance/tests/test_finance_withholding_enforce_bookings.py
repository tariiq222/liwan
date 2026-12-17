# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The bookings an entry typed by hand is not (year-end closing, assets, rate differences, credit notes, transfers, bank
reconciliation rules) run their own tests again with vendor withholding on ``enforce``: none of them may be refused as a
payment."""
from odoo.tests import tagged

from . import (
    test_finance_asset_correction,
    test_finance_asset_disposal,
    test_finance_assets,
    test_finance_bank_rules,
    test_finance_closing,
    test_finance_credit_notes,
    test_finance_exchange_difference,
    test_finance_transfers,
)
from odoo.addons.liwan_finance.models.vendor_withholding import mode_for


class EnforcedWithholding:
    # Odoo collects the test methods a class defines itself; these classes only inherit them.
    allow_inherited_tests_method = True

    def setUp(self):
        super().setUp()
        self.env['liwan.finance.settings']._liwan_ensure(self.company).write({'vendor_withholding': 'enforce'})
        self.assertEqual(mode_for(self.company), 'enforce')


@tagged('post_install', '-at_install', 'liwan')
class TestEnforcedClosing(EnforcedWithholding, test_finance_closing.TestFinanceClosing):
    pass


@tagged('post_install', '-at_install', 'liwan')
class TestEnforcedAssets(EnforcedWithholding, test_finance_assets.TestFinanceAssets):
    pass


@tagged('post_install', '-at_install', 'liwan')
class TestEnforcedAssetCorrection(EnforcedWithholding, test_finance_asset_correction.TestFinanceAssetCorrection):
    pass


@tagged('post_install', '-at_install', 'liwan')
class TestEnforcedAssetDisposal(EnforcedWithholding, test_finance_asset_disposal.TestFinanceAssetDisposal):
    pass


@tagged('post_install', '-at_install', 'liwan')
class TestEnforcedExchangeDifference(EnforcedWithholding, test_finance_exchange_difference.TestFinanceExchangeDifference):
    pass


@tagged('post_install', '-at_install', 'liwan')
class TestEnforcedCreditNotes(EnforcedWithholding, test_finance_credit_notes.TestFinanceCreditNotes):
    pass


@tagged('post_install', '-at_install', 'liwan')
class TestEnforcedTransfers(EnforcedWithholding, test_finance_transfers.TestFinanceTransfers):
    pass


@tagged('post_install', '-at_install', 'liwan')
class TestEnforcedBankRules(EnforcedWithholding, test_finance_bank_rules.TestFinanceBankRules):
    pass
