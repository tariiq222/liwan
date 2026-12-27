# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command

from .test_adversarial import PAY_DAY, AdversarialCase
from odoo.addons.liwan_finance.models.account_payment_cheque import cheque_method


class ChequeCase(AdversarialCase):
    """The bridge fixture with the cheques section open: a journal that receives cheques and a bank that collects them."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.finance_settings = cls.env['liwan.finance.settings']._liwan_ensure(cls.company)
        cls.finance_settings.module_cheques = True
        cls.bank = cls.env['account.journal'].search([('company_id', '=', cls.company.id), ('type', '=', 'bank')], limit=1)
        cls.receiving = cls.env['account.journal']._liwan_setup_cheque_journal()
        cls.bank.set_bank_account('11100023456')
        receipts = cls.env.ref(f'account.{cls.company.id}_account_journal_payment_debit_account_id')
        cheque_method(cls.bank, 'inbound').payment_account_id = receipts

    def record_cheque(self, invoice, amount=None, day=PAY_DAY, maturity=False):
        """A cheque of ``amount`` (the open amount by default) received on ``day`` that settles ``invoice``, not in the bank yet;
        with ``maturity`` it is postdated."""
        cheque = self.env['account.payment'].create({
            'payment_type': 'inbound', 'partner_type': 'customer', 'partner_id': invoice.partner_id.id, 'date': day,
            'amount': invoice.amount_residual if amount is None else amount, 'journal_id': self.receiving.id,
            'payment_method_line_id': cheque_method(self.receiving, 'inbound').id,
            'liwan_is_cheque': True, 'liwan_cheque_number': f'CH-{invoice.id}-{amount}-{day}', 'liwan_cheque_bank_name': 'Drawer Bank',
            'liwan_cheque_maturity_date': maturity,
        })
        cheque.action_post()
        (self.receivable(invoice) | self.receivable(cheque.move_id)).reconcile()
        self.env.invalidate_all()
        return cheque

    def deposit_cheques(self, *cheques):
        """A validated deposit of ``cheques`` that the bank has not matched yet."""
        deposit = self.env['account.check.deposit'].create({
            'company_id': self.company.id, 'deposit_date': PAY_DAY, 'journal_id': self.receiving.id, 'bank_journal_id': self.bank.id,
        })
        deposit._liwan_edit_batch({}, self.env['account.payment'].union(*cheques))
        deposit.validate_deposit()
        self.env.invalidate_all()
        return deposit

    def transit(self, cheque):
        """The line of ``cheque`` that the bank matches while it is in no deposit."""
        return cheque._seek_for_lines()[0]

    def bank_match(self, line):
        """Match the open transit ``line`` (of a cheque or of a deposit) with money received at the bank."""
        entry = self.env['account.move'].create({'journal_id': self.bank.id, 'date': PAY_DAY, 'line_ids': [
            Command.create({'account_id': line.account_id.id, 'credit': line.balance, 'name': 'bank match'}),
            Command.create({'account_id': self.bank.default_account_id.id, 'debit': line.balance, 'name': 'bank match'}),
        ]})
        entry.action_post()
        (line | entry.line_ids.filtered(lambda item: item.account_id == line.account_id)).reconcile()
        self.env.invalidate_all()

    def collect(self, cheque):
        self.bank_match(self.transit(cheque))
        self.assertEqual(cheque._liwan_cheque_status(), 'cleared')

    def bounce(self, cheque):
        cheque._liwan_bounce_cheque(PAY_DAY, 'Bank returned it')
        self.env.invalidate_all()

    def match_as(self, user, line):
        """``user`` matches a bank statement line with the transit ``line`` through the Finance route."""
        statement_line = self.env['account.bank.statement.line'].create({
            'journal_id': self.bank.id, 'date': PAY_DAY, 'payment_ref': 'Cheque collected', 'amount': line.balance,
        })
        response = self.api_as(
            user, 'POST', f'/api/v1/finance/bank-statement-lines/{statement_line.id}/reconcile', {'move_line_ids': line.ids},
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.env.invalidate_all()

    def paid_reports(self, subscription):
        """How many times a payment moved this subscription."""
        return len(subscription.log_ids.filtered(lambda log: log.trigger == 'invoice_paid'))

    def assert_waiting(self, subscription, invoice):
        """Odoo calls the invoice paid, the subscription does not, whatever the hook and the run do again."""
        self.assertIn(invoice.payment_state, ('paid', 'in_payment'))
        invoice._invoice_paid_hook()
        self.run_billing()
        self.assertEqual((subscription.status, subscription.charge_ids.settlement), ('founding', False))
        self.assertEqual((self.paid_reports(subscription), self.invoices_of(subscription)), (0, invoice))

    def assert_paid_once(self, subscription, invoice):
        """The subscription is active and stays where the one payment left it."""
        self.assertEqual((subscription.status, subscription.charge_ids.settlement), ('active', 'paid'))
        paid_until = subscription.paid_until
        invoice._invoice_paid_hook()
        self.run_billing()
        self.assertEqual((subscription.paid_until, self.paid_reports(subscription)), (paid_until, 1))
        self.assertEqual(self.invoices_of(subscription), invoice)
