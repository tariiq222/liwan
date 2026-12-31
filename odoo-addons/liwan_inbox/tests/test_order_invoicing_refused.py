# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from .test_orders import OrderCase, cart_line
from odoo.addons.liwan_payments.models.order_service import InvoicingRefused

REFUSED_REASON = 'tax_setup'


@tagged('post_install', '-at_install', 'liwan')
class TestOrderInvoicingRefused(OrderCase):

    def test_a_checkout_whose_payment_could_not_be_invoiced_tells_the_agent_why_and_makes_nothing(self):
        order = self.deliver_cart([cart_line('SHIRT-1')])
        counted = ('sale.order', 'liwan.inbox.message')
        before = [self.env[model].search_count([]) for model in counted]
        refused = {'on': True}

        def require(_service, _company, _partner):
            if refused['on']:
                raise InvoicingRefused(REFUSED_REASON, 'no tax invoicing')
        self.patch(self.registry['liwan.payments.service'], '_liwan_require_order_invoicing', require)
        answer = self.checkout(order)
        self.assertEqual((answer.status_code, answer.json()), (422, {
            'code': 'invalid', 'message': 'no tax invoicing', 'details': {'reason': REFUSED_REASON},
        }))
        self.env.invalidate_all()
        self.assertEqual((order.state, [self.env[model].search_count([]) for model in counted]), ('cart', before))
        refused['on'] = False
        self.assertEqual(self.checkout(order).status_code, 200)
