# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Money paths attacked from the outside: one live invoice per period, a payment that moves the coverage once, and the
users, gates and commercial modes the run and the hooks have to work under."""
from datetime import date
from unittest.mock import patch

from odoo import SUPERUSER_ID, Command
from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import BILLING_CRON, SubscriptionsFinanceCase
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_subscriptions.tests.common import billing_period

INVOICES = '/api/v1/finance/invoices'
PAYMENTS = '/api/v1/finance/payments'
BANK_LINES = '/api/v1/finance/bank-statement-lines'
PROCESS = '/api/v1/finance/approval-processes/customer_invoice'
PAY_DAY = date(2025, 3, 12)


class AdversarialCase(SubscriptionsFinanceCase):

    def waiting_draft(self, **kwargs):
        """A subscription whose first invoice Finance refused to post: the draft the run left behind."""
        subscription = self.make(founding_in=0, **kwargs)
        self.today = subscription.founding_ends_on
        with patch.object(type(self.env['account.move']), 'action_post', side_effect=UserError('refused')):
            self.run_billing()
        return subscription, self.invoices_of(subscription)

    def receivable(self, move):
        return move.line_ids.filtered(lambda line: line.account_id.account_type == 'asset_receivable')

    def register_for_vat(self):
        self.company.write({'vat': '300000000000003', 'liwan_vat_registered': True})

    def bank_journal(self):
        return self.env['account.journal'].search([('company_id', '=', self.company.id), ('type', '=', 'bank')], limit=1)

    def write_off(self, invoice):
        """Clear the invoice with a journal entry against an expense account: no money."""
        journal = self.env['account.journal'].search([('company_id', '=', self.company.id), ('type', '=', 'general')], limit=1)
        expense = self.env['account.account'].search([('account_type', '=', 'expense')], limit=1)
        receivable = self.receivable(invoice)
        entry = self.env['account.move'].create({
            'move_type': 'entry', 'journal_id': journal.id, 'date': invoice.date,
            'line_ids': [
                Command.create({'account_id': expense.id, 'debit': invoice.amount_total}),
                Command.create({'account_id': receivable.account_id.id, 'partner_id': invoice.partner_id.id, 'credit': invoice.amount_total}),
            ],
        })
        entry.action_post()
        (receivable + entry.line_ids.filtered(lambda line: line.account_id == receivable.account_id)).reconcile()
        self.env.invalidate_all()

    def partial_note(self, invoice, unit_price):
        """A posted credit note of ``unit_price`` against ``invoice``, not reconciled."""
        note = invoice._reverse_moves([{'date': invoice.date}])
        note.write({'invoice_line_ids': [
            Command.clear(), Command.create({'name': 'partial credit', 'quantity': 1, 'price_unit': unit_price}),
        ]})
        note.action_post()
        return note

    def reopened_invoice(self):
        """A posted invoice no charge carries any more: a full credit note voided it and the note was then cancelled."""
        subscription, invoice = self.billed()
        note = invoice._reverse_moves([{'date': invoice.date}], cancel=True)
        note.button_cancel()
        self.env.invalidate_all()
        self.assertEqual((invoice.state, invoice.payment_state, subscription.charge_ids.invoice_id), ('posted', 'not_paid', 0))
        return subscription, invoice


@tagged('post_install', '-at_install', 'liwan')
class TestOneInvoicePerPeriod(AdversarialCase):

    def test_a_reopened_invoice_paid_before_the_next_run_is_not_billed_a_second_time(self):
        subscription, invoice = self.reopened_invoice()
        self.register_payment(invoice)
        self.run_billing()
        self.assertEqual(self.invoices_of(subscription), invoice, 'the period was billed twice')

    def test_a_reopened_invoice_partly_paid_before_the_next_run_is_not_billed_a_second_time(self):
        subscription, invoice = self.reopened_invoice()
        self.register_payment(invoice, amount=300.0)
        self.run_billing()
        self.assertEqual(self.invoices_of(subscription), invoice, 'the period was billed twice')

    def test_the_draft_of_a_period_covered_by_hand_is_not_issued_as_the_next_period(self):
        subscription, _draft = self.waiting_draft()
        first_start = subscription.founding_ends_on
        subscription.with_user(self.manager)._liwan_manual_settle('paid in cash', 'activate', *billing_period(subscription.founding_ends_on))
        self.env.invalidate_all()
        self.assertEqual(subscription.status, 'active')
        self.today = self.day(1, subscription.paid_until)
        self.run_billing()
        charge = subscription.charge_ids.filtered(lambda row: row.sequence == 1)
        invoice = self.env['account.move'].browse(charge.invoice_id)
        self.assertNotEqual(charge.period_start, first_start)
        self.assertEqual(
            (invoice.invoice_origin, invoice.invoice_date),
            (f'{subscription.reference} {charge.period_start}/{charge.period_end}', self.today),
            'the invoice of the second period carries the label and date of the first',
        )

    def test_the_draft_of_a_period_covered_by_hand_cannot_be_posted_by_hand_as_the_next_period(self):
        subscription, draft = self.waiting_draft()
        subscription.with_user(self.manager)._liwan_manual_settle('paid in cash', 'activate', *billing_period(subscription.founding_ends_on))
        self.env.invalidate_all()
        with self.assertRaises(UserError):
            draft.action_post()

    def test_a_locked_period_keeps_one_draft_and_posts_it_once_after_the_lock_is_lifted(self):
        self.company.fiscalyear_lock_date = date(2025, 3, 31)
        subscription = self.make(founding_in=0)
        self.today = subscription.founding_ends_on
        self.run_billing()
        self.run_billing()
        draft = self.invoices_of(subscription)
        self.assertEqual((len(draft), draft.state, len(subscription.charge_ids)), (1, 'draft', 0))
        subscription._liwan_settle_timers()
        self.assertFalse(subscription.grace_ends_on)
        self.company.fiscalyear_lock_date = False
        self.run_billing()
        self.run_billing()
        self.assertEqual((self.invoices_of(subscription), draft.state), (draft, 'posted'))
        self.assertEqual((len(subscription.charge_ids), subscription.charge_ids.invoice_id), (1, draft.id))

    def test_an_approval_policy_holds_the_draft_until_it_is_approved(self):
        self.configure_finance(modules={'approvals': True})
        revision = self.api_as(self.finance_boss, 'GET', '/api/v1/finance/settings').json()['revision']
        bound = self.api_as(self.finance_boss, 'POST', f'{PROCESS}/default', {'revision': revision})
        self.assertEqual(bound.status_code, 201, bound.text)
        self.configure_finance(policy={'customer_invoice': {'approval': 'always'}})
        subscription = self.make(founding_in=0)
        self.today = subscription.founding_ends_on
        self.run_billing()
        self.run_billing()
        draft = self.invoices_of(subscription)
        self.assertEqual((len(draft), draft.state, len(subscription.charge_ids)), (1, 'draft', 0))
        url = f'{INVOICES}/{draft.id}'
        summary = self.api_as(self.accountant, 'GET', url).json()['approval']
        submitted = self.api_as(self.accountant, 'POST', f'{url}/approval/submit', {
            'document_revision': summary['document_revision'],
        })
        self.assertEqual(submitted.status_code, 201, submitted.text)
        decision = {key: submitted.json()['approval'][key] for key in ('request_id', 'revision')}
        self.run_billing()
        self.assertEqual((self.invoices_of(subscription), draft.state), (draft, 'draft'))
        approved = self.api_as(self.finance_boss, 'POST', f'{url}/approval/approve', decision)
        self.assertEqual(approved.status_code, 200, approved.text)
        self.env.invalidate_all()
        self.run_billing()
        self.run_billing()
        self.assertEqual((self.invoices_of(subscription), draft.state), (draft, 'posted'))
        self.assertEqual(subscription.charge_ids.invoice_id, draft.id)

    def test_one_broken_subscription_does_not_stop_the_others_and_is_invoiced_once_on_retry(self):
        broken = self.make(founding_in=0)
        healthy = self.make(founding_in=0)
        self.today = broken.founding_ends_on
        create = type(self.env['liwan.subscription'])._liwan_create

        crash = 'crash after create'

        def explode(subscription, due):
            if subscription.id == broken.id:
                create(subscription, due)
                raise RuntimeError(crash)
            return create(subscription, due)

        with patch.object(type(self.env['liwan.subscription']), '_liwan_create', explode):
            self.run_billing()
        self.assertFalse(self.invoices_of(broken))
        self.assertFalse(broken.charge_ids)
        self.assertEqual(self.invoices_of(healthy).state, 'posted')
        self.run_billing()
        self.assertEqual((len(self.invoices_of(broken)), len(self.invoices_of(healthy))), (1, 1))

    def test_the_configured_cron_action_invoices_once(self):
        subscription = self.make(founding_in=0)
        self.today = subscription.founding_ends_on
        cron = self.env.ref(BILLING_CRON)
        self.assertEqual((cron.user_id.id, cron.active), (SUPERUSER_ID, True))
        for _ in range(2):
            cron.ir_actions_server_id.with_user(cron.user_id).run()
            self.env.invalidate_all()
        self.assertEqual(self.invoices_of(subscription).state, 'posted')
        self.assertEqual(len(subscription.charge_ids), 1)


@tagged('post_install', '-at_install', 'liwan')
class TestCoverageMovesOnce(AdversarialCase):

    def test_the_paid_hook_firing_twice_moves_the_coverage_once(self):
        subscription, invoice = self.billed()
        self.register_payment(invoice)
        paid_until = subscription.paid_until
        invoice._invoice_paid_hook()
        invoice._invoice_paid_hook()
        self.run_billing()
        self.assertEqual(subscription.paid_until, paid_until)
        self.assertEqual(self.log_kinds(subscription).count('status'), 1)

    def test_unreconciling_and_reconciling_again_moves_the_coverage_once_and_bills_nothing_again(self):
        subscription, invoice = self.billed()
        self.register_payment(invoice)
        paid_until = subscription.paid_until
        receivable = self.receivable(invoice)
        counterpart = receivable.matched_credit_ids.credit_move_id
        receivable.remove_move_reconcile()
        self.env.invalidate_all()
        self.assertEqual(invoice.payment_state, 'not_paid')
        self.run_billing()
        self.assertEqual((self.invoices_of(subscription), invoice.state), (invoice, 'posted'))
        (receivable + counterpart).reconcile()
        self.env.invalidate_all()
        self.run_billing()
        self.assertEqual((subscription.paid_until, len(subscription.charge_ids)), (paid_until, 1))
        self.assertEqual(self.invoices_of(subscription), invoice)

    def test_a_write_off_alone_is_not_a_payment(self):
        subscription, invoice = self.billed()
        self.write_off(invoice)
        self.assertEqual(invoice.payment_state, 'paid')
        self.run_billing()
        self.assertEqual((subscription.status, subscription.charge_ids.settlement), ('founding', False))
        self.assertEqual(self.invoices_of(subscription), invoice)

    def test_a_partial_credit_note_then_the_rest_in_money_is_one_payment(self):
        subscription, invoice = self.billed()
        note = self.partial_note(invoice, 200.0)
        (self.receivable(invoice) + self.receivable(note)).reconcile()
        self.env.invalidate_all()
        self.assertEqual((invoice.payment_state, subscription.charge_ids.settlement), ('partial', False))
        self.register_payment(invoice)
        self.run_billing()
        self.assertEqual((subscription.status, subscription.charge_ids.settlement), ('active', 'paid'))
        self.assertEqual(self.invoices_of(subscription), invoice)

    def test_two_partial_credit_notes_paid_back_together_are_one_full_refund(self):
        subscription, invoice = self.billed()
        self.register_payment(invoice)
        first = self.partial_note(invoice, 200.0)
        self.register_payment(first)
        self.assertEqual((subscription.status, subscription.charge_ids.refunded_on), ('active', False))
        second = self.partial_note(invoice, 500.0)
        self.register_payment(second)
        self.assertEqual((subscription.status, subscription.charge_ids.refunded_on), ('ended', self.today))

    def taxed_products(self, **tax_values):
        """A VAT-registered company whose two products carry the chart's 15% sale tax."""
        self.register_for_vat()
        tax = self.env['account.tax'].search([
            ('company_id', '=', self.company.id), ('type_tax_use', '=', 'sale'),
            ('amount_type', '=', 'percent'), ('amount', '=', 15),
        ], limit=1)
        self.assertTrue(tax)
        tax.write(tax_values)
        (self.crm | self.desk).taxes_id = [Command.set(tax.ids)]
        # Registering adds the ZATCA format back to the journals; these cases are about amounts, not onboarding.
        zatca = self.env.ref('l10n_sa_edi.edi_sa_zatca', raise_if_not_found=False)
        if zatca:
            self.env['account.journal'].search([('company_id', '=', self.company.id)]).edi_format_ids = [Command.unlink(zatca.id)]
        return tax

    def assert_billed_with_vat(self):
        subscription, invoice = self.billed()
        self.assertEqual(len(invoice), 1, 'the VAT-registered company got no invoice')
        self.assertEqual((invoice.state, invoice.amount_untaxed, invoice.amount_total), ('posted', 700.0, 805.0))
        self.register_payment(invoice)
        self.assertEqual(subscription.status, 'active')

    def test_vat_is_added_to_the_price_when_the_tax_is_not_included(self):
        self.assertFalse(self.taxed_products(price_include_override='tax_excluded').price_include)
        self.assert_billed_with_vat()

    def test_vat_is_added_to_the_price_under_the_default_tax_included_mode(self):
        """LiwanOS starts every company at ``tax_included``; a subscription's unit price is tax exclusive."""
        self.assertEqual(self.company.account_price_include, 'tax_included')
        self.assertTrue(self.taxed_products().price_include)
        self.assert_billed_with_vat()

    def test_a_company_not_registered_for_vat_invoices_a_product_made_after_its_chart(self):
        later = self.product('Subscriptions Later', 'APP-LATER', 50.0)
        _subscription, invoice = self.billed(lines=[{'product_id': later.id, 'quantity': 1, 'unit_price': 50.0}])
        self.assertEqual((invoice.state, invoice.amount_total), ('posted', 50.0))

    def test_an_unonboarded_zatca_journal_keeps_the_draft_and_starts_no_clock(self):
        zatca = self.env.ref('l10n_sa_edi.edi_sa_zatca', raise_if_not_found=False)
        if not zatca:
            self.skipTest('l10n_sa_edi is not installed: the ZATCA gate was not checked')
        self.register_for_vat()
        journal = self.env['account.journal'].search([('company_id', '=', self.company.id), ('type', '=', 'sale')], limit=1)
        journal.edi_format_ids = [Command.link(zatca.id)]
        subscription = self.make(founding_in=0)
        self.today = subscription.founding_ends_on
        self.run_billing()
        self.run_billing()
        draft = self.invoices_of(subscription)
        self.assertEqual((len(draft), draft.state, len(subscription.charge_ids)), (1, 'draft', 0))
        subscription._liwan_settle_timers()
        self.assertFalse(subscription.grace_ends_on)


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceUsersReport(AdversarialCase):

    def test_a_finance_only_user_pays_through_the_finance_route(self):
        subscription, invoice = self.billed()
        response = self.api_as(self.accountant, 'POST', PAYMENTS, {
            'invoice_ids': [invoice.id], 'amount': 700, 'payment_date': PAY_DAY.isoformat(),
            'journal_id': self.bank_journal().id,
        })
        self.assertIn(response.status_code, (200, 201), response.text)
        self.env.invalidate_all()
        self.assertEqual((subscription.status, subscription.charge_ids.settlement), ('active', 'paid'))

    def test_a_bank_reconciliation_only_user_settles_from_a_statement_and_it_is_reported(self):
        user = self.custom_user('subs_bank_only', ['finance.bank.read', 'finance.bank.manage'])
        self.assertFalse(user.has_group('liwan_subscriptions.group_cap_subscriptions_read'))
        subscription, invoice = self.billed()
        line = self.env['account.bank.statement.line'].create({
            'journal_id': self.bank_journal().id, 'date': PAY_DAY, 'payment_ref': invoice.name,
            'partner_id': invoice.partner_id.id, 'amount': 700,
        })
        response = self.api_as(user, 'POST', f'{BANK_LINES}/{line.id}/reconcile', {
            'move_line_ids': self.receivable(invoice).ids,
        })
        self.assertEqual(response.status_code, 200, response.text)
        self.env.invalidate_all()
        self.assertIn(invoice.payment_state, ('paid', 'in_payment'))
        self.assertFalse(invoice._get_reconciled_payments())
        self.assertEqual(invoice._get_reconciled_statement_lines(), line)
        self.assertEqual((subscription.status, subscription.charge_ids.settlement), ('active', 'paid'))
        paid_until = subscription.paid_until
        undone = self.api_as(user, 'POST', f'{BANK_LINES}/{line.id}/unreconcile')
        self.assertEqual(undone.status_code, 200, undone.text)
        again = self.api_as(user, 'POST', f'{BANK_LINES}/{line.id}/reconcile', {
            'move_line_ids': self.receivable(invoice).ids,
        })
        self.assertEqual(again.status_code, 200, again.text)
        self.env.invalidate_all()
        self.run_billing()
        self.assertEqual((subscription.paid_until, self.invoices_of(subscription)), (paid_until, invoice))

    def test_a_finance_only_user_cancels_an_unpaid_invoice_and_it_is_voided(self):
        subscription, invoice = self.billed()
        invoice.with_user(self.accountant).button_cancel()
        self.env.invalidate_all()
        self.assertEqual((invoice.state, subscription.charge_ids.invoice_id), ('cancel', 0))

    def test_a_finance_only_user_credits_an_unpaid_invoice_and_it_is_voided(self):
        subscription, invoice = self.billed()
        invoice.with_user(self.finance_boss)._reverse_moves([{'date': invoice.date}], cancel=True)
        self.env.invalidate_all()
        self.assertEqual((invoice.payment_state, subscription.charge_ids.invoice_id), ('reversed', 0))

    def test_a_finance_only_user_refunds_and_the_subscription_ends(self):
        subscription, invoice = self.billed()
        self.register_payment(invoice, user=self.accountant)
        note = invoice.with_user(self.finance_boss)._reverse_moves([{'date': invoice.date}])
        note.action_post()
        self.register_payment(note.with_env(self.env), user=self.accountant)
        self.assertEqual((subscription.status, subscription.charge_ids.refunded_on), ('ended', self.today))

    def test_a_finance_only_user_posts_a_waiting_draft_and_it_is_reported(self):
        subscription, draft = self.waiting_draft()
        response = self.api_as(self.finance_boss, 'POST', f'{INVOICES}/{draft.id}/post', {})
        self.assertEqual(response.status_code, 200, response.text)
        self.env.invalidate_all()
        self.assertEqual((draft.state, subscription.charge_ids.invoice_id), ('posted', draft.id))


