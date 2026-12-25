# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Cheque collection probed independently: shared cheques and deposits, moved money, voided invoices and late collections."""
from datetime import date

from odoo import Command
from odoo.tests import tagged

from . import test_cheques
from .cheque_common import ChequeCase
from .test_adversarial import PAY_DAY
from odoo.addons.liwan_finance.models.account_payment_cheque import cheque_method
from odoo.addons.liwan_subscriptions.models.periods import period_end
from odoo.addons.liwan_subscriptions.tests.common import billing_period


class ProbeCase(ChequeCase):

    def two_of_one_customer(self):
        """Two subscriptions of one customer, each with its own invoice."""
        self.settings.one_live_per_customer = False
        party = self.new_party()
        first = self.billed(party=party)
        self.today = self.START
        second = self.billed(party=party)
        return first, second

    def settle_rest(self, lines):
        """The bank brings what is still open on the transit ``lines`` of one account."""
        lines = lines.filtered(lambda line: not line.reconciled)
        account = lines.account_id
        amount = sum(lines.mapped('amount_residual'))
        entry = self.env['account.move'].create({'journal_id': self.bank.id, 'date': PAY_DAY, 'line_ids': [
            Command.create({'account_id': account.id, 'credit': amount, 'name': 'bank match'}),
            Command.create({'account_id': self.bank.default_account_id.id, 'debit': amount, 'name': 'bank match'}),
        ]})
        entry.action_post()
        (lines | entry.line_ids.filtered(lambda line: line.account_id == account)).reconcile()
        self.env.invalidate_all()

    def assert_unpaid(self, subscription):
        self.assertEqual((subscription.status, subscription.charge_ids.settlement), ('founding', False))
        self.assertEqual(self.paid_reports(subscription), 0)


@tagged('post_install', '-at_install', 'liwan')
class TestSharedCheques(ProbeCase):

    def test_one_cheque_split_over_two_invoices_and_a_card_for_the_rest_pay_both_on_collection(self):
        (first, one), (second, two) = self.two_of_one_customer()
        cheque = self.env['account.payment'].create({
            'payment_type': 'inbound', 'partner_type': 'customer', 'partner_id': one.partner_id.id, 'date': PAY_DAY,
            'amount': 1000.0, 'journal_id': self.receiving.id,
            'payment_method_line_id': cheque_method(self.receiving, 'inbound').id,
            'liwan_is_cheque': True, 'liwan_cheque_number': 'CH-SPLIT', 'liwan_cheque_bank_name': 'Drawer Bank',
        })
        cheque.action_post()
        for invoice in (one, two):
            (self.receivable(invoice) | self.receivable(cheque.move_id)).reconcile()
        self.env.invalidate_all()
        self.assertEqual((two.payment_state, two.amount_residual), ('partial', 400.0))
        self.register_payment(two)
        self.assert_waiting(first, one)
        self.assert_waiting(second, two)
        self.collect(cheque)
        self.assert_paid_once(first, one)
        self.assert_paid_once(second, two)

    def test_a_bounce_inside_a_deposit_leaves_only_the_other_subscription_paid(self):
        (good, one), (bad, two) = self.two_of_one_customer()
        cheque, returned = self.record_cheque(one), self.record_cheque(two)
        deposit = self.deposit_cheques(cheque, returned)
        counterpart = deposit._liwan_deposit_counterpart()
        self.bounce(returned)
        self.assert_waiting(good, one)
        self.settle_rest(counterpart | returned.liwan_cheque_bounced_move_id.line_ids.filtered(
            lambda line: line.account_id == counterpart.account_id,
        ))
        self.assertEqual((cheque._liwan_cheque_status(), returned._liwan_cheque_status()), ('cleared', 'bounced'))
        self.assert_paid_once(good, one)
        self.assertEqual(two.payment_state, 'not_paid')
        self.assert_unpaid(bad)


