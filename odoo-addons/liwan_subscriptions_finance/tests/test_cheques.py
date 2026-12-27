# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A subscription invoice settled by a cheque is paid when the bank collects the cheque, never before."""
from unittest.mock import patch

from odoo import Command
from odoo.tests import new_test_user, tagged

from .cheque_common import ChequeCase
from .common import FINANCE_ACCOUNTANT
from .test_adversarial import PAY_DAY
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_subscriptions.tests.common import MANAGER_ROLE, billing_period


@tagged('post_install', '-at_install', 'liwan')
class TestChequeCollection(ChequeCase):

    def test_a_cheque_recorded_deposited_or_taken_out_of_its_deposit_is_not_a_payment(self):
        subscription, invoice = self.billed()
        cheque = self.record_cheque(invoice)
        self.assertEqual(cheque._liwan_cheque_status(), 'in_hand')
        self.assert_waiting(subscription, invoice)
        deposit = self.deposit_cheques(cheque)
        self.assertEqual(cheque._liwan_cheque_status(), 'deposited')
        self.assert_waiting(subscription, invoice)
        deposit.backtodraft()
        self.env.invalidate_all()
        self.assert_waiting(subscription, invoice)

    def test_the_bank_match_of_the_cheque_activates_the_subscription_once(self):
        subscription, invoice = self.billed()
        self.collect(self.record_cheque(invoice))
        self.assert_paid_once(subscription, invoice)

    def test_the_bank_match_of_a_deposit_activates_every_subscription_in_it(self):
        pairs = [self.billed()]
        self.today = self.START
        pairs.append(self.billed())
        deposit = self.deposit_cheques(*(self.record_cheque(invoice) for _subscription, invoice in pairs))
        self.bank_match(deposit._liwan_deposit_counterpart())
        for subscription, invoice in pairs:
            self.assert_paid_once(subscription, invoice)

    def test_a_renewal_moves_the_coverage_only_on_collection(self):
        subscription, first = self.billed()
        self.register_payment(first)
        covered = subscription.paid_until
        self.today = self.day(1, covered)
        self.run_billing()
        renewal = self.invoices_of(subscription) - first
        cheque = self.record_cheque(renewal)
        self.run_billing()
        self.assertEqual((renewal.payment_state, subscription.paid_until), ('paid', covered))
        self.assertFalse(subscription.charge_ids.filtered(lambda charge: charge.invoice_id == renewal.id).settlement)
        self.collect(cheque)
        self.assertGreater(subscription.paid_until, covered)
        self.assertEqual(self.paid_reports(subscription), 2)

    def test_a_cheque_collected_before_it_is_allocated_pays_at_the_allocation(self):
        subscription, invoice = self.billed()
        cheque = self.record_cheque(invoice)
        self.receivable(invoice).remove_move_reconcile()
        self.collect(cheque)
        self.assertEqual(subscription.status, 'founding')
        (self.receivable(invoice) | self.receivable(cheque.move_id)).reconcile()
        self.env.invalidate_all()
        self.assert_paid_once(subscription, invoice)

    def test_a_card_a_bank_line_and_cash_still_pay_at_once(self):
        cash = self.env['account.journal'].create({
            'name': 'Cash Box', 'code': 'CSHBX', 'type': 'cash', 'company_id': self.company.id,
        })
        cash.inbound_payment_method_line_ids.payment_account_id = cash.default_account_id
        for journal in (self.bank, cash):
            with self.subTest(journal=journal.type):
                self.today = self.START
                subscription, invoice = self.billed()
                self.env['account.payment.register'].with_context(
                    active_model='account.move', active_ids=invoice.ids,
                ).create({'journal_id': journal.id}).action_create_payments()
                self.env.invalidate_all()
                self.assertEqual(invoice._get_reconciled_payments().journal_id, journal)
                self.assert_paid_once(subscription, invoice)
        self.today = self.START
        subscription, invoice = self.billed()
        self.match_as(self.finance_boss, self.receivable(invoice))
        self.assertTrue(invoice._get_reconciled_statement_lines())
        self.assert_paid_once(subscription, invoice)


