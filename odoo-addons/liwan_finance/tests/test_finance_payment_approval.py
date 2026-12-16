# Part of Odoo. See LICENSE file for full copyright and licensing details.
from unittest.mock import patch

from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .common import MANAGER_LOGIN, MANAGER_PASSWORD
from .test_finance_idempotency import KeyedPost
from .write_common import INVOICES, PASSWORD, PAYMENTS, LiwanFinanceWriteCase

SETTINGS = '/api/v1/finance/settings'
MANAGE = ['finance.invoices.read', 'finance.payments.read', 'finance.payments.manage']


@tagged('post_install', '-at_install', 'liwan')
class TestFinancePaymentApproval(KeyedPost, LiwanFinanceWriteCase):

    def mode(self, value='draft_then_post'):
        settings = self.api('GET', SETTINGS).json()
        response = self.api('PATCH', SETTINGS, json={'revision': settings['revision'], 'payment_posting_mode': value})
        self.assertEqual(response.status_code, 200, response.text)

    def register(self, invoices, **values):
        response = self.api('POST', PAYMENTS, json=self.pay_body(invoices, **values))
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def standalone(self):
        return {'payment_type': 'inbound', 'partner_id': self.partner.id, 'amount': 20,
                'payment_date': '2026-10-19', 'journal_id': self.bank.id}

    def test_register_keeps_real_draft_and_settles_once_even_after_mode_switch(self):
        invoices = [self.posted_invoice(), self.posted_invoice()]
        self.mode()
        draft = self.register(invoices)
        path = f"{PAYMENTS}/{draft['id']}"
        self.assertEqual(self.api('GET', path).json(), draft)
        self.assertEqual((draft['state'], draft['invoices'], draft['unallocated']), ('draft', [], 0))
        self.assertEqual({(row['invoice']['id'], row['amount'], row['currency']) for row in draft['intended_allocations']},
                         {(invoice['id'], 1150, 'SAR') for invoice in invoices})
        payment = self.env['account.payment'].browse(draft['id'])
        self.assertFalse(payment.move_id or payment.invoice_ids)
        for invoice in invoices:
            self.assertEqual(self.api('GET', f"{INVOICES}/{invoice['id']}").json()['amount_residual'], 1150)
        with self.assertRaises(AccessError):
            payment.liwan_intent_ids.unlink()
        self.assertEqual(self.api('PATCH', path, json={'amount': 30}).status_code, 422)
        self.mode('immediate')
        count = self.env['account.payment'].search_count([])
        posted = self.api('POST', f'{path}/post')
        self.assertEqual(posted.status_code, 200, posted.text)
        self.assertEqual((posted.json()['id'], posted.json()['intended_allocations']), (payment.id, []))
        self.assertEqual({row['id'] for row in posted.json()['invoices']}, {i['id'] for i in invoices})
        self.assertEqual(self.env['account.payment'].search_count([]), count)
        self.assertRefused(self.api('POST', f'{path}/post'), 422, 'not_draft')

    def test_partial_payment_changes_residual_and_invalidates_other_intent(self):
        self.mode()
        invoice = self.posted_invoice()
        first = self.register([invoice], amount=500)
        second = self.register([invoice])
        self.assertEqual(first['intended_allocations'][0]['amount'], 500)
        self.assertEqual(self.api('POST', f"{PAYMENTS}/{first['id']}/post").status_code, 200)
        path = f"{PAYMENTS}/{second['id']}"
        self.assertRefused(self.api('POST', f'{path}/post'), 422, 'payment_intent_stale')
        self.assertEqual(self.api('GET', f"{INVOICES}/{invoice['id']}").json()['amount_residual'], 650)
        self.assertFalse(self.env['account.payment'].browse(second['id']).move_id)
        self.assertEqual(self.api('POST', f'{path}/cancel').json()['intended_allocations'], [])

    def test_draft_discount_reuses_ce_writeoff_at_post(self):
        term = self.env['account.payment.term'].create({
            'name': '2% within ten days', 'company_id': self.company.id, 'early_discount': True,
            'discount_days': 10, 'discount_percentage': 2,
            'line_ids': [Command.create({'value': 'percent', 'value_amount': 100, 'nb_days': 30})],
        })
        invoice = self.posted_invoice(self.invoice_body(payment_term_id=term.id))
        items = self.env['account.move'].browse(invoice['id']).line_ids.filtered('discount_date')
        amount = abs(sum(items.mapped('discount_amount_currency')))
        self.assertTrue(0 < amount < invoice['amount_residual'])
        self.mode()
        draft = self.register([invoice], amount=amount)
        payment = self.env['account.payment'].browse(draft['id'])
        self.assertFalse(payment.move_id)
        result = self.api('POST', f'{PAYMENTS}/{payment.id}/post')
        self.assertEqual(result.status_code, 200, result.text)
        self.assertGreater(len(payment.move_id.line_ids), 2)
        self.assertEqual(self.api('GET', f"{INVOICES}/{invoice['id']}").json()['amount_residual'], 0)

    def test_rate_drift_refuses_without_reconciling_foreign_items(self):
        usd = self.env.ref('base.USD')
        usd.active = True
        rate = self.env['res.currency.rate'].with_company(self.company).create({
            'currency_id': usd.id, 'company_id': self.company.id, 'name': '2026-10-18', 'rate': 0.5,
        })
        invoice = self.posted_invoice(self.invoice_body(currency='USD'))
        self.mode()
        draft = self.register([invoice])
        self.assertEqual(draft['intended_allocations'][0]['currency'], 'USD')
        rate.rate = 0.25
        self.assertRefused(self.api('POST', f"{PAYMENTS}/{draft['id']}/post"), 422, 'payment_intent_stale')
        self.assertFalse(self.env['account.payment'].browse(draft['id']).move_id)

    def test_missing_counterpart_and_failed_reconciliation_leave_the_invoice_open(self):
        invoice = self.posted_invoice()
        self.mode()
        payments = self.env['account.payment']
        with patch.object(type(payments), '_get_outstanding_account', return_value=self.env['account.account']):
            response = self.api('POST', PAYMENTS, json=self.pay_body([invoice]))
            self.assertRefused(response, 422, 'invalid', 'journal_id')
        draft = self.register([invoice])
        path = f"{PAYMENTS}/{draft['id']}"
        with patch.object(type(self.env['account.payment.register']), '_reconcile_payments', return_value=None):
            self.assertRefused(self.api('POST', f'{path}/post'), 422, 'payment_intent_stale')
        self.assertEqual(self.api('GET', path).json(), draft)
        self.assertFalse(payments.browse(draft['id']).move_id)
        self.assertEqual(self.api('GET', f"{INVOICES}/{invoice['id']}").json()['amount_residual'], 1150)

    def test_draft_create_refuses_forged_wizard_inputs_and_marker_context(self):
        payments = self.env['account.payment'].with_context(**{'liwan.finance.payment_register': [1]})
        with self.assertRaises(AccessError):
            payments.create({'journal_id': self.bank.id, 'amount': 10, 'partner_id': self.partner.id, 'force_balance': 1})

    def test_manage_only_can_prepare_but_neither_post_nor_bypass_by_state(self):
        clerk = self.user_with('payment_maker', MANAGE)
        self.authenticate(clerk.login, PASSWORD)
        self.assertRefused(self.api('POST', f'{PAYMENTS}/standalone', json=self.standalone()), 403, 'forbidden')
        self.authenticate(MANAGER_LOGIN, MANAGER_PASSWORD)
        self.mode()
        self.authenticate(clerk.login, PASSWORD)
        result = self.api('POST', f'{PAYMENTS}/standalone', json=self.standalone())
        self.assertEqual(result.status_code, 201, result.text)
        payment = self.env['account.payment'].with_user(clerk).browse(result.json()['id'])
        self.assertEqual(payment.state, 'draft')
        for operation in (payment.action_post, payment.action_validate, lambda: payment.write({'state': 'in_process'})):
            with self.assertRaises(UserError), self.env.cr.savepoint():
                operation()
        self.assertFalse(payment.move_id)
        self.assertRefused(self.api('POST', f'{PAYMENTS}/{payment.id}/post'), 403, 'forbidden')

    def test_replay_of_immediate_result_requires_current_post_grant(self):
        poster = self.user_with('payment_poster', [*MANAGE, 'finance.payments.post'])
        self.authenticate(poster.login, PASSWORD)
        path = f'{PAYMENTS}/standalone'
        first = self.send(path, self.standalone(), 'immediate-payment')
        self.assertEqual(first.status_code, 201, first.text)
        self.user_with('payment_downgraded', MANAGE)
        role = self.env['liwan.access.role'].search([('key', '=', 'payment_downgraded')])
        self.env['liwan.access.service']._liwan_replace_assignments(poster, [{'role_id': role.id, 'company_id': self.company.id}])
        self.authenticate(poster.login, PASSWORD)
        self.assertRefused(self.send(path, self.standalone(), 'immediate-payment'), 403, 'forbidden')
        payment = f"{PAYMENTS}/{first.json()['id']}"
        self.assertNotIn('cancel', self.api('GET', payment).json()['allowed_actions'])
        self.assertRefused(self.api('POST', f'{payment}/cancel'), 403, 'forbidden')
        with self.assertRaises(AccessError), self.env.cr.savepoint():
            self.env['account.payment'].with_user(poster).browse(first.json()['id']).action_cancel()

    def test_transfer_drafts_reconcile_together_from_inbound(self):
        self.mode()
        cash = self._journal(self.company, 'cash') or self.env['account.journal'].create({
            'name': 'Petty cash', 'type': 'cash', 'code': 'PCSH', 'company_id': self.company.id,
        })
        response = self.api('POST', f'{PAYMENTS}/transfer', json={
            'from_journal_id': self.bank.id, 'to_journal_id': cash.id, 'amount': 70, 'payment_date': '2026-10-20',
        })
        self.assertEqual(response.status_code, 201, response.text)
        outbound, inbound = response.json()['outbound'], response.json()['inbound']
        self.assertEqual(inbound['paired_payment']['id'], outbound['id'])
        legs = self.env['account.payment'].browse([outbound['id'], inbound['id']])
        self.assertEqual(legs.mapped('state'), ['draft', 'draft'])
        self.assertFalse(legs.move_id)
        with self.assertRaises(UserError):
            legs[0].action_post()
        result = self.api('POST', f"{PAYMENTS}/{inbound['id']}/post")
        self.assertEqual(result.status_code, 200, result.text)
        lines = legs.move_id.line_ids.filtered(lambda line: line.account_id == self.company.transfer_account_id)
        self.assertEqual(lines.mapped('reconciled'), [True, True])
