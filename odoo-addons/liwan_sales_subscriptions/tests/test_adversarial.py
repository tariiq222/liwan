# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Hostile sequences around one quotation with subscription terms: repeated and reordered answers and notifications,
terms changed under money already received, a salesperson who is gone, strangers on the routes, a year of billing, an
accountant who takes the prepayment off its invoice, and the refund clock of a failed delivery over that prepayment."""
from datetime import timedelta, timezone

from dateutil.relativedelta import relativedelta

from odoo import Command, fields
from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import SALES_AGENT, SALES_MANAGER, DealCase
from .finance_common import FinanceDealCase
from .test_refund_clock import ALLOWED, HOURS, REFUSED, FailedDeliveryMoves
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_integrations_sa.models.constants import INTEGRATION_USER
from odoo.addons.liwan_sales.tests.common import FAKE_PDF, Scope
from odoo.addons.liwan_sales.tests.payment_common import ORDERS, PUBLIC
from odoo.addons.liwan_subscriptions.tests.common import (
    MANAGER_ROLE,
    SUBSCRIPTIONS,
    billing_period,
    period_json,
)

REFUNDER_KEYS = [
    'sales.read', 'sales.quotations.manage', 'sales.orders.confirm', 'sales.documents.assign', 'payments.orders.read',
    'payments.refund',
]
NO_TERMS = {'terms': None, 'problem': None, 'subscription': None}
INVOICES = '/api/v1/finance/invoices'
PAYMENTS = '/api/v1/finance/payments'


class DealMoves:
    """Steps shared by the classes below."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.refunder = cls.custom_user('deal_refunder', REFUNDER_KEYS)

    def checkout(self, order, amount):
        """A gateway checkout of ``amount`` that the customer of ``order`` started and that was not notified yet."""
        return self.paymob_transaction(amount, sale_order_ids=[Command.set(order.ids)], partner_id=order.partner_id.id)

    def notify(self, tx):
        """One delivery of the gateway's successful notification of ``tx``, processed as the relay does."""
        tx._process('paymob', self.paymob_notification(tx, round(tx.amount * 100)))
        tx._post_process()
        self.env.invalidate_all()

    def end_by_route(self, subscription):
        self.ask(self.boss, 'POST', f'{SUBSCRIPTIONS}/{subscription.id}/end', {'reason': 'the customer left'})
        self.env.invalidate_all()

    def refund_by_route(self, order, amount, expect=200):
        response = self.api_as(self.refunder, 'POST', f'{ORDERS}/{order.id}/refunds', {'amount': amount, 'reference': 'GW-1'})
        self.assertEqual(response.status_code, expect, response.text)
        self.env.invalidate_all()
        return response.json()

    def every_route(self, draft, subscription):
        return (
            ('GET', self.terms_url(draft), None), ('PUT', self.terms_url(draft), self.terms_body(admin_name='Intruder')),
            ('DELETE', self.terms_url(draft), None), ('GET', self.contract_url(subscription), None),
            ('GET', self.contract_url(subscription, '/pdf'), None),
        )