@tagged('post_install', '-at_install', 'liwan')
class TestMovedMoney(ProbeCase):

    def test_a_second_cheque_after_a_bounce_pays_only_when_it_is_collected(self):
        subscription, invoice = self.billed()
        self.bounce(self.record_cheque(invoice))
        second = self.record_cheque(invoice, amount=700.0)
        self.assert_waiting(subscription, invoice)
        self.collect(second)
        self.assert_paid_once(subscription, invoice)

    def test_a_cheque_moved_to_another_invoice_before_collection_pays_only_that_one(self):
        (left, one), (taken, two) = self.two_of_one_customer()
        cheque = self.record_cheque(one)
        self.receivable(one).remove_move_reconcile()
        (self.receivable(two) | self.receivable(cheque.move_id)).reconcile()
        self.env.invalidate_all()
        self.collect(cheque)
        self.assert_paid_once(taken, two)
        self.assertEqual(one.payment_state, 'not_paid')
        self.assert_unpaid(left)

    def test_a_bank_match_undone_and_matched_again_reports_one_payment(self):
        subscription, invoice = self.billed()
        cheque = self.record_cheque(invoice)
        self.collect(cheque)
        paid_until = subscription.paid_until
        line = self.transit(cheque)
        matched = line.matched_debit_ids.debit_move_id | line.matched_credit_ids.credit_move_id
        line.remove_move_reconcile()
        self.env.invalidate_all()
        self.assertEqual(cheque._liwan_cheque_status(), 'in_hand')
        self.run_billing()
        (line | matched).reconcile()
        self.env.invalidate_all()
        self.assertEqual((subscription.paid_until, self.paid_reports(subscription)), (paid_until, 1))
        self.assert_paid_once(subscription, invoice)

    def test_a_cheque_matched_by_the_bank_in_part_pays_only_when_the_rest_arrives(self):
        subscription, invoice = self.billed()
        cheque = self.record_cheque(invoice)
        line = self.transit(cheque)
        entry = self.env['account.move'].create({'journal_id': self.bank.id, 'date': PAY_DAY, 'line_ids': [
            Command.create({'account_id': line.account_id.id, 'credit': 300.0, 'name': 'bank match'}),
            Command.create({'account_id': self.bank.default_account_id.id, 'debit': 300.0, 'name': 'bank match'}),
        ]})
        entry.action_post()
        (line | entry.line_ids.filtered(lambda item: item.account_id == line.account_id)).reconcile()
        self.env.invalidate_all()
        self.assert_waiting(subscription, invoice)
        self.settle_rest(line)
        self.assert_paid_once(subscription, invoice)

    def test_an_accountant_pays_the_rest_beside_a_deposited_cheque_without_a_refusal(self):
        subscription, invoice = self.billed()
        cheque = self.record_cheque(invoice, amount=300.0)
        deposit = self.deposit_cheques(cheque)
        self.register_payment(invoice, user=self.accountant)
        self.assert_waiting(subscription, invoice)
        self.bank_match(deposit._liwan_deposit_counterpart())
        self.assert_paid_once(subscription, invoice)

    def test_a_credit_note_posted_after_a_short_cheque_was_collected_pays_what_is_left(self):
        subscription, invoice = self.billed()
        self.collect(self.record_cheque(invoice, amount=500.0))
        self.assert_unpaid(subscription)
        # Stock reconciles a credit note with the invoice it reverses as it posts it.
        self.partial_note(invoice, 200.0)
        self.env.invalidate_all()
        self.assert_paid_once(subscription, invoice)