@tagged('post_install', '-at_install', 'liwan')
class TestChequeNeverCollected(ChequeCase):

    def test_a_bounce_in_hand_or_after_the_deposit_pays_nothing_and_a_card_replaces_it(self):
        for deposited in (False, True):
            with self.subTest(deposited=deposited):
                self.today = self.START
                subscription, invoice = self.billed()
                cheque = self.record_cheque(invoice)
                if deposited:
                    self.deposit_cheques(cheque)
                self.bounce(cheque)
                self.assertEqual(cheque._liwan_cheque_status(), 'bounced')
                self.run_billing()
                self.assertEqual(
                    (invoice.payment_state, subscription.status, subscription.charge_ids.settlement), ('not_paid', 'founding', False),
                )
                self.register_payment(invoice)
                self.assert_paid_once(subscription, invoice)

    def test_a_write_off_of_a_bounced_cheque_is_not_a_payment(self):
        subscription, invoice = self.billed()
        cheque = self.record_cheque(invoice)
        # What Finance's register wizard leaves: a link between the invoice and the payment that a bounce does not remove.
        invoice.matched_payment_ids = [Command.link(cheque.id)]
        self.bounce(cheque)
        self.assertIn(cheque, invoice.matched_payment_ids)
        self.assertIn(cheque.state, ('in_process', 'paid'))
        self.write_off(invoice)
        self.assert_waiting(subscription, invoice)

    def test_a_cancelled_cheque_is_not_a_payment(self):
        subscription, invoice = self.billed()
        cheque = self.record_cheque(invoice)
        cheque.action_cancel()
        self.env.invalidate_all()
        self.assertEqual((cheque.state, invoice.payment_state), ('canceled', 'not_paid'))
        self.run_billing()
        self.assertEqual((subscription.status, subscription.charge_ids.settlement), ('founding', False))
        self.write_off(invoice)
        self.assert_waiting(subscription, invoice)

    def test_an_invoice_announced_before_its_cheque_still_waits_for_the_collection(self):
        subscription, invoice = self.billed()
        self.write_off(invoice)
        self.assertTrue(invoice.liwan_paid_announced_at)
        self.receivable(invoice).remove_move_reconcile()
        self.env.invalidate_all()
        cheque = self.record_cheque(invoice)
        self.assert_waiting(subscription, invoice)
        self.collect(cheque)
        self.assert_paid_once(subscription, invoice)


@tagged('post_install', '-at_install', 'liwan')
class TestChequeWithOtherMoney(ChequeCase):

    def test_a_card_before_or_after_the_collection_completes_the_payment(self):
        for cheque_first in (True, False):
            with self.subTest(cheque_first=cheque_first):
                self.today = self.START
                subscription, invoice = self.billed()
                cheque = self.record_cheque(invoice, amount=300.0)
                if cheque_first:
                    self.collect(cheque)
                    self.assertEqual((invoice.payment_state, subscription.status), ('partial', 'founding'))
                    self.register_payment(invoice)
                else:
                    self.register_payment(invoice)
                    self.assert_waiting(subscription, invoice)
                    self.collect(cheque)
                self.assert_paid_once(subscription, invoice)

    def test_the_last_of_two_cheques_pays(self):
        subscription, invoice = self.billed()
        first, second = self.record_cheque(invoice, amount=300.0), self.record_cheque(invoice)
        self.collect(second)
        self.assert_waiting(subscription, invoice)
        self.collect(first)
        self.assert_paid_once(subscription, invoice)

    def test_a_partial_credit_note_and_a_cheque_of_the_rest_pay_on_collection(self):
        subscription, invoice = self.billed()
        note = self.partial_note(invoice, 200.0)
        (self.receivable(invoice) | self.receivable(note)).filtered(lambda line: not line.reconciled).reconcile()
        self.env.invalidate_all()
        self.assertEqual(invoice.amount_residual, 500.0)
        cheque = self.record_cheque(invoice)
        self.assert_waiting(subscription, invoice)
        self.collect(cheque)
        self.assert_paid_once(subscription, invoice)

    def test_a_full_credit_note_not_paid_out_leaves_the_period_paid_until_it_is_by_cheque_as_by_card(self):
        """The note posted while the cheque is uncollected changes nothing at the collection; the money going back does."""
        for by_cheque in (True, False):
            with self.subTest(by_cheque=by_cheque):
                self.today = self.START
                subscription, invoice = self.billed()
                if by_cheque:
                    cheque = self.record_cheque(invoice)
                    note = self.credit_note(invoice)
                    self.assert_waiting(subscription, invoice)
                    self.collect(cheque)
                else:
                    self.register_payment(invoice)
                    note = self.credit_note(invoice)
                self.assertEqual(note.payment_state, 'not_paid')
                self.assert_paid_once(subscription, invoice)
                charge = subscription.charge_ids
                self.assertFalse(charge.refunded_on)
                self.register_payment(note)
                self.assertEqual((subscription.status, charge.settlement, charge.refunded_on), ('ended', 'paid', self.today))

    def test_a_full_refund_paid_out_before_the_collection_ends_the_subscription_at_the_collection(self):
        subscription, invoice = self.billed()
        cheque = self.record_cheque(invoice)
        note = self.credit_note(invoice)
        self.register_payment(note)
        self.assertEqual((subscription.status, subscription.charge_ids.refunded_on), ('founding', False))
        self.collect(cheque)
        charge = subscription.charge_ids
        self.assertEqual((subscription.status, charge.settlement, charge.refunded_on), ('ended', 'paid', self.today))