@tagged('post_install', '-at_install', 'liwan')
class TestAdversarialAnswers(DealMoves, DealCase):

    def count(self, order):
        self.env.invalidate_all()
        return len(self.subscriptions_of(order))

    def test_answers_and_payments_in_every_order_open_at_most_one(self):
        for confirms in (True, False):
            with self.subTest(confirms=confirms):
                twice = self.deal(confirms=confirms)
                self.accepted(twice)
                self.assertEqual((self.accept(twice).status_code, self.count(twice)), (422, int(confirms)))
                declined = self.anon('POST', f'{PUBLIC}/{twice.id}/decline', {'access_token': twice.access_token})
                self.assertEqual((declined.status_code, self.count(twice)), (422, int(confirms)))
                if not confirms:
                    self.act(self.boss, twice.id, 'confirm')
                self.act(self.boss, twice.id, 'confirm', expect=403)
                self.assertEqual((self.opened(twice).status, self.count(twice)), ('founding', 1))

        refused = self.deal()
        self.anon('POST', f'{PUBLIC}/{refused.id}/decline', {'access_token': refused.access_token})
        self.assertEqual((self.accept(refused).status_code, self.count(refused)), (422, 0))

        signed_first = self.deal('full', answer='accept_and_sign')
        self.accepted(signed_first, self.sign_body())
        self.assertEqual(self.count(signed_first), 0)
        self.assertEqual((self.accept(signed_first, self.sign_body()).status_code, self.count(signed_first)), (422, 0))
        self.pay(signed_first, 300.0)
        self.assertEqual(self.count(signed_first), 1)
        self.assertEqual((self.accept(signed_first, self.sign_body()).status_code, self.count(signed_first)), (422, 1))

        paid_first = self.deal('full', answer='accept_and_sign')
        self.pay(paid_first, 300.0)
        self.assertEqual((paid_first.state, self.count(paid_first)), ('sent', 0))
        self.accepted(paid_first, self.sign_body())
        self.assertEqual(self.count(paid_first), 1)
        self.assertEqual((self.accept(paid_first, self.sign_body()).status_code, self.count(paid_first)), (422, 1))

    def test_two_full_payments_each_notified_twice_are_both_kept_for_the_cycles(self):
        order = self.deal('full')
        transactions = self.checkout(order, 300.0) | self.checkout(order, 300.0)
        for tx in transactions:
            self.notify(tx)
            self.notify(tx)
        subscription = self.opened(order)
        payments = transactions.payment_id
        self.assertEqual((self.count(order), len(payments), sum(payments.mapped('amount'))), (1, 2, 600.0))
        self.assertEqual([payment.liwan_subscription_id for payment in payments], [subscription] * 2)
        self.assertEqual(order.liwan_refund_due_amount, 0.0)
        self.assertEqual(self.refund_by_route(order, 300.0, expect=422)['field'], 'amount')
        first = self.report_created(subscription, self.subscription_invoice(order))
        subscription._liwan_report_invoice_paid(first.id)
        self.today = subscription.renewal_date
        second = self.report_created(subscription, self.subscription_invoice(order))
        self.assertEqual((first.amount_residual, second.amount_residual), (0.0, 0.0))
        subscription.invalidate_recordset()
        self.assertFalse(subscription.liwan_prepayment_line_ids)

    def test_an_archived_salesperson_holds_the_deal_until_it_is_given_to_another(self):
        for mode, confirms in (('off', True), ('off', False), ('full', True)):
            with self.subTest(mode=mode, confirms=confirms):
                order = self.deal(mode, confirms=confirms)
                self.seller.active = False
                if mode == 'off':
                    self.accepted(order)
                    self.assertEqual(order.liwan_answer, 'accepted')
                else:
                    tx = self.pay(order, 300.0)
                    order.invalidate_recordset()
                    self.assertEqual((tx.state, order._liwan_received()), ('done', 300.0))
                self.assertEqual((order.state, self.count(order)), ('sent', 0))
                problem = self.ask(self.boss, 'GET', self.terms_url(order))['problem']
                self.assertEqual(problem['reason'], 'seller_not_allowed')
                body = self.ask(self.boss, 'POST', f'{ORDERS}/{order.id}/confirm', expect=422)
                self.assertEqual((body['code'], body['details']), ('subscription_not_opened', {'reason': 'seller_not_allowed'}))
                self.act(self.boss, order.id, 'assign', {'salesperson_id': self.seller2.id})
                self.act(self.sales_boss, order.id, 'confirm')
                subscription = self.opened(order)
                self.assertEqual((subscription.user_id, subscription.create_uid, self.count(order)), (self.seller2, self.seller2, 1))
                if mode == 'full':
                    self.assertEqual(tx.payment_id.liwan_subscription_id, subscription)
                self.seller.active = True

    def test_terms_changed_after_reopening_a_paid_held_quotation_open_the_new_ones(self):
        for seats, cycle, more in ((2, 'yearly', 0.0), (4, 'quarterly', 100.0)):
            with self.subTest(seats=seats):
                order = self.deal('full')
                live = self.live_subscription(order)
                first = self.pay(order, 300.0)
                self.assertFalse(first.payment_id.liwan_subscription_id)
                self.act(self.boss, order.id, 'reopen')
                live.with_user(self.seller)._liwan_end('moved to the new terms')
                order.order_line.product_uom_qty = seats
                self.ask(self.seller, 'PUT', self.terms_url(order), self.terms_body(cycle=cycle, admin_name='Huda'))
                self.send_via_api(self.seller, order.id)
                self.accepted(order)
                payments = first.payment_id
                if more:
                    # The old payment no longer covers what is asked: nothing opens before the difference arrives.
                    self.assertEqual((order.state, order.liwan_subscription_id.id), ('sent', False))
                    payments |= self.pay(order, more).payment_id
                subscription = self.opened(order)
                self.assertEqual(
                    (subscription.cycle, subscription.admin_name, subscription.line_ids.quantity, subscription.line_ids.unit_price),
                    (cycle, 'Huda', seats, 100.0),
                )
                self.assertEqual([payment.liwan_subscription_id for payment in payments], [subscription] * len(payments))
                self.assertEqual(order.liwan_refund_due_amount, 0.0)
                move = self.report_created(subscription, self.subscription_invoice(order, seats * 100.0))
                subscription.invalidate_recordset()
                left = -sum(subscription.liwan_prepayment_line_ids.mapped('amount_residual'))
                self.assertEqual((move.amount_residual, left), (0.0, 300.0 + more - seats * 100.0))

    def test_duplicates_carry_nothing_over(self):
        draft = self.draft_deal()
        names = (
            'liwan_subscription_cycle', 'liwan_founding_ends_on', 'liwan_subscription_admin_name',
            'liwan_subscription_admin_login', 'liwan_subscription_id',
        )
        duplicate = draft.copy()
        self.assertEqual([bool(duplicate[name]) for name in names], [False] * len(names))
        opened = self.accepted(self.deal('full', answer='accept_and_sign'), self.sign_body())
        self.pay(opened, 300.0)
        subscription = self.opened(opened)
        again = self.env['sale.order'].browse(self.act(self.seller, opened.id, 'duplicate')['id'])
        self.assertEqual(self.ask(self.seller, 'GET', self.terms_url(again)), NO_TERMS)
        self.act(self.seller, again.id, 'confirm')
        again.invalidate_recordset()
        self.assertEqual((again.state, again.liwan_subscription_id.id, self.count(opened)), ('sale', False, 1))
        self.assertEqual(subscription, opened.liwan_subscription_id)

    def test_cancel_and_refund_after_an_early_end_but_not_once_invoiced(self):
        order = self.deal('percent', 50)
        self.notify(self.checkout(order, 150.0))
        self.end_by_route(self.opened(order))
        self.act(self.boss, order.id, 'cancel')
        self.refund_by_route(order, 150.0)
        order.invalidate_recordset()
        self.assertEqual((order.state, order._liwan_received(), order.liwan_refund_due_amount), ('cancel', 0.0, 0.0))
        lines = self.env['account.move.line'].search([
            ('partner_id', '=', order.partner_id.id), ('parent_state', '=', 'posted'),
            ('account_id.account_type', '=', 'asset_receivable'),
        ])
        self.assertEqual(sorted(lines.mapped('balance')), [-150.0, 150.0])

        for mode, percent, amount in (('full', None, 300.0), ('percent', 50, 150.0)):
            with self.subTest(invoiced=mode):
                kept = self.deal(mode, percent)
                self.pay(kept, amount)
                subscription = self.opened(kept)
                self.report_created(subscription, self.subscription_invoice(kept))
                self.assertLess(self.today, subscription.founding_ends_on)
                self.end_by_route(subscription)
                self.act(self.boss, kept.id, 'cancel', expect=403)
                self.refund_by_route(kept, amount, expect=422)
                kept.invalidate_recordset()
                self.assertEqual((kept.state, kept._liwan_received()), ('sale', amount))

    def test_another_company_and_a_user_of_one_side_reach_no_route(self):
        draft = self.draft_deal()
        subscription = self.opened(self.accepted(self.deal()))
        stranger = self.dealer('deal_other_company', SALES_MANAGER, MANAGER_ROLE, company=self.other_company)
        subscriptions_only = self.dealer('deal_subscriptions_only', MANAGER_ROLE)
        for user, status in ((stranger, 404), (self.sales_boss, 403), (subscriptions_only, 403)):
            for method, url, body in self.every_route(draft, subscription):
                with self.subTest(user=user.login, method=method, url=url):
                    self.assertEqual(self.api_as(user, method, url, body).status_code, status)
        draft.invalidate_recordset()
        self.assertEqual((draft.liwan_subscription_cycle, draft.liwan_subscription_admin_name), ('monthly', 'Sara'))

    def test_a_branch_deal_uses_the_routes_and_the_root_cannot(self):
        seller = self.dealer('deal_branch_routes', SALES_AGENT, MANAGER_ROLE, company=self.branch)
        scope = Scope(self.branch, seller, seller, seller)
        draft = self.make_order(seller, self.branch, lines=[self.deal_line(self.seats)], **self.terms())
        draft.partner_id.liwan_party = True
        sent = self.sent('accept', confirms=True, scope=scope, lines=[self.deal_line(self.seats)], **self.terms())
        subscription = self.opened(self.accepted(sent))
        self.set_visibility('all')
        for method, url, body in self.every_route(draft, subscription):
            with self.subTest(root=method, url=url):
                self.assertEqual(self.api_as(self.boss, method, url, body).status_code, 404)
        self.assertEqual(self.ask(seller, 'GET', self.contract_url(subscription))['order']['id'], sent.id)
        with self.pdf_engine():
            response = self.api_as(seller, 'GET', self.contract_url(subscription, '/pdf'))
        self.assertEqual((response.status_code, response.content), (200, FAKE_PDF))
        self.assertEqual(self.ask(seller, 'PUT', self.terms_url(draft), self.terms_body())['terms']['cycle'], 'monthly')
        self.assertEqual(self.ask(seller, 'DELETE', self.terms_url(draft)), NO_TERMS)

    def test_a_crm_opportunity_is_won_only_once_the_subscription_opens(self):
        if 'liwan_lead_id' not in self.env['sale.order']._fields:
            self.skipTest('liwan_sales_crm is not installed')
        set_probe_feature(self, key='crm.enabled', enabled=True)
        self.env['liwan.sales.settings']._liwan_current().opportunity_win = 'order_confirmed'
        for confirms in (True, False):
            with self.subTest(confirms=confirms):
                order = self.deal(confirms=confirms)
                lead = self.env['crm.lead'].with_context(mail_auto_subscribe_no_notify=True).create({
                    'name': 'Rowad', 'contact_name': 'Rowad', 'type': 'opportunity', 'company_id': self.company.id,
                    'user_id': self.seller.id, 'partner_id': order.partner_id.id,
                })
                order.liwan_lead_id = lead
                # With the setting on, a live subscription holds the confirmation; off, the acceptance never confirms.
                live = self.live_subscription(order) if confirms else None
                self.accepted(order)
                lead.invalidate_recordset()
                self.assertEqual((order.state, lead.won_status), ('sent', 'pending'))
                if live:
                    live.with_user(self.seller)._liwan_end('moved')
                self.act(self.sales_boss, order.id, 'confirm')
                self.opened(order)
                lead.invalidate_recordset()
                self.assertEqual((lead.won_status, lead.liwan_final_price), ('won', 300.0))

    def test_with_the_setting_off_a_salesperson_who_lost_the_right_is_judged_at_the_staff_confirm(self):
        # One who still reads subscriptions can own one: only a colleague who manages them can then create it.
        order = self.accepted(self.deal(confirms=False))
        self.give_custom_role(self.seller, ['subscriptions.read'])
        body = self.ask(self.sales_boss, 'POST', f'{ORDERS}/{order.id}/confirm', expect=422)
        self.assertEqual((body['code'], body['details']), ('subscription_not_opened', {'reason': 'seller_not_allowed'}))
        order.invalidate_recordset()
        self.assertEqual(
            (order.state, order.liwan_answer, order.liwan_subscription_admin_name, self.count(order)),
            ('sent', 'accepted', 'Sara', 0),
        )
        self.act(self.boss, order.id, 'confirm')
        subscription = self.opened(order)
        self.assertEqual((subscription.create_uid, subscription.user_id, self.count(order)), (self.boss, self.seller, 1))

        # One who reads them no more cannot own one, so no colleague opens it.
        self.take_roles(self.seller, SALES_AGENT, MANAGER_ROLE)
        other = self.accepted(self.deal(confirms=False))
        self.take_roles(self.seller, SALES_AGENT)
        for colleague in (self.sales_boss, self.boss):
            body = self.ask(colleague, 'POST', f'{ORDERS}/{other.id}/confirm', expect=422)
            self.assertEqual(body['details'], {'reason': 'seller_not_allowed'})
        other.invalidate_recordset()
        self.assertEqual((other.state, other.liwan_answer, self.count(other)), ('sent', 'accepted', 0))
        self.take_roles(self.seller, SALES_AGENT, MANAGER_ROLE)
        self.act(self.sales_boss, other.id, 'confirm')
        subscription = self.opened(other)
        self.assertEqual((subscription.create_uid, subscription.user_id, self.count(other)), (self.seller, self.seller, 1))

    def test_with_the_setting_off_a_signed_quotation_reopened_and_signed_again_opens_the_last_terms_once(self):
        order = self.accepted(self.deal(answer='accept_and_sign', confirms=False), self.sign_body())
        self.act(self.boss, order.id, 'reopen')
        order.invalidate_recordset()
        self.assertEqual((order.state, order.liwan_answer, order.signed_by, self.count(order)), ('draft', False, False, 0))
        self.ask(self.seller, 'PUT', self.terms_url(order), self.terms_body(cycle='yearly', admin_name='Huda'))
        self.send_via_api(self.seller, order.id)
        order.invalidate_recordset()
        self.assertEqual((order.state, order.liwan_answer, self.count(order)), ('sent', False, 0))
        self.accepted(order, self.sign_body())
        self.assertEqual((order.state, order.liwan_answer, self.count(order)), ('sent', 'accepted', 0))
        self.act(self.boss, order.id, 'confirm')
        self.act(self.boss, order.id, 'confirm', expect=403)
        subscription = self.opened(order)
        self.assertEqual((subscription.cycle, subscription.admin_name, self.count(order)), ('yearly', 'Huda', 1))


