# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command
from odoo.tests import tagged

from .cheque_common import CHEQUES, DEPOSITS, ChequeCase

JOURNALS = '/api/v1/finance/journals'


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceChequeJournal(ChequeCase):
    """A cheque journal keeps its transit accounts and stays without a bank account while cheques depend on them."""

    def account(self, code='102097'):
        return self.env['account.account'].create({
            'code': code, 'name': 'Other transit', 'account_type': 'asset_current', 'reconcile': True,
            'company_ids': [Command.set(self.company.ids)],
        })

    def inbound(self, account):
        return {'inbound_payment_methods': [{'code': 'manual', 'payment_account_id': account.id}]}

    def outbound(self, account):
        return {'outbound_payment_methods': [{'code': 'check_printing', 'payment_account_id': account.id}]}

    def patch(self, journal, body):
        return self.api('PATCH', f'{JOURNALS}/{journal.id}', json=body)

    def test_an_incoming_transit_account_is_kept_while_cheques_are_in_hand(self):
        cheque = self.cheque()
        other = self.account()
        self.assertRefused(self.patch(self.receiving, self.inbound(other)), 422, 'cheques_unsettled', 'inbound_payment_methods')
        current = self.receiving.inbound_payment_method_line_ids.filtered(lambda line: line.code == 'manual').payment_account_id
        self.assertEqual(self.patch(self.receiving, self.inbound(current)).status_code, 200)
        self.answer('POST', f'{CHEQUES}/{cheque["id"]}/cancel', {})
        self.assertEqual(self.patch(self.receiving, self.inbound(other)).status_code, 200)

    def test_an_outgoing_transit_account_is_kept_while_cheques_are_issued(self):
        cheque = self.cheque('outbound', cheque_number='00051')
        self.assertEqual(cheque['cheque_status'], 'issued')
        other = self.account('102096')
        self.assertRefused(self.patch(self.bank, self.outbound(other)), 422, 'cheques_unsettled', 'outbound_payment_methods')
        self.answer('POST', f'{CHEQUES}/{cheque["id"]}/cancel', {})
        self.assertEqual(self.patch(self.bank, self.outbound(other)).status_code, 200)

    def test_a_cheque_journal_takes_no_bank_account_while_cheques_are_in_hand(self):
        cheque = self.cheque()
        body = {'bank_acc_number': '5588123456', 'bank_name': 'Late bank'}
        self.assertRefused(self.patch(self.receiving, body), 422, 'cheques_unsettled', 'bank_acc_number')
        self.assertFalse(self.receiving.bank_account_id)
        self.answer('POST', f'{CHEQUES}/{cheque["id"]}/cancel', {})
        self.assertEqual(self.patch(self.receiving, body).status_code, 200)

    def test_a_draft_deposit_holds_the_journal_too(self):
        draft = self.deposit()
        body = {'bank_acc_number': '5588123457', 'bank_name': 'Late bank'}
        self.assertRefused(self.patch(self.receiving, body), 422, 'cheques_unsettled', 'bank_acc_number')
        self.assertRefused(self.patch(self.receiving, self.inbound(self.account())), 422, 'cheques_unsettled', 'inbound_payment_methods')
        self.assertEqual(self.api('DELETE', f'{DEPOSITS}/{draft["id"]}').status_code, 204)
        self.assertEqual(self.patch(self.receiving, body).status_code, 200)

    def test_another_journal_is_not_held_by_these_cheques(self):
        self.cheque()
        other = self.env['account.journal'].with_company(self.company).create({'name': 'Spare bank', 'code': 'SPB', 'type': 'bank'})
        self.assertEqual(self.patch(other, self.inbound(self.account())).status_code, 200)
