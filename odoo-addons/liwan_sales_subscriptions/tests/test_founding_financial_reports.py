# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A founding hold prevents authorization, never the report of money already returned outside Liwan."""
from odoo.tests import tagged

from .common import DealCase
from .test_refund_clock import FailedDeliveryMoves, TestPrepaidRefundClock
from odoo.addons.liwan_integrations_sa.models.constants import INTEGRATION_USER
from odoo.addons.liwan_integrations_sa.models.ir_http import (
    AUTH_CONTEXT,
    OK,
    IntegrationAuth,
)
from odoo.addons.liwan_subscriptions.tests.test_founding_execution_wire import binding

HELD = {'allowed': False, 'reason': 'founding_execution_held'}
SCOPE = 'subscriptions.founding.execute'


@tagged('post_install', '-at_install', 'liwan')
class TestFoundingFinancialReports(FailedDeliveryMoves, DealCase):

    pay = TestPrepaidRefundClock.pay
    prepaid_deal = TestPrepaidRefundClock.prepaid_deal

    def issue(self, subscription):
        key, _value = self.env['liwan.integration.key'].with_company(self.company)._liwan_create_key({
            'name': 'Founding financial reports', 'kind': 'secret', 'scopes': [SCOPE],
        })
        machine = subscription.with_user(self.env.ref(INTEGRATION_USER)).with_context(**{
            'allowed_company_ids': self.company.ids,
            AUTH_CONTEXT: IntegrationAuth(OK, key_id=key.id, company_id=self.company.id, scope=SCOPE),
        })
        bound = {**binding(), 'subscription_id': subscription.id, 'source_revision': subscription.revision}
        answer = machine._liwan_founding_execution({'action': 'issue', 'binding': bound})
        self.assertTrue(answer['ok'], answer)
        return machine, bound, answer['grant']

    def gateway_returned(self, order, amount):
        """The gateway already returned money: post-processing books it without requesting another refund."""
        refund = order.transaction_ids._create_child_transaction(amount, is_refund=True, provider_reference='EXTERNAL-RETURN')
        refund._set_done()
        refund._post_process()
        self.env['liwan.payments.service']._liwan_finish_refund(refund)
        self.env.invalidate_all()
        return refund

    def test_already_executed_gateway_refund_of_held_due_prepayment_is_recordable(self):
        order, subscription = self.prepaid_deal()
        self.delivery_fails(subscription)
        self.issue(subscription)
        self.assertTrue(self.clock_at(subscription, 72))
        self.assertEqual(subscription._liwan_refund_allowed(), HELD)
        payment = order._liwan_staff_payment(self.env.user)
        self.assertEqual((payment['amount_to_refund'], payment['amount_refundable']), (300.0, 300.0))
        self.env['liwan.payments.service']._liwan_record_refund(order, 300.0, 'ALREADY-RETURNED')
        self.env.invalidate_all()
        refund = order.transaction_ids.child_transaction_ids
        self.assertEqual((refund.state, refund.amount, refund.payment_id.amount), ('done', -300.0, 300.0))
        self.assertEqual(self.money_left(subscription), 0.0)
        self.assertEqual((subscription.status, subscription.delivery_state), ('founding', 'failed'))
        self.assertFalse(subscription.workspace_url)
        self.assertEqual(subscription.delivery_failed_at, self.MOMENT)
        self.assertEqual(subscription._liwan_founding_execution_record().state, 'closing')
        self.assertEqual(subscription._liwan_founding_financial_permission(), HELD)

    def test_already_executed_partial_refund_seals_provisional_execution_without_ending(self):
        order, subscription = self.prepaid_deal()
        machine, bound, grant = self.issue(subscription)
        for action in ('consume', 'publish'):
            self.assertTrue(machine._liwan_founding_execution({'action': action, 'binding': bound, 'grant': grant})['ok'])
        self.assertTrue(machine._liwan_founding_execution({
            'action': 'deliver', 'binding': bound, 'grant': grant, 'workspace_url': 'https://acme.example.sa',
        })['ok'])
        refund = self.gateway_returned(order, 50.0)
        self.assertEqual((refund.state, refund.payment_id.amount), ('done', 50.0))
        self.assertEqual(self.money_left(subscription), 250.0)
        self.assertEqual((subscription.status, subscription.delivery_state), ('founding', 'failed'))
        self.assertEqual(subscription.delivery_failed_at, self.MOMENT)
        self.assertFalse(subscription.workspace_url)
        self.assertEqual(subscription._liwan_founding_execution_record().state, 'closing')
        self.assertEqual(subscription._liwan_founding_financial_permission(), HELD)
        self.assertEqual(machine._liwan_founding_execution({
            'action': 'confirm', 'binding': bound, 'grant': grant,
        }), {'ok': False, 'reason': 'terminal'})

    def test_stopped_proof_keeps_the_due_prepayment_recordable_on_fresh_computation(self):
        order, subscription = self.prepaid_deal()
        self.delivery_fails(subscription)
        machine, bound, grant = self.issue(subscription)
        self.assertTrue(self.clock_at(subscription, 72))
        self.assertTrue(machine._liwan_founding_execution({'action': 'abort', 'binding': bound, 'grant': grant})['ok'])
        self.assertTrue(machine._liwan_founding_execution({
            'action': 'close', 'binding': bound, 'grant': grant,
            'closure': {'host_closed': True, 'route_disabled': True, 'receipt_id': '66666666-6666-4666-8666-666666666666'},
        })['ok'])
        self.env.add_to_compute(order._fields['liwan_refund_due_amount'], order)
        self.env.flush_all()
        self.env.invalidate_all()
        fresh = self.env['sale.order'].browse(order.id)
        self.assertEqual(fresh.liwan_refund_due_amount, 300.0)
        self.env['liwan.payments.service']._liwan_record_refund(fresh, 300.0, 'RETURN-AFTER-PROOF')
        self.assertEqual(fresh.transaction_ids.child_transaction_ids.state, 'done')
        self.assertEqual(subscription._liwan_founding_execution_record().state, 'closed')
        self.assertEqual(subscription.status, 'founding')

    def test_unrelated_order_of_same_customer_keeps_its_refund_reporting(self):
        held_order, subscription = self.prepaid_deal()
        self.issue(subscription)
        ordinary = self.payable('full', None, 'none', scope=self.office, lines=[self.deal_line(self.desk)])
        ordinary.partner_id = held_order.partner_id
        self.pay(ordinary, 300.0)
        self.act(self.boss, ordinary.id, 'cancel')
        self.env['liwan.payments.service']._liwan_record_refund(ordinary, 300.0, 'OTHER-ORDER')
        self.env.invalidate_all()
        refund = ordinary.transaction_ids.child_transaction_ids
        self.assertEqual((refund.state, refund.payment_id.amount), ('done', 300.0))
        self.assertEqual(self.money_left(subscription), 300.0)
        self.assertEqual(subscription._liwan_founding_execution_record().state, 'issued')
