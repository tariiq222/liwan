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