@tagged('post_install', '-at_install', 'liwan')
class TestAroundTheCollection(ProbeCase):

    def test_an_invoice_reset_and_posted_again_before_the_collection_still_waits(self):
        subscription, invoice = self.billed()
        cheque = self.record_cheque(invoice)
        invoice.button_draft()
        invoice.action_post()
        self.env.invalidate_all()
        self.assertEqual(subscription.charge_ids.invoice_id, invoice.id)
        self.assert_waiting(subscription, invoice)
        self.collect(cheque)
        self.assert_paid_once(subscription, invoice)

    def test_an_invoice_reset_and_posted_again_after_the_collection_is_not_paid_twice(self):
        subscription, invoice = self.billed()
        self.collect(self.record_cheque(invoice))
        paid_until = subscription.paid_until
        invoice.button_draft()
        invoice.action_post()
        self.env.invalidate_all()
        self.assertEqual((subscription.paid_until, self.paid_reports(subscription)), (paid_until, 1))
        self.assert_paid_once(subscription, invoice)

    def test_the_cheque_of_a_cancelled_invoice_pays_only_once_allocated_to_its_replacement(self):
        subscription, invoice = self.billed()
        cheque = self.record_cheque(invoice)
        invoice.button_cancel()
        self.env.invalidate_all()
        self.run_billing()
        replacement = self.invoices_of(subscription)
        self.assertEqual((len(replacement), replacement != invoice), (1, True))
        self.collect(cheque)
        self.run_billing()
        self.assert_unpaid(subscription)
        (self.receivable(replacement) | self.receivable(cheque.move_id)).reconcile()
        self.env.invalidate_all()
        self.assert_paid_once(subscription, replacement)

    def test_a_manual_cover_while_the_cheque_waits_is_not_extended_by_the_collection(self):
        subscription, invoice = self.billed()
        cheque = self.record_cheque(invoice)
        subscription.with_user(self.manager)._liwan_manual_settle('cheque received', 'activate', *billing_period(subscription.founding_ends_on))
        self.env.invalidate_all()
        paid_until = subscription.paid_until
        self.assertEqual((subscription.charge_ids.settlement, self.paid_reports(subscription)), ('manual', 0))
        self.collect(cheque)
        self.assertEqual((subscription.charge_ids.settlement, subscription.paid_until), ('paid', paid_until))
        self.assert_paid_once(subscription, invoice)

    def test_a_collection_inside_the_period_covers_the_invoiced_period(self):
        subscription, invoice = self.billed()
        cheque = self.record_cheque(invoice)
        self.today = self.day(10)
        self.collect(cheque)
        charge = subscription.charge_ids
        end = period_end(self.START, 1, 0)
        self.assertEqual(
            (charge.period_start, charge.period_end, subscription.paid_until, subscription.anchor_date),
            (self.START, end, end, False),
        )
        self.assert_paid_once(subscription, invoice)

    def test_a_collection_after_the_period_is_over_pays_the_period_whose_grace_the_cheque_paused(self):
        subscription, invoice = self.billed()
        cheque = self.record_cheque(invoice)
        self.today = date(2025, 4, 25)
        self.collect(cheque)
        charge = subscription.charge_ids
        end = period_end(self.START, 1, 0)
        self.assertEqual(
            (charge.period_start, charge.period_end, subscription.paid_until, subscription.anchor_date),
            (self.START, end, end, False),
        )
        self.assertEqual(self.paid_reports(subscription), 1)


@tagged('post_install', '-at_install', 'liwan')
class TestOneDepositTwoCompanies(ProbeCase):

    branch_user = test_cheques.TestWhoCollectsACheque.branch_user
    branch_billed = test_cheques.TestWhoCollectsACheque.branch_billed

    def test_a_deposit_of_a_root_and_a_branch_cheque_pays_each_subscription_its_own_invoice(self):
        subscription, invoice = self.billed()
        _branch, branched, branch_invoice = self.branch_billed()
        self.assertNotEqual(subscription.company_id, branched.company_id)
        deposit = self.deposit_cheques(self.record_cheque(invoice), self.record_cheque(branch_invoice))
        self.assert_waiting(subscription, invoice)
        self.assert_waiting(branched, branch_invoice)
        clerk = self.custom_user('subs_two_company_clerk', ['finance.bank.read', 'finance.bank.manage'])
        self.match_as(clerk, deposit._liwan_deposit_counterpart())
        self.assert_paid_once(subscription, invoice)
        self.assert_paid_once(branched, branch_invoice)
        self.assertEqual(
            (subscription.charge_ids.invoice_id, branched.charge_ids.invoice_id), (invoice.id, branch_invoice.id),
        )
