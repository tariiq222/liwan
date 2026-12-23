# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A cheque clearing at the same time as another cheque, a payment or the hourly run, between two real transactions."""
from contextlib import contextmanager
from datetime import timedelta

from psycopg2.errors import SerializationFailure

from odoo import fields
from odoo.tests import tagged
from odoo.tools import mute_logger

from .race_common import CommittedSubscriptionCase
from odoo.addons.liwan_finance.tests.test_finance_invoice_paid_race import (
    TestFinanceInvoicePaidRace,
)


@tagged('post_install', '-at_install', 'liwan')
class TestChequeRaces(CommittedSubscriptionCase, TestFinanceInvoicePaidRace):
    """Finance's committed invoices that wait for a cheque (its own races are not collected again: Odoo runs the tests a
    class defines itself), each billed to a committed subscription. The invoices were announced before, so Finance decides
    nothing and only the bridge can make the two transactions conflict."""

    def setUp(self):
        super().setUp()
        self.patch(type(self.env['liwan.subscription']), '_liwan_notify', lambda *args, **kwargs: False)

    @contextmanager
    def billed_awaiting(self, kind, created=True):
        """The fixture whose ``kind`` invoice (``cheques`` or ``mixed``) bills the subscription, reported created or not."""
        with self.invoices_awaiting_a_cheque() as fixture:
            self.invoice_id = fixture[kind]
            with self.registry.cursor() as cursor:
                cursor.execute(
                    'UPDATE account_move SET liwan_subscription_id = %s, liwan_paid_announced_at = now() WHERE id = %s',
                    [self.subscription_id, self.invoice_id],
                )
                if created:
                    self.report_created(self._env(cursor))
            yield fixture

    def subscription(self, env):
        return env['liwan.subscription'].browse(self.subscription_id)

    def report_created(self, env):
        subscription = self.subscription(env)
        subscription._liwan_report_invoice_created(subscription._liwan_due_charge(ahead=True), self.invoice_id)

    def match(self, lines):
        """The reconciliation of ``lines`` as a step of a race."""
        return lambda env: env['account.move.line'].browse(lines).reconcile()

    def post_again(self, env):
        env['account.move'].browse(self.invoice_id).action_post()

    @contextmanager
    def reset_to_draft(self):
        """The invoice of the two cheques back in draft with both still on it, billing the charge due today."""
        billing_day = fields.Date.today() + timedelta(days=10)
        self.patch(type(self.env['liwan.subscription']), '_liwan_today', lambda *args, **kwargs: billing_day)
        self.patch(type(self.env['account.move']), '_liwan_bills', lambda move, due: True)
        with self.billed_awaiting('cheques', created=False) as fixture:
            with self.registry.cursor() as cursor:
                self._env(cursor)['account.move'].browse(self.invoice_id).button_draft()
            yield fixture

    def adopt(self, env):
        """What the run does with a posted invoice no charge carries, once it holds the subscription."""
        subscription = self.subscription(env)
        self.assertTrue(subscription._liwan_try_lock())
        if not subscription.charge_ids:
            subscription._liwan_adopt(env['account.move'].browse(self.invoice_id), subscription._liwan_due_charge(ahead=True))

    def catch_up(self, env):
        subscription = self.subscription(env)
        self.assertTrue(subscription._liwan_try_lock())
        subscription._liwan_catch_up()

    def assert_paid_once(self, first_step, second_step):
        """Both steps start from the same snapshot, in which the other one did not happen. The first commits; the second
        fails to serialize, and its retry leaves the subscription paid by exactly one report."""
        with self.registry.cursor() as first, self.registry.cursor() as second:
            self.assertEqual(self.subscription(self._env(second)).status, 'founding')  # opens the snapshot
            first_step(self._env(first))
            first.commit()
            with mute_logger('odoo.sql_db'), self.assertRaises(SerializationFailure):
                second_step(self._env(second))
            second.rollback()
            second_step(self._env(second))
            second.commit()
        with self.registry.cursor() as fresh:
            subscription = self.subscription(self._env(fresh))
            self.assertEqual((subscription.status, subscription.charge_ids.settlement), ('active', 'paid'))
            self.assertEqual(subscription.log_ids.mapped('trigger').count('invoice_paid'), 1)

    def test_two_cheques_clearing_at_once_pay_once(self):
        with self.billed_awaiting('cheques') as fixture:
            self.assert_paid_once(*(self.match(lines) for lines in fixture['cheque_matches']))

    def test_the_last_card_payment_and_a_clearing_at_once_pay_once(self):
        with self.billed_awaiting('mixed') as fixture:
            self.assert_paid_once(self.match(fixture['card_match']), self.match(fixture['deposit_match']))

    def test_a_clearing_and_the_last_card_payment_at_once_pay_once(self):
        with self.billed_awaiting('mixed') as fixture:
            self.assert_paid_once(self.match(fixture['deposit_match']), self.match(fixture['card_match']))

    def settled_but_one(self, fixture):
        """Clear the first of the two cheques, so the second one is the only step left."""
        with self.registry.cursor() as cursor:
            self.match(fixture['cheque_matches'][0])(self._env(cursor))
        return self.match(fixture['cheque_matches'][1])

    def test_posting_a_draft_again_and_a_clearing_at_once_pay_once(self):
        with self.reset_to_draft() as fixture:
            self.assert_paid_once(self.post_again, self.settled_but_one(fixture))

    def test_a_clearing_and_posting_a_draft_again_at_once_pay_once(self):
        with self.reset_to_draft() as fixture:
            self.assert_paid_once(self.settled_but_one(fixture), self.post_again)

    def test_an_adoption_and_a_clearing_at_once_pay_once(self):
        with self.billed_awaiting('cheques', created=False) as fixture:
            self.assert_paid_once(self.adopt, self.settled_but_one(fixture))

    def test_a_clearing_and_an_adoption_at_once_pay_once(self):
        with self.billed_awaiting('cheques', created=False) as fixture:
            self.assert_paid_once(self.settled_but_one(fixture), self.adopt)

    def test_the_catch_up_and_a_clearing_at_once_pay_once(self):
        with self.billed_awaiting('cheques') as fixture:
            self.assert_paid_once(self.catch_up, self.settled_but_one(fixture))

    def test_a_clearing_and_the_catch_up_at_once_pay_once(self):
        with self.billed_awaiting('cheques') as fixture:
            self.assert_paid_once(self.settled_but_one(fixture), self.catch_up)
