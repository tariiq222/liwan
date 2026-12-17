# Part of Odoo. See LICENSE file for full copyright and licensing details.
import importlib.util
from pathlib import Path

from odoo.tests import tagged

from .cheque_common import ChequeCase
from odoo.addons.liwan_finance.models.account_payment_cheque import cheque_method

PREVIOUS_VERSION = '19.0.1.19.0'


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceChequeMigration(ChequeCase):

    def migrate(self, version):
        migration, = (Path(__file__).parents[1] / 'migrations').glob('*/post-cheques-setup.py')
        spec = importlib.util.spec_from_file_location('post_cheques_setup', migration)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.migrate(self.env.cr, version)
        self.env.invalidate_all()

    def test_backfill_skips_fresh_install_and_keeps_existing_configuration(self):
        method = cheque_method(self.bank, 'outbound')
        overridden = cheque_method(self.receiving, 'outbound')
        original = method.payment_account_id
        override = cheque_method(self.receiving, 'inbound').payment_account_id
        overridden.payment_account_id = override
        method.payment_account_id = False
        self.bank.check_sequence_id = False
        self.bank.active = False
        self.migrate(None)
        self.assertFalse(method.payment_account_id)
        self.assertFalse(self.bank.check_sequence_id)
        self.migrate(PREVIOUS_VERSION)
        sequence = self.bank.check_sequence_id
        self.assertTrue(sequence)
        self.assertEqual(method.payment_account_id, original)
        self.assertEqual(overridden.payment_account_id, override)
        self.migrate(PREVIOUS_VERSION)
        self.assertEqual(self.bank.check_sequence_id, sequence)
        self.assertEqual(overridden.payment_account_id, override)

    def test_a_new_chart_configures_the_first_outgoing_method(self):
        journal = self._journal(self.other_company, 'bank')
        expected = self.env.ref(f'account.{self.other_company.id}_account_journal_payment_credit_account_id')
        self.assertEqual(cheque_method(journal, 'outbound').payment_account_id, expected)