@tagged('post_install', '-at_install', 'liwan')
class TestAdversarialBilling(DealMoves, FinanceDealCase):

    def customer_pays(self, bill):
        """The customer pays what ``bill`` still asks, through stock's wizard."""
        self.env['account.payment.register'].with_context(active_model='account.move', active_ids=bill.ids).create(
            {'amount': bill.amount_residual},
        ).action_create_payments()
        self.env.invalidate_all()

    def test_a_year_of_a_prepaid_deal_uses_each_riyal_once(self):
        # (quantity, price, payments, cycle total): 100.01 with its tax inside is billed 100.00, so one halala is left over.
        for quantity, price, count, total in ((3, 115.0, 1, 345.0), (3, 115.0, 2, 345.0), (1, 100.01, 1, 100.0)):
            with self.subTest(price=price, payments=count):
                self.today = self.START
                order = self.seats_deal(quantity=quantity, price=price)
                paid = order.amount_total
                transactions = self.env['payment.transaction']
                for _number in range(count):
                    transactions |= self.checkout(order, paid)
                for tx in transactions:
                    self.notify(tx)
                    self.notify(tx)
                subscription = self.opened(order)
                payments = transactions.payment_id
                self.assertEqual(payments.liwan_subscription_id, subscription)
                first_day = subscription.founding_ends_on
                invoiced, owed, settled_by_prepayment = [], [], 0.0
                for month in range(12):
                    self.today = first_day + relativedelta(months=month)
                    before = self.bills(subscription)
                    self.run_billing()
                    self.run_billing()
                    bill = self.bills(subscription) - before
                    self.assertEqual((len(bill), bill.state), (1, 'posted'), month)
                    invoiced.append(bill.amount_total)
                    owed.append(bill.amount_residual)
                    settled_by_prepayment += bill.amount_total - bill.amount_residual
                    if bill.amount_residual:
                        self.customer_pays(bill)
                    self.assertEqual((bill.amount_residual, subscription.status), (0.0, 'active'), month)
                prepaid = paid * count
                self.assertEqual(invoiced, [total] * 12)
                self.assertAlmostEqual(sum(owed), total * 12 - prepaid, 2)
                self.assertAlmostEqual(settled_by_prepayment, prepaid, 2)
                money = payments.move_id.line_ids.filtered(lambda line: line.account_id.account_type == 'asset_receivable')
                self.assertEqual(money.mapped('amount_residual'), [0.0] * count)
                self.assertAlmostEqual(sum(money.matched_debit_ids.mapped('amount')), prepaid, 2)
                self.assertEqual(len(self.bills(subscription)), 12)
                self.assertFalse(order.invoice_ids)

    def test_a_quarterly_and_a_yearly_cycle_bill_from_the_day_that_stands(self):
        for cycle, months, late in (('quarterly', 3, False), ('yearly', 12, False), ('quarterly', 3, True)):
            with self.subTest(cycle=cycle, late=late):
                self.today = self.START
                order = self.seats_deal(cycle=cycle, founding_in=2)
                if late:
                    self.today += relativedelta(days=5)
                self.pay(order, 345.0)
                subscription = self.opened(order)
                start = self.today if late else order.liwan_founding_ends_on
                self.assertEqual((subscription.cycle, subscription.founding_ends_on), (cycle, start))
                subscription, first = self.first_bill(order)
                charge = subscription.charge_ids
                self.assertEqual(
                    (charge.period_start, charge.period_end),
                    (start, start + relativedelta(months=months, days=-1)),
                )
                self.assertEqual((first.amount_total, first.amount_residual, subscription.status), (345.0, 0.0, 'active'))
                renewal = start + relativedelta(months=months)
                self.assertEqual(subscription.renewal_date, renewal)
                self.today = renewal + relativedelta(days=-1)
                self.run_billing()
                self.assertEqual(self.bills(subscription), first)
                self.today = renewal
                self.run_billing()
                second = self.bills(subscription) - first
                self.assertEqual((second.amount_total, second.amount_residual), (345.0, 345.0))

    def test_no_invoice_exists_in_the_founding_period_and_once_the_run_made_one_the_order_stays(self):
        for mode, percent, amount, residual in (('full', None, 345.0, 0.0), ('percent', 50, 172.5, 172.5)):
            with self.subTest(mode=mode):
                self.today = self.START
                order = self.seats_deal(mode, percent)
                self.pay(order, amount)
                subscription = self.opened(order)
                journal = self.env['account.journal'].search([('company_id', '=', self.company.id), ('type', '=', 'sale')], limit=1)
                early = subscription._liwan_make(subscription._liwan_due_charge(self.today, ahead=True), journal)
                with self.assertRaises(UserError), self.env.cr.savepoint():
                    early.action_post()
                self.env.invalidate_all()
                self.assertEqual((early.state, bool(subscription.charge_ids)), ('draft', False))
                early.unlink()
                subscription, bill = self.first_bill(order)
                self.assertEqual(bill.amount_residual, residual)
                self.end_by_route(subscription)
                self.run_billing()
                self.assertEqual((bill.state, bill.amount_residual), ('posted', residual))
                self.act(self.boss, order.id, 'cancel', expect=403)
                self.refund_by_route(order, amount, expect=422)
                order.invalidate_recordset()
                self.assertEqual((order.state, order._liwan_received()), ('sale', amount))

    def test_the_credit_limit_holds_the_confirmation_until_it_is_raised(self):
        self.company.account_use_credit_limit = True
        settings = self.env['liwan.finance.settings'].sudo()._liwan_ensure(self.company)
        settings.credit_limit_block = True
        for mode in ('off', 'full'):
            with self.subTest(mode=mode):
                self.today = self.START
                order = self.seats_deal(mode)
                customer = order.partner_id.with_company(self.company)
                customer.credit_limit = 100.0
                if mode == 'off':
                    self.accepted(order)
                    self.assertEqual(order.liwan_answer, 'accepted')
                    body = self.ask(self.sales_boss, 'POST', f'{ORDERS}/{order.id}/confirm', expect=422)
                    self.assertEqual(body['code'], 'credit_limit_exceeded')
                else:
                    tx = self.pay(order, 345.0)
                    payment = self.ask(self.boss, 'GET', f'{ORDERS}/{order.id}')['payment']
                    self.assertEqual(payment['attention'], 'payment_awaits_confirmation')
                order.invalidate_recordset()
                self.assertEqual((order.state, order.liwan_subscription_id.id), ('sent', False))
                self.assertFalse(self.subscriptions_of(order))
                customer.credit_limit = 10000.0
                self.act(self.sales_boss, order.id, 'confirm')
                subscription = self.opened(order)
                self.assertEqual(len(self.subscriptions_of(order)), 1)
                if mode == 'full':
                    self.assertEqual(tx.payment_id.liwan_subscription_id, subscription)
                subscription, bill = self.first_bill(order)
                self.assertEqual(bill.amount_residual, 345.0 if mode == 'off' else 0.0)

    # ---- the accountant and the prepayment ----

    def prepaid_bill(self):
        """A deal its customer paid in full, its first invoice made by the run and settled by that payment."""
        order = self.seats_deal()
        tx = self.checkout(order, 345.0)
        self.notify(tx)
        subscription, bill = self.first_bill(order)
        self.assertEqual((bill.amount_residual, subscription.status), (0.0, 'active'))
        return tx.payment_id, subscription, bill

    def by_accountant(self, url, body=None, expect=200, method='POST'):
        answer = self.ask(self.accountant, method, url, body or {}, expect=expect)
        self.env.invalidate_all()
        return answer

    def assert_money_kept(self, payment, subscription):
        """The 345 paid is what the posted invoices took plus what is left open, and the payment stays the subscription's."""
        self.env.invalidate_all()
        line = payment.move_id.line_ids.filtered(lambda item: item.account_id.account_type == 'asset_receivable')
        applied = sum(line.matched_debit_ids.mapped('amount'))
        on_invoices = sum(move.amount_total - move.amount_residual for move in self.bills(subscription, ('posted',)))
        self.assertAlmostEqual(applied, on_invoices, 2)
        self.assertAlmostEqual(applied - line.amount_residual, 345.0, 2)
        self.assertEqual(payment.liwan_subscription_id, subscription)
        self.assertEqual(subscription.liwan_prepayment_line_ids, line.filtered('amount_residual'))

    def test_a_prepaid_invoice_is_neither_reset_nor_cancelled_while_it_holds_the_payment(self):
        payment, subscription, bill = self.prepaid_bill()

        def picture():
            return (
                bill.state, bill.amount_total, bill.amount_residual, subscription.status, subscription.paid_until,
                len(self.bills(subscription, ('draft', 'posted', 'cancel'))),
            )

        before = picture()
        for action in ('reset-to-draft', 'cancel'):
            with self.subTest(action=action):
                body = self.by_accountant(f'{INVOICES}/{bill.id}/{action}', expect=422)
                self.assertEqual(body['code'], 'has_payments')
                self.assertEqual(picture(), before)
                self.assert_money_kept(payment, subscription)

    def test_an_unallocated_prepayment_is_taken_once_by_its_invoice_again_or_by_the_next_one(self):
        for seats, allocates in ((4, True), (2, True), (4, False), (2, False)):
            with self.subTest(seats=seats, allocates=allocates):
                self.today = self.START
                payment, subscription, bill = self.prepaid_bill()
                paid_until = subscription.paid_until
                total = seats * 115.0
                self.by_accountant(f'{PAYMENTS}/{payment.id}/unallocate')
                self.by_accountant(f'{INVOICES}/{bill.id}/reset-to-draft')
                self.by_accountant(f'{INVOICES}/{bill.id}', {
                    'lines': [{'name': 'Seats', 'quantity': seats, 'price_unit': 100.0, 'tax_ids': [self.vat.id]}],
                }, method='PATCH')
                self.by_accountant(f'{INVOICES}/{bill.id}/post')
                self.run_billing()
                self.assertEqual(self.bills(subscription, ('draft', 'posted', 'cancel')), bill)
                self.assertEqual((bill.state, bill.amount_total, bill.amount_residual), ('posted', total, total))
                self.assertEqual((subscription.status, subscription.paid_until), ('active', paid_until))
                self.assertEqual(subscription.charge_ids.invoice_id, bill.id)
                self.assert_money_kept(payment, subscription)

                left = 345.0
                if allocates:
                    self.by_accountant(f'{PAYMENTS}/{payment.id}/allocate', {'invoice_ids': bill.ids})
                    left = max(345.0 - total, 0.0)
                    self.assertEqual(bill.amount_residual, max(total - 345.0, 0.0))
                    self.assertEqual((subscription.status, subscription.paid_until), ('active', paid_until))
                    self.assert_money_kept(payment, subscription)
                still_owed = bill.amount_residual

                self.today = subscription.renewal_date
                self.run_billing()
                self.run_billing()
                second = self.bills(subscription, ('draft', 'posted', 'cancel')) - bill
                self.assertEqual((len(second), second.state, second.amount_total), (1, 'posted', 345.0))
                self.assertEqual((second.amount_residual, bill.amount_residual), (345.0 - left, still_owed))
                # The next period is paid only when its invoice took the whole prepayment.
                if allocates:
                    self.assertEqual(subscription.paid_until, paid_until)
                else:
                    self.assertGreater(subscription.paid_until, paid_until)
                self.assert_money_kept(payment, subscription)
                body = self.by_accountant(f'{PAYMENTS}/{payment.id}/allocate', {'invoice_ids': bill.ids}, expect=422)
                self.assertEqual(body['code'], 'nothing_to_allocate')
                self.assert_money_kept(payment, subscription)