@tagged('post_install', '-at_install', 'liwan')
class TestGatesAndModes(AdversarialCase):

    def assert_run_does_nothing_while_off(self, key):
        unpaid, invoice = self.billed()
        ended, open_invoice = self.billed()
        ended._liwan_end('the customer left')
        fresh = self.make(founding_in=0)
        set_probe_feature(self, key=key, enabled=False)
        self.env.cr.execute("UPDATE account_move SET state = 'cancel' WHERE id = %s", [invoice.id])
        self.env.invalidate_all()
        self.run_billing()
        self.assertFalse(self.invoices_of(fresh))
        self.assertEqual(unpaid.charge_ids.invoice_id, invoice.id)
        self.assertEqual(open_invoice.state, 'posted')

    def test_the_run_does_nothing_while_subscriptions_is_off(self):
        self.assert_run_does_nothing_while_off('subscriptions.enabled')

    def test_the_run_does_nothing_while_finance_is_off(self):
        self.assert_run_does_nothing_while_off('finance.enabled')

    def switch_mode(self, mode):
        profile = self.env.ref('liwan_platform.tenant_profile')
        source = {'saas': 'control_plane', 'non_saas': 'local_policy'}[mode]
        self.env.cr.execute(
            'UPDATE liwan_tenant_profile SET commercial_mode=%s, entitlement_source=%s, valid_until=NULL WHERE id=%s',
            [mode, source, profile.id],
        )
        profile.invalidate_recordset()
        self.assertEqual(profile.commercial_mode, mode)

    def test_the_run_and_the_payment_work_in_both_commercial_modes(self):
        for mode in ('saas', 'non_saas'):
            with self.subTest(mode=mode):
                self.switch_mode(mode)
                self.today = self.START
                subscription, invoice = self.billed()
                self.assertEqual(invoice.state, 'posted')
                self.register_payment(invoice, user=self.accountant)
                self.assertEqual(subscription.status, 'active')
