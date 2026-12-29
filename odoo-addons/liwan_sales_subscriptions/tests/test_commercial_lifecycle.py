# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""One real commercial ledger across Sales, Subscriptions, Payments and Finance.

Only provider transport, the subscription clock and cron progress commits are
replaced by the shared fixtures. Acceptance and founding use their HTTP routes;
invoices, receipts, reconciliation, refund records and coverage use real models.
"""
from datetime import timedelta

from odoo import Command
from odoo.tests import tagged

from .finance_common import FinanceDealCase
from .test_refund_clock import FailedDeliveryMoves
from odoo.addons.liwan_subscriptions.tests.test_founding_execution_wire import binding

INTEGRATION = '/api/v1/integration/subscriptions'
SCOPE_EXECUTE = 'subscriptions.founding.execute'
SCOPE_DELIVERY = 'subscriptions.delivery.write'
WORKSPACE = 'https://acme.example.sa'
RECEIPT = '66666666-6666-4666-8666-666666666666'
TOTAL = 345.0


@tagged('post_install', '-at_install', 'liwan', 'liwan_commercial_lifecycle')
class TestCommercialLifecycle(FailedDeliveryMoves, FinanceDealCase):

    def pay(self, order, amount):
        """The fixture's signed gateway notification, for this order's own customer."""
        tx = self.paymob_transaction(
            amount, sale_order_ids=[Command.set(order.ids)], partner_id=order.partner_id.id,
        )
        tx._process('paymob', self.paymob_notification(tx, round(amount * 100)))
        tx._post_process()
        self.env.invalidate_all()
        return tx

    def accepted_and_paid(self):
        order = self.seats_deal()
        self.assertEqual((order.state, order.amount_untaxed, order.amount_total), ('sent', 300.0, TOTAL))
        self.accepted(order)
        self.assertEqual((order.state, order.liwan_answer), ('sent', 'accepted'))
        self.assertFalse(order.liwan_subscription_id)
        tx = self.pay(order, TOTAL)
        subscription = self.opened(order)
        self.assertEqual((tx.state, tx.amount, tx.payment_id.amount), ('done', TOTAL, TOTAL))
        self.assertEqual(tx.payment_id.liwan_subscription_id, subscription)
        self.assertEqual((subscription.partner_id, subscription.status), (order.partner_id, 'founding'))
        self.assertEqual(self.money_left(subscription), TOTAL)
        self.assertFalse(subscription.charge_ids or self.bills(subscription))
        return order, subscription, tx

    def machine_key(self):
        _key, value = self.env['liwan.integration.key'].with_company(self.company)._liwan_create_key({
            'name': 'Commercial lifecycle', 'kind': 'secret', 'scopes': [SCOPE_EXECUTE, SCOPE_DELIVERY],
        })
        return value

    def machine_call(self, subscription, key, suffix, body, method='POST'):
        self.authenticate(None, None)
        response = self.url_open(f'{INTEGRATION}/{subscription.id}/{suffix}', method=method, json=body, headers={
            'Content-Type': 'application/json', 'Authorization': f'Bearer {key}',
        })
        self.assertEqual(response.status_code, 200, response.text)
        self.env.invalidate_all()
        return response.json()

    def issue(self, subscription, key):
        bound = {**binding(), 'subscription_id': subscription.id, 'source_revision': subscription.revision}
        answer = self.execute(subscription, key, bound, 'issue')
        self.assertTrue(answer['ok'], answer)
        self.assertEqual(answer['state'], 'issued')
        return bound, answer['grant']

    def execute(self, subscription, key, bound, action, grant=None, **extra):
        body = {'action': action, 'binding': bound, **extra}
        if grant is not None:
            body['grant'] = grant
        return self.machine_call(subscription, key, 'founding-execution', body)

    def test_accepted_quote_delivered_paid_first_period_and_paid_renewal(self):
        order, subscription, tx = self.accepted_and_paid()
        key = self.machine_key()
        bound, grant = self.issue(subscription, key)
        for action, state in (('consume', 'consumed'), ('publish', 'publishing'), ('deliver', 'delivered')):
            extra = {'workspace_url': WORKSPACE} if action == 'deliver' else {}
            answer = self.execute(subscription, key, bound, action, grant, **extra)
            self.assertTrue(answer['ok'], answer)
            self.assertEqual(answer['state'], state)
        # A successful provisional response is not completed customer delivery.
        self.assertEqual(subscription.delivery_state, 'pending')
        self.assertFalse(subscription.workspace_url or subscription.paid_until)
        confirmed = self.execute(subscription, key, bound, 'confirm', grant)
        self.assertTrue(confirmed['ok'], confirmed)
        self.assertEqual((confirmed['state'], subscription.delivery_state, subscription.workspace_url), ('confirmed', 'delivered', WORKSPACE))
        self.assertEqual(subscription.status, 'founding')

        self.today = subscription.founding_ends_on
        self.run_billing()
        first = self.bills(subscription)
        self.assertEqual(len(first), 1)
        self.assertEqual((first.state, first.amount_untaxed, first.amount_tax, first.amount_total, first.amount_residual), ('posted', 300.0, 45.0, TOTAL, 0.0))
        first_charge = subscription.charge_ids
        self.assertEqual(len(first_charge), 1)
        self.assertEqual((first_charge.invoice_id, first_charge.settlement, subscription.status), (first.id, 'paid', 'active'))
        self.assertEqual(subscription.paid_until, first_charge.period_end)
        self.assertEqual(self.money_left(subscription), 0.0)
        self.assertFalse(order.invoice_ids)

        self.today = subscription.renewal_date
        self.run_billing()
        renewal = self.bills(subscription) - first
        self.assertEqual(len(renewal), 1)
        self.assertEqual((renewal.state, renewal.amount_untaxed, renewal.amount_tax, renewal.amount_total, renewal.amount_residual), ('posted', 300.0, 45.0, TOTAL, TOTAL))
        renewal_charge = subscription.charge_ids - first_charge
        self.assertEqual(len(renewal_charge), 1)
        self.assertEqual((renewal_charge.invoice_id, renewal_charge.settlement), (renewal.id, False))
        self.assertEqual(renewal_charge.period_start, first_charge.period_end + timedelta(days=1))
        self.assertEqual(subscription.paid_until, first_charge.period_end)

        wizard = self.env['account.payment.register'].with_user(self.accountant).with_context(
            active_model='account.move', active_ids=renewal.ids,
        ).create({'amount': TOTAL, 'payment_date': self.today})
        wizard.action_create_payments()
        self.env.invalidate_all()
        self.assertEqual((renewal.amount_residual, renewal_charge.settlement, subscription.status), (0.0, 'paid', 'active'))
        self.assertEqual(subscription.paid_until, renewal_charge.period_end)
        self.assertGreater(subscription.renewal_date, self.today)

        # Replayed acknowledgement, gateway post-processing and billing award no second period or invoice.
        paid_until = subscription.paid_until
        revision = subscription.revision
        self.assertEqual(self.execute(subscription, key, bound, 'confirm', grant), confirmed)
        tx._post_process()
        self.run_billing()
        self.assertEqual((self.bills(subscription), subscription.charge_ids), (first | renewal, first_charge | renewal_charge))
        self.assertEqual(subscription.charge_ids.mapped('settlement'), ['paid', 'paid'])
        self.assertEqual((subscription.paid_until, subscription.revision), (paid_until, revision))
        self.assertEqual(self.subscriptions_of(order), subscription)
        self.assertFalse(order.invoice_ids)

    def test_paid_founding_failure_at_72_hours_is_closed_ended_and_refunded_once(self):
        order, subscription, tx = self.accepted_and_paid()
        key = self.machine_key()
        failure = self.machine_call(subscription, key, 'delivery', {
            'state': 'failed', 'reason': 'no capacity', 'reported_at': self.moment.strftime('%Y-%m-%dT%H:%M:%SZ'),
        }, method='PUT')
        self.assertTrue(failure['applied'])
        self.assertEqual((subscription.delivery_state, subscription.delivery_failed_at), ('failed', self.MOMENT))
        bound, grant = self.issue(subscription, key)
        self.assertFalse(self.clock_at(subscription, 72 - 1 / 3600))
        self.assertFalse(subscription.refund_due_at)
        self.assertEqual(self.announced(subscription), (0, 0))
        self.assertTrue(self.clock_at(subscription, 72))
        self.assertEqual(subscription.refund_due_at, self.MOMENT + timedelta(hours=72))
        self.assertEqual(self.announced(subscription), (1, 0))
        self.assertFalse(self.clock_at(subscription, 73))
        self.assertEqual(self.announced(subscription), (1, 0))
        self.assertEqual(subscription._liwan_founding_financial_permission(), {'allowed': False, 'reason': 'founding_execution_held'})

        for action in ('abort', 'close'):
            extra = {'closure': {'host_closed': True, 'route_disabled': True, 'receipt_id': RECEIPT}} if action == 'close' else {}
            answer = self.execute(subscription, key, bound, action, grant, **extra)
            self.assertTrue(answer['ok'], answer)
        self.assertTrue(subscription._liwan_founding_financial_permission()['allowed'])
        subscription.with_user(self.boss)._liwan_end('the workspace could not be set up')
        self.act(self.boss, order.id, 'cancel')
        self.env['liwan.payments.service']._liwan_record_refund(order, TOTAL, 'LIFECYCLE-RETURNED')
        self.env.invalidate_all()
        refund = tx.child_transaction_ids
        self.assertEqual(len(refund), 1)
        self.assertEqual((refund.state, refund.amount, refund.payment_id.payment_type, refund.payment_id.amount), ('done', -TOTAL, 'outbound', TOTAL))
        self.assertEqual((order.state, subscription.status, self.money_left(subscription)), ('cancel', 'ended', 0.0))
        self.assertFalse(subscription.refund_due_at or subscription.delivery_failed_at or subscription.paid_until or subscription.workspace_url)
        self.assertFalse(subscription.charge_ids or self.bills(subscription))

        refund._post_process()
        self.env['liwan.payments.service']._liwan_finish_refund(refund)
        self.today = subscription.founding_ends_on
        self.run_billing()
        self.hourly_run(74)
        self.assertEqual(tx.child_transaction_ids, refund)
        self.assertEqual(self.money_left(subscription), 0.0)
        self.assertEqual(self.announced(subscription), (1, 0))
        self.assertFalse(subscription.refund_due_at or subscription.charge_ids or self.bills(subscription))
