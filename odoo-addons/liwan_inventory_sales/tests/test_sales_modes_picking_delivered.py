# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The Sales suites and the goods flows when goods are delivered and invoiced as delivered (see ``sales_modes.py``)."""
from .sales_modes import ApiDeliveryMode, GoodsFlows, generate, make_case, own_tests
from odoo.addons.liwan_sales_finance.tests.test_gateway_billing import (
    GatewayBillingCase,
)

GENERATED = generate(globals(), 'picking', 'delivered')


class PrepaidTradingOrder:
    """A trading order paid in full at the gateway before anything is delivered, under (``picking``, ``delivered``)."""

    def test_the_payment_is_a_paid_deposit_that_the_final_invoice_clears_after_the_delivery(self):
        order = self.make_order(self.biller, self.fin, lines=[self.line(self.goods, 1)])
        order.partner_id.email = 'prepaid_buyer@example.test'
        order.write({'require_payment': True, 'prepayment_percent': 1.0})
        self.set_answer('none', False)
        self.assertEqual(self.send_via_api(self.biller, order.id)['state'], 'sent')
        order.invalidate_recordset()
        transaction = self.start_checkout(order)
        self.confirm(order)
        self.assertEqual(len(order.picking_ids), 1)
        total = order.amount_total
        transaction = self.settle(total, transaction.reference)
        self.assertEqual(transaction.state, 'done')
        # Nothing is delivered, so no goods are billable: the receipt is billed as a deposit of the whole sale and settles it.
        waiting = self.shape(self.biller, order)['invoicing']
        self.assertEqual(self.invoicing_of(waiting), [('down_payment', total, 0.0, 'posted')])
        self.assertEqual((waiting['amount_invoiced'], waiting['amount_paid'], waiting['amount_to_invoice']), (total, total, 0.0))
        deposit = self.env['account.move'].browse(waiting['invoices'][0]['id'])
        payment = self.env['account.payment'].search([('payment_transaction_id', '=', transaction.id)])
        self.assertEqual((payment.amount, payment.reconciled_invoice_ids), (total, deposit))
        self.assertEqual(self.invoice_order(self.biller, order, expect=422)['code'], 'nothing_to_invoice')
        self.deliver(order)
        # The final invoice bills the delivered goods and deducts the deposit: it asks for nothing more.
        final = self.invoice_order(self.biller, order)['invoicing']['invoices'][0]
        self.assertEqual((final['kind'], final['amount_total'], final['state']), ('invoice', 0.0, 'draft'))
        lines = self.env['account.move'].browse(final['id']).invoice_line_ids.filtered(lambda line: line.display_type == 'product')
        self.assertEqual(lines.filtered('is_downpayment').mapped('price_total'), [-total])
        self.assertEqual([(line.product_id, line.quantity, line.price_total) for line in lines if not line.is_downpayment], [
            (self.goods.product_variant_id, 1.0, total),
        ])
        self.post_invoice(final['id'])
        done = self.shape(self.biller, order)['invoicing']
        self.assertEqual(self.invoicing_of(done), [('invoice', 0.0, 0.0, 'posted'), ('down_payment', total, 0.0, 'posted')])
        self.assertEqual(
            (done['status'], done['amount_invoiced'], done['amount_paid'], done['amount_to_invoice']), ('invoiced', total, total, 0.0),
        )
        self.assertEqual(self.invoice_order(self.biller, order, expect=422)['code'], 'nothing_to_invoice')


TestPrepaidTradingOrder_picking_delivered = make_case(
    __name__, 'TestPrepaidTradingOrder_picking_delivered', (PrepaidTradingOrder, GoodsFlows, GatewayBillingCase, ApiDeliveryMode),
    own_tests(PrepaidTradingOrder), 'picking', 'delivered', 'liwan_sales_finance', 'liwan',
)