@tagged('post_install', '-at_install', 'liwan')
class TestAdversarialRefundClock(FailedDeliveryMoves, DealMoves, DealCase):

    MARKED = FailedDeliveryMoves.MOMENT + timedelta(hours=HOURS)

    def hourly_run(self, hours):
        """The hourly timers ``hours`` after ``MOMENT``, as the user of their cron."""
        self.moment = self.MOMENT + timedelta(hours=hours)
        cron = self.env.ref('liwan_subscriptions.ir_cron_liwan_subscriptions_timers')
        self.env['liwan.subscription'].with_user(cron.user_id)._liwan_run_timers()
        self.env.invalidate_all()

    def report(self, subscription, state, after_hours, applied=True):
        """The delivery report of the machine identity, ``after_hours`` after ``MOMENT``."""
        self.moment = self.MOMENT + timedelta(hours=after_hours)
        context = {**self.env.context, 'allowed_company_ids': self.company.ids}
        machine = self.env(user=self.env.ref(INTEGRATION_USER), context=context)
        answer = subscription.with_env(machine)._liwan_apply_delivery(state, self.moment.replace(tzinfo=timezone.utc))
        self.assertEqual(answer['applied'], applied)
        self.env.invalidate_all()
        return answer

    def failures_told(self, subscription):
        return self.env['liwan.subscription.notice'].search_count([
            ('subscription_id', '=', subscription.id), ('kind', '=', 'delivery_failed'), ('audience', '=', 'team'),
        ])

    def paid_halves(self):
        """``(order, subscription)`` of a deal of 300 paid in two halves: the one that confirmed it, then the rest."""
        order = self.deal('percent', 50)
        self.notify(self.checkout(order, 150.0))
        subscription = self.opened(order)
        self.notify(self.checkout(order, 150.0))
        self.assertEqual(self.money_left(subscription), 300.0)
        return order, subscription

    def pay_out(self, payment, amount):
        outbound = self.env['account.payment'].create({
            'payment_type': 'outbound', 'partner_type': 'customer', 'partner_id': payment.partner_id.id,
            'journal_id': payment.journal_id.id, 'currency_id': payment.currency_id.id, 'amount': amount,
        })
        outbound.action_post()
        return outbound

    def give_back(self, payment, amount):
        (payment | self.pay_out(payment, amount))._liwan_open_receivables().reconcile()

    def test_two_payments_refunded_in_sales_after_the_mark_are_due_once_until_nothing_is_left(self):
        self.seats.liwan_refund_amounts = 'any'
        # One payment whole and then the other; one refund that takes a whole payment and part of the other; all at once.
        for refunds in ((150.0, 150.0), (200.0, 100.0), (300.0,)):
            with self.subTest(refunds=refunds):
                self.today, self.moment = self.START, self.MOMENT
                order, subscription = self.paid_halves()
                self.delivery_fails(subscription)
                self.end_by_route(subscription)
                self.act(self.boss, order.id, 'cancel')
                self.hourly_run(HOURS)
                self.assertEqual((self.clock_of(subscription), self.announced(subscription)), ((self.MARKED, self.MOMENT), (1, 0)))
                self.today = subscription.founding_ends_on + timedelta(days=1)
                left = 300.0
                for number, amount in enumerate(refunds):
                    self.ask(self.refunder, 'POST', f'{ORDERS}/{order.id}/refunds', {'amount': amount, 'reference': f'GW-{number}'})
                    left -= amount
                    self.env.invalidate_all()
                    self.hourly_run(HOURS + 1 + number)
                    order.invalidate_recordset()
                    self.assertEqual((self.money_left(subscription), order.liwan_refund_due_amount), (left, left))
                    self.assertEqual(self.clock_of(subscription), (self.MARKED, self.MOMENT) if left else (False, False))
                    self.assertEqual(subscription._liwan_refund_allowed(), ALLOWED if left else REFUSED)
                    self.assertEqual((subscription.refund_due, self.announced(subscription)), (bool(left), (1, 0)))

    def test_the_report_of_the_delivery_route_starts_the_clock_the_hourly_cron_user_marks(self):
        _order, subscription = self.paid_halves()
        Key = self.env['liwan.integration.key'].with_company(self.company)
        _key, value = Key._liwan_create_key({
            'name': 'Control plane', 'kind': 'secret', 'scopes': ['subscriptions.delivery.write'],
        })
        self.authenticate(None, None)
        self.env.flush_all()
        response = self.url_open(
            f'/api/v1/integration/subscriptions/{subscription.id}/delivery', method='PUT',
            headers={'Content-Type': 'application/json', 'Authorization': f'Bearer {value}'},
            json={'state': 'failed', 'reason': 'no capacity', 'reported_at': fields.Datetime.now().strftime('%Y-%m-%dT%H:%M:%SZ')},
        )
        self.assertEqual((response.status_code, response.json().get('applied')), (200, True), response.text)
        self.assertEqual(self.clock_of(subscription), (False, self.MOMENT))
        self.hourly_run(HOURS - 1)
        self.assertEqual((self.clock_of(subscription)[0], self.announced(subscription)), (False, (0, 0)))
        self.hourly_run(HOURS)
        self.hourly_run(HOURS + 1)
        self.assertEqual((self.clock_of(subscription), self.announced(subscription)), ((self.MARKED, self.MOMENT), (1, 0)))
        self.assertEqual(self.failures_told(subscription), 1)
        self.today = subscription.founding_ends_on + timedelta(days=1)
        self.assertEqual((subscription.refund_due, subscription._liwan_refund_allowed()), (True, ALLOWED))

    def test_delivery_after_the_mark_is_refused_and_keeps_the_original_refund_due(self):
        _order, subscription = self.paid_halves()
        self.report(subscription, 'failed', 0)
        self.hourly_run(HOURS)
        self.assertEqual((self.clock_of(subscription), self.announced(subscription)), ((self.MARKED, self.MOMENT), (1, 0)))
        before = subscription.delivery_reported_at, subscription.workspace_url, subscription.revision
        for hours in (HOURS + 2, HOURS + 3):
            self.assertEqual(self.report(subscription, 'delivered', hours, applied=False), {
                'applied': False, 'reason': 'delivery_deadline_reached',
            })
            self.assertEqual((subscription.delivery_reported_at, subscription.workspace_url, subscription.revision), before)
            self.assertEqual((subscription.delivery_state, self.money_left(subscription), subscription.refund_due), ('failed', 300.0, True))
            self.assertEqual(self.clock_of(subscription), (self.MARKED, self.MOMENT))
        self.hourly_run(HOURS + 28)
        self.hourly_run(HOURS + 29)
        self.assertEqual((self.clock_of(subscription), self.announced(subscription)), ((self.MARKED, self.MOMENT), (1, 0)))
        self.assertEqual((self.failures_told(subscription), subscription.log_ids.mapped('kind').count('refund_due')), (1, 1))
        self.today = subscription.founding_ends_on + timedelta(days=1)
        self.assertEqual((self.money_left(subscription), subscription._liwan_refund_allowed()), (300.0, ALLOWED))

    def test_delivery_before_the_cutoff_allows_a_later_failure_to_start_a_new_episode(self):
        order, subscription = self.paid_halves()
        self.report(subscription, 'failed', 0)
        self.hourly_run(HOURS - 1)
        self.assertEqual((self.clock_of(subscription), self.announced(subscription)), ((False, self.MOMENT), (0, 0)))
        self.assertEqual(self.failures_told(subscription), 1)
        self.report(subscription, 'delivered', HOURS - 1)
        self.report(subscription, 'delivered', HOURS + 2)
        self.hourly_run(HOURS + 28)
        self.assertEqual((self.clock_of(subscription), self.announced(subscription)), ((False, False), (0, 0)))
        self.assertEqual((subscription.delivery_state, self.money_left(subscription)), ('delivered', 300.0))
        self.assertFalse(subscription.refund_due)

        move = self.report_created(subscription, self.subscription_invoice(order))
        self.assertEqual((move.amount_residual, self.money_left(subscription)), (0.0, 0.0))

        # The first episode succeeded before its cutoff; the second starts with money on an invoice not yet reported paid.
        again = self.MOMENT + timedelta(hours=200)
        self.report(subscription, 'failed', 200)
        self.hourly_run(200 + HOURS - 1)
        self.assertEqual((self.clock_of(subscription), self.announced(subscription)), ((False, again), (0, 0)))
        self.hourly_run(200 + HOURS)
        marked = again + timedelta(hours=HOURS)
        self.assertEqual((self.clock_of(subscription), self.announced(subscription)), ((marked, again), (1, 0)))
        self.assertEqual(self.failures_told(subscription), 2)
        self.assertEqual(subscription._liwan_report_invoice_paid(move.id), 'applied')
        self.hourly_run(200 + HOURS + 1)
        self.assertEqual((self.clock_of(subscription), self.announced(subscription)), ((marked, again), (1, 0)))

    def test_due_money_is_what_was_received_less_what_was_given_back_and_what_a_paid_charge_holds(self):
        order, subscription = self.paid_halves()
        payments = self.env['account.payment'].search([('liwan_subscription_id', '=', subscription.id)])
        move = self.report_created(subscription, self.subscription_invoice(order, 200.0))
        self.assertEqual(subscription._liwan_report_invoice_paid(move.id), 'applied')

        def taken():
            """What the invoice holds of the payments."""
            partials = payments.move_id.line_ids.matched_debit_ids
            return sum(partials.filtered(lambda partial: partial.debit_move_id.move_id == move).mapped('amount'))

        self.assertEqual((len(payments), taken(), self.money_left(subscription)), (2, 200.0, 100.0))
        self.give_back(payments.filtered(lambda payment: payment._liwan_open_receivables()), 40.0)
        self.assertEqual(self.money_left(subscription), 300.0 - 40.0 - taken())
        self.delivery_fails(subscription)
        self.hourly_run(HOURS)
        self.assertEqual((self.clock_of(subscription), self.announced(subscription)), ((self.MARKED, self.MOMENT), (1, 0)))

        # The consumed part goes back by a credit note paid out, then is reported: no paid charge holds anything now.
        note = move._reverse_moves([{'date': move.date, 'invoice_date': move.invoice_date}])
        note.action_post()
        receivable = note.line_ids.filtered(lambda line: line.account_id.account_type == 'asset_receivable')
        (receivable | self.pay_out(payments[0], 200.0)._liwan_open_receivables()).reconcile()
        self.assertEqual(subscription._liwan_report_invoice_refunded(move.id), 'applied')
        given_back = 40.0 + 200.0
        self.today = subscription.founding_ends_on + timedelta(days=1)
        self.assertEqual((subscription.status, self.money_left(subscription)), ('ended', 300.0 - given_back))
        self.assertEqual((self.clock_of(subscription), subscription._liwan_refund_allowed()), ((self.MARKED, self.MOMENT), ALLOWED))
        self.give_back(payments.filtered(lambda payment: payment._liwan_open_receivables()), 60.0)
        self.hourly_run(HOURS + 1)
        self.assertEqual((self.money_left(subscription), subscription._liwan_refund_allowed()), (0.0, REFUSED))
        self.assertEqual(self.announced(subscription), (1, 0))

    def test_money_on_the_open_invoice_of_a_deal_activated_by_hand_is_still_due(self):
        """Half paid in advance, the rest never settled on the invoice, and the seller activates by hand: the 150 is still
        held and no paid charge counts it."""
        for marked_first in (False, True):
            with self.subTest(marked_first=marked_first):
                self.today, self.moment = self.START, self.MOMENT
                order = self.deal('percent', 50)
                self.notify(self.checkout(order, 150.0))
                subscription = self.opened(order)
                move = self.report_created(subscription, self.subscription_invoice(order))
                self.delivery_fails(subscription)
                if marked_first:
                    self.assertTrue(self.clock_at(subscription, HOURS))
                self.today = subscription.founding_ends_on + timedelta(days=1)
                self.ask(self.boss, 'POST', f'{SUBSCRIPTIONS}/{subscription.id}/activate', {
                    'reason': 'the rest at the counter', **period_json(billing_period(subscription.founding_ends_on)),
                })
                self.env.invalidate_all()
                self.assertEqual(
                    (subscription.status, subscription.charge_ids.settlement, move.amount_residual), ('active', 'manual', 150.0),
                )
                if not marked_first:
                    self.hourly_run(HOURS)
                self.assertEqual((self.clock_of(subscription), self.announced(subscription)), ((self.MARKED, self.MOMENT), (1, 0)))
                self.assertEqual(subscription._liwan_refund_allowed(), ALLOWED)

    def test_a_recompute_of_one_mixed_batch_leaves_sales_everything_of_the_orders_without_terms(self):
        ordinary = self.quotation(lines=[self.deal_line(self.seats)], pricelist_id=self.sar_pricelist.id)
        ordinary.action_confirm()
        online = self.online_order()
        online.action_confirm()
        audit = self.plan('Audit', 'DEAL-AUDIT')
        audit.invoice_policy = 'delivery'
        delivered = self.quotation(lines=[self.deal_line(audit)], pricelist_id=self.sar_pricelist.id)
        delivered.action_confirm()
        delivered.order_line.qty_delivered = 2.0
        terms = self.accepted(self.deal())
        self.opened(terms)

        orders = terms | ordinary | online | delivered
        lines = orders.order_line
        self.env.flush_all()
        # Spoil the stored columns, so only the recompute of the whole batch can give the figures back.
        self.env.cr.execute(
            "UPDATE sale_order_line SET qty_to_invoice = 99, untaxed_amount_to_invoice = 99, invoice_status = 'invoiced' "
            "WHERE id IN %s", (tuple(lines.ids),),
        )
        self.env.cr.execute("UPDATE sale_order SET invoice_status = 'invoiced' WHERE id IN %s", (tuple(orders.ids),))
        self.env.invalidate_all()
        for name in ('qty_to_invoice', 'untaxed_amount_to_invoice', 'invoice_status'):
            self.env.add_to_compute(lines._fields[name], lines)
        self.env.add_to_compute(orders._fields['invoice_status'], orders)
        self.env.flush_all()
        self.env.invalidate_all()

        amounts = dict(zip(lines, lines.mapped('amount_to_invoice')))
        expected = (
            (terms, (0.0, 0.0, 0.0, 0.0, 'no')), (ordinary, (3.0, 300.0, 300.0, 300.0, 'to invoice')),
            (online, (1.0, 115.0, 115.0, 115.0, 'to invoice')), (delivered, (2.0, 200.0, 200.0, 300.0, 'to invoice')),
        )
        for order, figures in expected:
            with self.subTest(products=order.order_line.product_id.mapped('name')):
                line = order.order_line
                self.assertEqual((
                    line.qty_to_invoice, line.untaxed_amount_to_invoice, amounts[line],
                    order._liwan_invoice_figures()['to_invoice'], order.invoice_status,
                ), figures)
