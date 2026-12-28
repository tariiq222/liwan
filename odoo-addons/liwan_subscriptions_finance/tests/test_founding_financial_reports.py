# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Accounting reports retain completed money, and a partial return seals a still provisional workspace."""
from unittest.mock import patch

from odoo.tests import tagged

from .common import SubscriptionsFinanceCase
from odoo.addons.liwan_integrations_sa.models.constants import INTEGRATION_USER
from odoo.addons.liwan_integrations_sa.models.ir_http import (
    AUTH_CONTEXT,
    OK,
    IntegrationAuth,
)
from odoo.addons.liwan_subscriptions.tests.test_founding_execution_wire import binding

SCOPE = 'subscriptions.founding.execute'


@tagged('post_install', '-at_install', 'liwan')
class TestFoundingFinancialReports(SubscriptionsFinanceCase):

    def provisional_paid_invoice(self):
        subscription, invoice = self.billed()
        key, _value = self.env['liwan.integration.key'].with_company(self.company)._liwan_create_key({
            'name': 'Founding accounting reports', 'kind': 'secret', 'scopes': [SCOPE],
        })
        machine = subscription.with_user(self.env.ref(INTEGRATION_USER)).with_context(**{
            'allowed_company_ids': self.company.ids,
            AUTH_CONTEXT: IntegrationAuth(OK, key_id=key.id, company_id=self.company.id, scope=SCOPE),
        })
        bound = {**binding(), 'subscription_id': subscription.id, 'source_revision': subscription.revision}
        issued = machine._liwan_founding_execution({'action': 'issue', 'binding': bound})
        self.assertTrue(issued['ok'], issued)
        grant = issued['grant']
        for action in ('consume', 'publish'):
            self.assertTrue(machine._liwan_founding_execution({'action': action, 'binding': bound, 'grant': grant})['ok'])
        self.assertTrue(machine._liwan_founding_execution({
            'action': 'deliver', 'binding': bound, 'grant': grant, 'workspace_url': 'https://acme.example.sa',
        })['ok'])
        self.register_payment(invoice)
        self.assertEqual((subscription.status, subscription.charge_ids.settlement), ('founding', 'paid'))
        return subscription, invoice, machine, bound, grant

    def test_recording_a_partial_outbound_refund_seals_provisional_delivery(self):
        subscription, invoice, machine, bound, grant = self.provisional_paid_invoice()
        note = self.credit_note(invoice)
        self.register_payment(note, amount=50.0)
        self.assertEqual(note.payment_state, 'partial')
        self.assertTrue(note._get_reconciled_payments().filtered(lambda payment: payment.payment_type == 'outbound'))
        self.assertFalse(subscription.charge_ids.refunded_on, 'a partial return is not a full period refund')
        self.assertEqual(subscription._liwan_founding_execution_record().state, 'closing')
        self.assertEqual((subscription.status, subscription.delivery_state), ('founding', 'failed'))
        self.assertTrue(subscription.delivery_failed_at)
        self.assertFalse(subscription.workspace_url)
        self.assertEqual(machine._liwan_founding_execution({
            'action': 'confirm', 'binding': bound, 'grant': grant,
        }), {'ok': False, 'reason': 'terminal'})

    def test_recording_a_full_refund_keeps_the_fact_and_waits_for_stopped_proof(self):
        subscription, invoice, _machine, _bound, _grant = self.provisional_paid_invoice()
        note = self.credit_note(invoice)
        self.register_payment(note)
        self.assertIn(note.payment_state, ('paid', 'in_payment'))
        self.assertEqual(subscription.charge_ids.refunded_on, self.today)
        self.assertEqual(subscription._liwan_founding_execution_record().state, 'closing')
        self.assertEqual(subscription.status, 'founding')
        self.assertFalse(subscription.workspace_url)
        self.assertFalse(subscription._liwan_founding_financial_permission()['allowed'])

    def test_partial_bank_statement_return_without_payment_seals_provisional_delivery(self):
        subscription, invoice, machine, bound, grant = self.provisional_paid_invoice()
        note = self.credit_note(invoice)
        bank = self.env['account.journal'].search([('company_id', '=', self.company.id), ('type', '=', 'bank')], limit=1)
        statement = self.env['account.bank.statement.line'].create({
            'journal_id': bank.id, 'date': invoice.date, 'payment_ref': 'Actual partial bank return',
            'partner_id': invoice.partner_id.id, 'amount': -50.0,
        })
        receivable = note.line_ids.filtered(lambda line: line.account_id.account_type == 'asset_receivable')
        response = self.api_as(self.finance_boss, 'POST', f'/api/v1/finance/bank-statement-lines/{statement.id}/reconcile', {
            'move_line_ids': receivable.ids,
        })
        self.assertEqual(response.status_code, 200, response.text)
        self.env.invalidate_all()
        self.assertEqual(note.payment_state, 'partial')
        self.assertFalse(note._get_reconciled_payments())
        self.assertEqual(note._get_reconciled_statement_lines(), statement)
        self.assertEqual(subscription._liwan_founding_execution_record().state, 'closing')
        self.assertFalse(subscription.charge_ids.refunded_on)
        self.assertFalse(subscription.workspace_url)
        self.assertEqual(machine._liwan_founding_execution({
            'action': 'confirm', 'binding': bound, 'grant': grant,
        }), {'ok': False, 'reason': 'terminal'})

    def test_paid_invoice_catch_up_seals_an_already_recorded_partial_refund_before_coverage(self):
        subscription, invoice, _machine, _bound, _grant = self.provisional_paid_invoice()
        note = self.credit_note(invoice)
        # Simulate a ledger import without the reconciliation hook; the real ledger/payment recording still happens.
        with patch.object(type(self.env['account.move.line']), '_reconcile_post_hook', lambda _lines, _data: None):
            self.register_payment(note, amount=50.0)
        self.assertEqual(note.payment_state, 'partial')
        invoice._liwan_report_settled()
        self.assertEqual(subscription._liwan_founding_execution_record().state, 'closing')
        self.assertEqual(subscription.status, 'founding')
        self.assertFalse(subscription.paid_until)

    def test_an_unpaid_correction_note_is_not_a_return_of_money(self):
        subscription, invoice, _machine, _bound, _grant = self.provisional_paid_invoice()
        self.credit_note(invoice)
        self.assertEqual(subscription._liwan_founding_execution_record().state, 'delivered')
        self.assertFalse(subscription.charge_ids.refunded_on)

    def bank_return(self, note, amount):
        bank = self.env['account.journal'].search([('company_id', '=', self.company.id), ('type', '=', 'bank')], limit=1)
        statement = self.env['account.bank.statement.line'].create({
            'journal_id': bank.id, 'date': note.date, 'payment_ref': 'External bank refund',
            'partner_id': note.partner_id.id, 'amount': -amount,
        })
        receivable = note.line_ids.filtered(lambda line: line.account_id.account_type == 'asset_receivable')
        response = self.api_as(self.finance_boss, 'POST', f'/api/v1/finance/bank-statement-lines/{statement.id}/reconcile', {
            'move_line_ids': receivable.ids,
        })
        self.assertEqual(response.status_code, 200, response.text)
        self.env.invalidate_all()

    def test_complete_bank_refund_and_split_bank_refund_mark_period_once(self):
        for split in (False, True):
            with self.subTest(split=split):
                subscription, invoice, _machine, _bound, _grant = self.provisional_paid_invoice()
                note = self.credit_note(invoice)
                if split:
                    self.bank_return(note, 50.0)
                    self.assertFalse(subscription.charge_ids.refunded_on)
                self.bank_return(note, note.amount_total - (50.0 if split else 0.0))
                self.assertEqual(subscription.charge_ids.refunded_on, self.today)
                invoice._liwan_report_settled()
                note._invoice_paid_hook()
                self.assertEqual(len(subscription.log_ids.filtered(lambda log: log.kind == 'refund')), 1)
                self.assertEqual(subscription._liwan_founding_execution_record().state, 'closing')
                self.assertEqual(subscription.status, 'founding')
                self.assertFalse(subscription.refund_due)

    def test_mixed_payment_and_bank_refund_marks_period_once(self):
        subscription, invoice, _machine, _bound, _grant = self.provisional_paid_invoice()
        note = self.credit_note(invoice)
        self.register_payment(note, amount=50.0)
        self.assertFalse(subscription.charge_ids.refunded_on)
        self.bank_return(note, note.amount_total - 50.0)
        self.assertEqual(subscription.charge_ids.refunded_on, self.today)
        self.assertEqual(len(subscription.log_ids.filtered(lambda log: log.kind == 'refund')), 1)

    def test_partial_money_and_accounting_credit_do_not_fake_a_whole_refund(self):
        subscription, invoice, _machine, _bound, _grant = self.provisional_paid_invoice()
        note = self.credit_note(invoice)
        self.register_payment(note, amount=50.0)
        receivable = invoice.line_ids.filtered(lambda line: line.account_id.account_type == 'asset_receivable')
        receivable.remove_move_reconcile()
        (receivable | note.line_ids.filtered(lambda line: line.account_id.account_type == 'asset_receivable')).reconcile()
        self.env.invalidate_all()
        self.assertIn(note.payment_state, ('paid', 'in_payment'))
        self.assertFalse(subscription.charge_ids.refunded_on)
        self.assertFalse(subscription.log_ids.filtered(lambda log: log.kind == 'refund'))

    def no_entry_return(self, notes, amount, currency=None):
        # CE otherwise forces an outstanding account (account.payment.create:910-916), even with an empty method account.
        # Exercise Odoo's native no-entry accounting mode, as Payments' existing refund fixtures do; keep its wizard real.
        self.patch(type(self.env['account.move']), '_get_invoice_in_payment_state', lambda move: 'in_payment')
        bank = self.env['account.journal'].search([('company_id', '=', self.company.id), ('type', '=', 'bank')], limit=1)
        method = bank.outbound_payment_method_line_ids.filtered(lambda line: line.code == 'manual')[:1]
        method.payment_account_id = False
        values = {'journal_id': bank.id, 'payment_method_line_id': method.id, 'amount': amount, 'group_payment': True}
        if currency:
            values['currency_id'] = currency.id
        wizard = self.env['account.payment.register'].with_context(active_model='account.move', active_ids=notes.ids).create(values)
        wizard.action_create_payments()
        self.env.invalidate_all()
        payments = notes.matched_payment_ids
        self.assertEqual(len(payments), 1)
        self.assertFalse(payments.move_id)
        self.assertEqual(payments.amount, amount)
        return payments

    def test_grouped_partial_no_entry_voucher_never_proves_two_full_note_returns(self):
        subscription, invoice, _machine, _bound, _grant = self.provisional_paid_invoice()
        notes = self.env['account.move']
        for _index in range(2):
            note = invoice._reverse_moves([{'date': invoice.date}])
            for line in note.invoice_line_ids.filtered(lambda item: item.display_type == 'product'):
                line.price_unit /= 2
            note.action_post()
            notes |= note
        payment = self.no_entry_return(notes, invoice.amount_total / 2)
        self.assertEqual(set(payment.invoice_ids.ids), set(notes.ids))
        notes._invoice_paid_hook()
        invoice._liwan_report_settled()
        self.assertLessEqual(sum(note._liwan_outbound_settled_amount() for note in notes), payment.amount)
        self.assertFalse(subscription.charge_ids.refunded_on)
        self.assertFalse(subscription.log_ids.filtered(lambda log: log.kind == 'refund'))
        self.assertEqual(subscription._liwan_founding_execution_record().state, 'closing')

    def test_single_note_no_entry_full_return_is_still_proved_once(self):
        subscription, invoice, _machine, _bound, _grant = self.provisional_paid_invoice()
        note = self.credit_note(invoice)
        self.no_entry_return(note, note.amount_total)
        note._invoice_paid_hook()
        invoice._liwan_report_settled()
        self.assertEqual(note._liwan_outbound_settled_amount(), note.amount_total)
        self.assertEqual(subscription.charge_ids.refunded_on, self.today)
        self.assertEqual(len(subscription.log_ids.filtered(lambda log: log.kind == 'refund')), 1)

    def test_foreign_currency_no_entry_voucher_does_not_prove_note_currency_amount(self):
        subscription, invoice, _machine, _bound, _grant = self.provisional_paid_invoice()
        note = self.credit_note(invoice)
        dollars = self.env.ref('base.USD')
        dollars.active = True
        payment = self.no_entry_return(note, note.amount_total, currency=dollars)
        self.assertEqual(payment.currency_id, dollars)
        self.assertNotEqual(payment.currency_id, note.currency_id)
        note._invoice_paid_hook()
        self.assertEqual(note._liwan_outbound_settled_amount(), 0.0)
        self.assertFalse(subscription.charge_ids.refunded_on)