@tagged('post_install', '-at_install', 'liwan')
class TestChequeAndTheRun(ChequeCase):

    def test_a_posted_invoice_adopted_with_an_uncollected_cheque_is_created_and_paid_on_collection(self):
        subscription, invoice = self.reopened_invoice()
        cheque = self.record_cheque(invoice)
        self.run_billing()
        self.assertEqual(subscription.charge_ids.invoice_id, invoice.id)
        self.assert_waiting(subscription, invoice)
        self.collect(cheque)
        self.assert_paid_once(subscription, invoice)

    def test_a_posted_invoice_adopted_after_the_collection_is_created_and_paid(self):
        subscription, invoice = self.reopened_invoice()
        self.collect(self.record_cheque(invoice))
        self.assertEqual(subscription.status, 'founding')
        self.run_billing()
        self.assert_paid_once(subscription, invoice)

    def test_a_collection_that_no_hook_told_is_reported_by_the_next_run(self):
        subscription, invoice = self.billed()
        cheque = self.record_cheque(invoice)
        with patch.object(type(self.env['liwan.subscription']), '_liwan_report_invoice_paid', return_value='applied'):
            self.collect(cheque)
        self.assertEqual(subscription.status, 'founding')
        self.run_billing()
        self.assert_paid_once(subscription, invoice)

    def test_a_cheque_collected_while_the_invoice_is_a_draft_pays_when_it_is_posted_again(self):
        subscription, invoice = self.billed()
        cheque = self.record_cheque(invoice)
        invoice.button_draft()
        self.collect(cheque)
        self.assertEqual((invoice.state, subscription.status, subscription.charge_ids.invoice_id), ('draft', 'founding', 0))
        invoice.action_post()
        self.env.invalidate_all()
        self.assert_paid_once(subscription, invoice)

    def test_a_cheque_collected_while_an_invoice_covered_by_hand_is_a_draft_is_reported_when_it_is_posted_again(self):
        """The charge is settled already, so the run never looks at it again: only the posting can tell the money."""
        subscription, invoice = self.billed()
        cheque = self.record_cheque(invoice)
        subscription.with_user(self.manager)._liwan_manual_settle('cheque received', 'activate', *billing_period(subscription.founding_ends_on))
        self.env.invalidate_all()
        charge, paid_until = subscription.charge_ids, subscription.paid_until
        invoice.button_draft()
        self.collect(cheque)
        self.assertEqual((charge.settlement, charge.invoice_id, self.paid_reports(subscription)), ('manual', invoice.id, 0))
        invoice.action_post()
        self.env.invalidate_all()
        self.assertEqual((charge.settlement, subscription.paid_until), ('paid', paid_until))
        self.assert_paid_once(subscription, invoice)

    def test_a_cheque_collected_after_the_end_settles_its_period_and_a_bounced_one_leaves_its_invoice_open(self):
        collected, invoice = self.billed()
        self.today = self.START
        returned, unpaid = self.billed()
        cheque, bad = self.record_cheque(invoice), self.record_cheque(unpaid)
        for subscription in (collected, returned):
            subscription._liwan_end('the customer left')
        self.run_billing()
        self.assertEqual((invoice.state, unpaid.state), ('posted', 'posted'))
        self.collect(cheque)
        charge = collected.charge_ids
        self.assertEqual((collected.status, charge.settlement, charge.paid_on_ended, collected.refund_due_at), ('ended', 'paid', False, False))
        self.bounce(bad)
        self.run_billing()
        # The cheque paused the grace, so the invoice of the served period stays a receivable.
        self.assertEqual((invoice.state, unpaid.state, returned.charge_ids.settlement), ('posted', 'posted', False))

    def test_a_cheque_that_paused_the_grace_and_is_collected_after_the_suspension_pays_its_own_period(self):
        subscription, invoice = self.billed()
        cheque = self.record_cheque(invoice)
        subscription._liwan_settle_timers()
        self.today = self.day(10)
        subscription._liwan_settle_timers()
        self.assertEqual(subscription.status, 'suspended')
        period_end = subscription.charge_ids.period_end
        self.collect(cheque)
        self.assertEqual((subscription.status, subscription.anchor_date, subscription.charge_ids.settlement), ('active', False, 'paid'))
        self.assertEqual(subscription.paid_until, period_end)

    def test_a_collection_is_reported_while_subscriptions_is_off_or_the_cheques_section_is_closed(self):
        for closed in ('subscriptions', 'cheques'):
            with self.subTest(closed=closed):
                self.today = self.START
                subscription, invoice = self.billed()
                cheque = self.record_cheque(invoice)
                if closed == 'subscriptions':
                    set_probe_feature(self, key='subscriptions.enabled', enabled=False)
                else:
                    self.finance_settings.module_cheques = False
                self.collect(cheque)
                self.assertEqual((subscription.status, subscription.charge_ids.settlement), ('active', 'paid'))
                set_probe_feature(self, key='subscriptions.enabled', enabled=True)
                self.finance_settings.module_cheques = True


