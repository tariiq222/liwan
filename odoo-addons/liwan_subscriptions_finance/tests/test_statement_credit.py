# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A subscription invoice paid net on the customer's statement settles its subscription once the credit is applied."""
from odoo import Command
from odoo.tests import tagged

from .common import SubscriptionsFinanceCase


@tagged('post_install', '-at_install', 'liwan')
class TestStatementCreditReports(SubscriptionsFinanceCase):

    def note(self, partner, amount):
        """An open credit note of the customer that bills no subscription."""
        note = self.env['account.move'].with_company(self.company).create({
            'move_type': 'out_refund', 'partner_id': partner.id, 'invoice_date': self.START,
            'invoice_line_ids': [Command.create({'name': 'Goodwill', 'quantity': 1, 'price_unit': amount, 'tax_ids': []})],
        })
        note.action_post()
        return note

    def pay_net(self, invoice):
        """Pay ``invoice`` online as the statement charges it, the customer's credit deducted."""
        service = self.env['liwan.payments.service']
        statement = self.env['liwan.payments.statement'].new({
            'partner_id': invoice.commercial_partner_id.id, 'company_id': invoice.company_id.root_id.id,
        })
        account = service._liwan_statement_account(statement)
        method = self.env.ref('payment.payment_method_unknown')
        provider = self.env['payment.provider'].create({
            'name': 'Statement provider', 'code': 'none', 'state': 'test', 'company_id': self.company.id,
            'payment_method_ids': [Command.set(method.ids)],
        })
        bank = self.env['account.journal'].search([('company_id', '=', self.company.id), ('type', '=', 'bank')], limit=1)
        bank.inbound_payment_method_line_ids[:1].payment_provider_id = provider
        self.assertEqual(provider.journal_id, bank)
        transaction = self.env['payment.transaction'].create({
            'provider_id': provider.id, 'payment_method_id': method.id, 'currency_id': invoice.currency_id.id,
            'partner_id': invoice.partner_id.id, 'reference': 'SUB-NET-1', 'operation': 'online_redirect',
            'amount': account.due_on(invoice), 'liwan_statement_credit': account.deducted_from(invoice),
            'invoice_ids': [Command.set(invoice.ids)],
        })
        transaction._set_done()
        transaction._post_process()
        self.env.invalidate_all()
        return transaction

    def test_a_net_payment_with_a_credit_note_pays_the_subscription_and_does_not_void_it(self):
        """The credit is a note only; the card part is money, so the invoice is paid and not ``reversed``."""
        subscription, invoice = self.billed()
        note = self.note(invoice.partner_id, 50.0)
        transaction = self.pay_net(invoice)
        self.assertEqual((transaction.amount, transaction.liwan_statement_credit), (invoice.amount_total - 50.0, 50.0))
        self.assertIn(invoice.payment_state, ('paid', 'in_payment'))
        self.assertEqual(note.amount_residual, 0.0)
        self.assertEqual((subscription.status, subscription.charge_ids.settlement), ('active', 'paid'))
        self.assertNotIn('void', self.log_kinds(subscription))
        self.run_billing()
        self.assertEqual(self.invoices_of(subscription), invoice, 'the period is not invoiced again')
