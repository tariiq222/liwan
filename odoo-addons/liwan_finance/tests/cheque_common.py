# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command

from .write_common import LiwanFinanceWriteCase
from odoo.addons.liwan_finance.models.account_payment_cheque import cheque_method

CHEQUES = '/api/v1/finance/cheques'
DEPOSITS = f'{CHEQUES}/deposits'
SETTINGS = '/api/v1/finance/settings'
DAY = '2026-10-19'
MATURE = '2026-10-29'


class ChequeCase(LiwanFinanceWriteCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.settings = cls.env['liwan.finance.settings']._liwan_ensure(cls.company)
        cls.settings.write({'module_cheques': True, 'cheques_postdated': 'on'})
        cls.receiving = cls.env['account.journal'].with_company(cls.company)._liwan_setup_cheque_journal()
        cls.bank.set_bank_account('11100023456')
        expected = cls.env.ref(f'account.{cls.company.id}_account_journal_payment_debit_account_id')
        cheque_method(cls.bank, 'inbound').payment_account_id = expected
        cls.bank._liwan_fill_check_accounts()

    def cheque_body(self, payment_type='inbound', **changes):
        journal = self.receiving if payment_type == 'inbound' else self.bank
        return {'payment_type': payment_type, 'partner_id': self.partner.id if payment_type == 'inbound' else self.vendor.id,
                'payment_date': DAY, 'journal_id': journal.id, 'amount': 100,
                **({'cheque_number': 'ABC-01', 'cheque_bank_name': 'Drawer Bank'} if payment_type == 'inbound' else {}), **changes}

    def cheque(self, payment_type='inbound', **changes):
        return self.answer('POST', CHEQUES, self.cheque_body(payment_type, **changes), status=201)

    def deposit(self, *payments, day=DAY):
        return self.answer('POST', DEPOSITS, {'journal_id': self.receiving.id, 'bank_journal_id': self.bank.id,
                                              'deposit_date': day, 'cheque_ids': [p['id'] for p in payments]}, status=201)

    def answer(self, method, path, body=None, *, status=200):
        result = self.api(method, path, json=body)
        self.assertEqual(result.status_code, status, result.text)
        return result.json()

    def post_cheque(self, cheque):
        return self.answer('POST', f'{CHEQUES}/{cheque["id"]}/post', {})

    def return_cheque(self, cheque, day=DAY):
        return self.answer('POST', f'{CHEQUES}/{cheque["id"]}/bounce', {'bounce_date': day, 'reason': 'Bank returned it'})

    def invoice_cheque(self, invoice, journal, *, amount=None, **changes):
        body = {'invoice_ids': [invoice.id], 'amount': invoice.amount_residual if amount is None else amount,
                'payment_date': DAY, 'journal_id': journal.id, **changes}
        return self.answer('POST', CHEQUES, body, status=201)

    def invoice_without_vat(self, *, move_type='out_invoice', **values):
        invoice = self.env['account.move'].with_company(self.company).create({
            'move_type': move_type, 'partner_id': (self.partner if move_type == 'out_invoice' else self.vendor).id,
            'invoice_date': '2026-10-18', 'invoice_line_ids': [
                Command.create({'name': 'Cheque test item', 'price_unit': 100, 'tax_ids': [Command.clear()]}),
            ], **values,
        })
        invoice.action_post()
        return invoice