@tagged('post_install', '-at_install', 'liwan')
class TestWhoCollectsACheque(ChequeCase):

    def branch_user(self, branch, login, role):
        """A user who works in ``branch`` only."""
        user = new_test_user(
            self.env, login=login, password=f'{login}_pass_123', name=login, groups='liwan_core.group_employee',
            company_id=branch.id, company_ids=[Command.set(branch.ids)],
        )
        self.env['liwan.access.service']._liwan_replace_assignments(user, [{
            'role_id': self.env.ref(role).id, 'company_id': branch.id,
        }])
        return user

    def branch_billed(self):
        """A branch on the accounts of its parent, and a subscription of the branch invoiced by the run."""
        branch = self.env['res.company'].create({'name': 'Subscriptions Branch', 'parent_id': self.company.id})
        accounts = self.env['account.account'].search([('company_ids', 'in', self.company.ids)])
        sales, _bank = self.env['account.journal'].with_company(branch).create([
            {'name': 'Branch Sales', 'code': 'BRSAL', 'type': 'sale', 'company_id': branch.id,
             'default_account_id': accounts.filtered(lambda account: account.account_type == 'income')[:1].id},
            {'name': 'Branch Bank', 'code': 'BRBNK', 'type': 'bank', 'company_id': branch.id},
        ])
        sales.edi_format_ids = [Command.clear()]
        party = self.new_party()
        party.with_company(branch).property_account_receivable_id = party.with_company(self.company).property_account_receivable_id
        seller = self.branch_user(branch, 'subs_branch_seller', MANAGER_ROLE)
        subscription = self.env['liwan.subscription'].with_user(seller).with_company(branch)._liwan_create_subscription({
            'customer_id': party.id, 'lines': self.default_lines(), 'admin_name': 'Sara', 'admin_login': 'sara@rowad.example.sa',
            'cycle': 'monthly', 'founding_ends_on': self.today,
        }).with_env(self.env)
        self.run_billing()
        invoice = self.invoices_of(subscription)
        self.assertEqual((subscription.company_id, invoice.company_id, invoice.state), (branch, branch, 'posted'))
        return branch, subscription, invoice

    def test_a_user_who_only_matches_the_bank_collects_the_cheque_or_its_deposit(self):
        clerk = self.custom_user('subs_cheque_clerk', ['finance.bank.read', 'finance.bank.manage'])
        subscription, invoice = self.billed()
        self.match_as(clerk, self.transit(self.record_cheque(invoice)))
        self.assert_paid_once(subscription, invoice)
        self.today = self.START
        subscription, invoice = self.billed()
        self.match_as(clerk, self.deposit_cheques(self.record_cheque(invoice))._liwan_deposit_counterpart())
        self.assert_paid_once(subscription, invoice)

    def test_a_user_of_the_parent_collects_the_cheque_of_a_branch_invoice(self):
        """The clerk holds nothing in the branch: neither its invoice nor its subscription may refuse the bank match."""
        branch, subscription, invoice = self.branch_billed()
        cheque = self.record_cheque(invoice)
        self.assert_waiting(subscription, invoice)
        clerk = self.custom_user('subs_parent_clerk', ['finance.bank.read', 'finance.bank.manage'])
        self.assertNotIn(branch, clerk.company_ids)
        self.match_as(clerk, self.transit(cheque))
        self.assert_paid_once(subscription, invoice)

    def pay_in_branch(self, payer, branch, invoice):
        """``payer``, working in ``branch``, pays the open amount of ``invoice`` at the bank of the branch, nothing cached."""
        bank = self.env['account.journal'].search([('company_id', '=', branch.id), ('type', '=', 'bank')], limit=1)
        self.env.flush_all()
        self.env.invalidate_all()
        self.env['account.payment.register'].with_user(payer).with_context(
            active_model='account.move', active_ids=invoice.ids, allowed_company_ids=branch.ids,
        ).create({'journal_id': bank.id, 'payment_date': PAY_DAY}).action_create_payments()
        self.env.invalidate_all()

    def test_a_branch_user_pays_the_rest_beside_a_cheque_of_the_parent_and_the_collection_pays_the_period(self):
        """The payer may not read the entry of the cheque: neither Odoo nor the bridge refuses the payment for it, and the
        subscription waits for the bank like any other."""
        branch, subscription, invoice = self.branch_billed()
        cheque = self.record_cheque(invoice, amount=300.0)
        payer = self.branch_user(branch, 'subs_branch_payer', FINANCE_ACCOUNTANT)
        self.pay_in_branch(payer, branch, invoice)
        self.assertEqual(len(invoice._get_reconciled_payments()), 2)
        self.assert_waiting(subscription, invoice)
        # The same question from the payer with nothing cached: no refusal and no report.
        self.env.invalidate_all()
        invoice.with_user(payer).with_context(allowed_company_ids=branch.ids)._liwan_report_paid()
        self.assertEqual(self.paid_reports(subscription), 0)
        self.collect(cheque)
        self.assert_paid_once(subscription, invoice)

    def test_a_branch_user_is_not_refused_for_a_refund_the_parent_paid_and_the_run_reports_it(self):
        """A bounced cheque was refunded by the parent, then the branch user takes the money: only the run can read it all."""
        branch, subscription, invoice = self.branch_billed()
        cheque = self.record_cheque(invoice)
        note = self.credit_note(invoice)
        method = self.bank.outbound_payment_method_line_ids.filtered(lambda line: line.code == 'manual')[:1]
        method.payment_account_id = self.env.ref(f'account.{self.company.id}_account_journal_payment_credit_account_id')
        refund = self.env['account.payment'].create({
            'payment_type': 'outbound', 'partner_type': 'customer', 'partner_id': invoice.partner_id.id, 'date': PAY_DAY,
            'amount': note.amount_total, 'journal_id': self.bank.id, 'payment_method_line_id': method.id,
        })
        refund.action_post()
        (self.receivable(note) | self.receivable(refund.move_id)).reconcile()
        self.bounce(cheque)
        self.assertEqual((note.payment_state, invoice.payment_state), ('paid', 'not_paid'))
        payer = self.branch_user(branch, 'subs_branch_payer', FINANCE_ACCOUNTANT)
        self.pay_in_branch(payer, branch, invoice)
        self.assertTrue(invoice._get_reconciled_payments())
        self.assertEqual((invoice.payment_state, subscription.status, self.paid_reports(subscription)), ('paid', 'founding', 0))
        self.run_billing()
        charge = subscription.charge_ids
        self.assertEqual((subscription.status, charge.settlement, charge.refunded_on), ('ended', 'paid', self.today))
