# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A gateway settlement of a staff sale bills it once: what is invoiced and what the money settles stay distinct."""
import json

from odoo.tests import tagged

from .common import SalesFinanceCase
from odoo.addons.liwan_payments.tests.common import PAYMOB_CREDENTIALS, LiwanPayerCase
from odoo.addons.payment_paymob.controllers.main import PaymobController

HOOK = '/api/v1/public/payments/hooks/paymob/%s'
CHECKOUT = 'https://ksa.paymob.com/unifiedcheckout/'
PROVIDER_REFERENCE = '987654'
PREPAYMENT_PERCENT = 0.3


class GatewayBillingCase(LiwanPayerCase, SalesFinanceCase):
    """The live Paymob gateway and payer of ``LiwanPayerCase`` in the sales and finance establishment of
    ``SalesFinanceCase``: the payer fixture runs after that establishment's chart, users and products exist."""

    def setUp(self):
        super().setUp()
        self.env['ir.config_parameter'].sudo().set_param('sale.automatic_invoice', 'True')
        self.stub_checkout()

    def stub_checkout(self):
        """Replace the Paymob intention call (network) by a checkout page that names the transaction at the gateway."""
        Transaction = type(self.env['payment.transaction'])
        original = Transaction._get_specific_rendering_values

        def rendering(transaction, processing_values):
            if transaction.provider_code != 'paymob':
                return original(transaction, processing_values)
            transaction.provider_reference = PROVIDER_REFERENCE
            return {'api_url': CHECKOUT, 'url_params': {'publicKey': 'pk_test', 'clientSecret': 'cs_test'}}
        self.patch(Transaction, '_get_specific_rendering_values', rendering)

    def staff_order(self, percent=PREPAYMENT_PERCENT):
        """A staff quotation of the biller for 100, sent to the customer, that asks for ``percent`` at the gateway.

        A staff document is a pay document only while its customer page opens (``sale_order._liwan_is_pay_document``),
        so the quotation is sent first: a draft is the same 404 as a link that names nothing.
        """
        order = self.make_order(self.biller, self.fin, lines=[self.line(self.item, 1)])
        order.partner_id.email = 'gateway_buyer@example.test'
        order.write({'require_payment': True, 'prepayment_percent': percent})
        self.set_answer('none', False)
        self.assertEqual(self.send_via_api(self.biller, order.id)['state'], 'sent')
        order.invalidate_recordset()
        return order

    def start_checkout(self, order):
        """The public payer start of ``order``: one transaction for what it asks, no session, its own token."""
        response = self.api('POST', f'/api/v1/public/payments/orders/{order.id}/transactions', json={
            'access_token': order._portal_ensure_token(), 'provider_id': self.paymob.id, 'payment_method_id': self.card.id,
        })
        self.assertEqual(response.status_code, 200, response.text)
        return self.env['payment.transaction'].search([('sale_order_ids', 'in', order.id)], limit=1)

    def confirm(self, order):
        order.invalidate_recordset()
        self.env['liwan.sales.service']._liwan_move(order, 'confirm')
        order.invalidate_recordset()
        return order

    def payload(self, amount, reference):
        """Paymob's server-to-server notification of ``amount`` (SAR) for ``reference``."""
        return {'type': 'TRANSACTION', 'obj': {
            'id': 555001, 'amount_cents': round(amount * 100), 'created_at': '2026-10-28T10:00:00', 'currency': 'SAR',
            'error_occured': False, 'has_parent_transaction': False, 'integration_id': 1, 'is_3d_secure': True,
            'is_auth': False, 'is_capture': False, 'is_refunded': False, 'is_standalone_payment': True,
            'is_voided': False, 'owner': 1, 'pending': False, 'success': True,
            'order': {'id': int(PROVIDER_REFERENCE), 'merchant_order_id': reference},
            'source_data': {'pan': '2346', 'sub_type': 'MasterCard', 'type': 'card'},
            'data': {'message': 'Approved'},
        }}

    def signature(self, payload):
        normalized = PaymobController._normalize_response(payload['obj'], None)
        return PaymobController._compute_signature(normalized, PAYMOB_CREDENTIALS['paymob_hmac_key'])

    def settle(self, amount, reference):
        """Deliver the signed webhook the gateway sends for ``amount`` of ``reference``, as the relay does."""
        payload = self.payload(amount, reference)
        response = self.url_open(
            f'{HOOK % "webhook"}?hmac={self.signature(payload)}', data=json.dumps(payload),
            headers={'Content-Type': 'application/json'},
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.env.invalidate_all()
        return self.env['payment.transaction'].search([('reference', '=', reference)], limit=1)

    @staticmethod
    def invoicing_of(block):
        """``(kind, amount_total, amount_residual, state)`` of every invoice in an ``invoicing`` block, newest first."""
        return [(row['kind'], row['amount_total'], row['amount_residual'], row['state']) for row in block['invoices']]


@tagged('post_install', '-at_install', 'liwan')
class TestGatewayBilling(GatewayBillingCase):

    def test_a_late_settlement_of_30_adds_no_deposit_invoice_to_a_posted_invoice_of_100(self):
        """Staff post the whole 100 while the gateway payment is pending: the 30 then settles it, it does not bill it."""
        order = self.staff_order()
        transaction = self.start_checkout(order)
        self.assertEqual((transaction.amount, transaction.state), (30.0, 'draft'))
        self.confirm(order)
        full = self.invoice_order(self.biller, order, {'method': 'order'})['invoicing']['invoices'][0]
        self.assertEqual((full['kind'], full['amount_total']), ('invoice', 100.0))
        self.post_invoice(full['id'])
        transaction = self.settle(30.0, transaction.reference)
        block = self.shape(self.biller, order)['invoicing']
        self.assertEqual(self.invoicing_of(block), [('invoice', 100.0, 70.0, 'posted')])
        self.assertEqual((block['amount_invoiced'], block['amount_to_invoice'], block['amount_paid']), (100.0, 0.0, 30.0))
        self.assertEqual(transaction.state, 'done')

    def test_a_webhook_delivered_twice_bills_the_100_and_applies_the_30_once(self):
        order = self.staff_order()
        reference = self.start_checkout(order).reference
        self.confirm(order)
        full = self.invoice_order(self.biller, order, {'method': 'order'})['invoicing']['invoices'][0]
        self.post_invoice(full['id'])
        self.settle(30.0, reference)
        self.settle(30.0, reference)
        block = self.shape(self.biller, order)['invoicing']
        self.assertEqual(self.invoicing_of(block), [('invoice', 100.0, 70.0, 'posted')])
        self.assertEqual((block['amount_invoiced'], block['amount_paid']), (100.0, 30.0))
        settled = self.env['payment.transaction'].search([('reference', '=', reference)], limit=1)
        self.assertEqual(len(self.env['account.payment'].search([('payment_transaction_id', '=', settled.id)])), 1)

    def test_a_settlement_of_30_after_confirmation_bills_a_deposit_and_the_final_then_bills_70(self):
        """The other order: the money arrives before the invoice, so the deposit stands and the final deducts it."""
        order = self.staff_order()
        transaction = self.start_checkout(order)
        self.confirm(order)
        self.settle(30.0, transaction.reference)
        settled = self.shape(self.biller, order)['invoicing']
        self.assertEqual(self.invoicing_of(settled), [('down_payment', 30.0, 0.0, 'posted')])
        final = self.invoice_order(self.biller, order, {'method': 'order'})['invoicing']
        newest = final['invoices'][0]
        self.assertEqual((newest['kind'], newest['amount_total'], newest['state']), ('invoice', 70.0, 'draft'))
        invoice = self.env['account.move'].browse(newest['id'])
        self.assertEqual([line.price_total for line in invoice.invoice_line_ids.filtered('is_downpayment')], [-30.0])
        # The final is a draft here: it claims its 70 as drafted until it is posted.
        self.assertEqual(
            (final['amount_invoiced'], final['amount_drafted'], final['amount_to_invoice'], final['amount_paid']),
            (30.0, 70.0, 0.0, 30.0),
        )
        self.post_invoice(newest['id'])
        block = self.shape(self.biller, order)['invoicing']
        self.assertEqual(
            self.invoicing_of(block), [('invoice', 70.0, 70.0, 'posted'), ('down_payment', 30.0, 0.0, 'posted')],
        )
        self.assertEqual(sum(row[1] for row in self.invoicing_of(block)), 100.0, 'the two posted documents bill 100 once')
        self.assertEqual((block['amount_invoiced'], block['amount_to_invoice'], block['amount_paid']), (100.0, 0.0, 30.0))
        self.assertEqual(
            self.env['account.move'].browse(settled['invoices'][0]['id']).state, 'posted',
            'the deposit the money paid stays posted after the final deducts it',
        )

    def test_a_receipt_beyond_the_room_becomes_a_deposit_of_the_room_only(self):
        """The clamp: a 100 receipt with 20 of room bills 20, and the 80 left over stays an unapplied payment credit."""
        order = self.staff_order(percent=1.0)
        transaction = self.start_checkout(order)
        self.confirm(order)
        claimed = self.invoice_order(self.biller, order, {'method': 'amount', 'amount': 80.0})['invoicing']['invoices'][0]
        self.assertEqual((claimed['kind'], claimed['amount_total'], claimed['state']), ('down_payment', 80.0, 'draft'))
        self.settle(100.0, transaction.reference)
        block = self.shape(self.biller, order)['invoicing']
        self.assertEqual(
            self.invoicing_of(block),
            [('down_payment', 20.0, 0.0, 'posted'), ('down_payment', 80.0, 80.0, 'draft')],
            'min(uncovered 100, room 20) becomes a deposit; the drafted 80 keeps its own room',
        )
        self.assertEqual((block['amount_invoiced'], block['amount_drafted'], block['amount_to_invoice']), (20.0, 80.0, 0.0))
        payment = self.env['account.payment'].search([('payment_transaction_id', '=', transaction.id)], limit=1)
        self.assertEqual(payment.amount, 100.0)
        self.assertEqual(payment.reconciled_invoice_ids.amount_total, 20.0)
        self.assertEqual(payment.amount - payment.reconciled_invoice_ids.amount_total, 80.0, 'the excess is an unapplied credit')

    def test_a_receipt_of_100_does_not_link_to_a_staff_draft_final_of_100(self):
        """Deliberate: the draft final claims the whole 100, so the matching receipt links nothing and reconciles nothing.

        The money waits, open, until finance posts the draft final, and is matched with it then; linking the receipt to a draft
        would let a settlement act on an amount the ledger does not hold yet. A change that links it must change this test.
        """
        order = self.staff_order(percent=1.0)
        transaction = self.start_checkout(order)
        self.confirm(order)
        final = self.invoice_order(self.biller, order, {'method': 'order'})['invoicing']['invoices'][0]
        self.assertEqual((final['kind'], final['amount_total'], final['state']), ('invoice', 100.0, 'draft'))
        settled = self.settle(100.0, transaction.reference)
        self.assertFalse(settled.invoice_ids, 'the receipt links no invoice')
        invoice = self.env['account.move'].browse(final['id'])
        self.assertEqual((invoice.state, invoice.amount_residual), ('draft', 100.0), 'the draft keeps what it claims')
        self.assertEqual(self.invoicing_of(self.shape(self.biller, order)['invoicing']), [('invoice', 100.0, 100.0, 'draft')])
        payment = self.env['account.payment'].search([('payment_transaction_id', '=', settled.id)], limit=1)
        self.assertEqual(payment.amount, 100.0)
        self.assertFalse(payment.reconciled_invoice_ids, 'the receipt reconciles nothing')
