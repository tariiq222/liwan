# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo import fields
from odoo.tests import tagged

from .paid_booking_common import LiwanPaidBookingCase
from .test_booking_payment_routes import BOOKINGS, PUBLIC_BOOKINGS
from odoo.addons.liwan_payments.models.order_service import InvoicingRefused

REFUSED_REASON = 'tax_setup'


@tagged('post_install', '-at_install', 'liwan')
class TestBookingInvoicingRefused(LiwanPaidBookingCase):
    """A prepaid booking whose payment could not be invoiced is not scheduled: staff read why, the invited customer does not."""

    def setUp(self):
        super().setUp()
        self.customer.write({'phone': '+966500000009', 'liwan_party': True})
        self.invitation = self.book(scheduled=False)
        self.invitation._portal_ensure_token()
        self.refused = True
        self.patch(self.registry['liwan.payments.service'], '_liwan_require_order_invoicing', self.require)
        self.counts = self.count()

    def require(self, _company, _partner):
        if self.refused:
            raise InvoicingRefused(REFUSED_REASON, 'no tax invoicing')

    def count(self):
        return [self.env[model].search_count([]) for model in ('sale.order', 'resource.booking')]

    def assert_nothing_made(self):
        self.env.invalidate_all()
        self.assertEqual((self.invitation.start, self.count()), (False, self.counts))

    def window(self):
        today = fields.Date.today()
        return f'from={today + timedelta(days=2)}&to={today + timedelta(days=9)}'

    def test_staff_read_the_reason(self):
        self.authenticate('appointments_booker', 'appointments_booker_pass_123')
        slots = self.api('GET', f'/api/v1/appointments/types/{self.paid_type.id}/slots?{self.window()}')
        start = slots.json()['items'][0]['start']
        for path, body in (
            (BOOKINGS, {'type_id': self.paid_type.id, 'requester_id': self.customer.id, 'start': start}),
            (f'{BOOKINGS}/{self.invitation.id}/schedule', {'start': start}),
        ):
            with self.subTest(path=path):
                answer = self.api('POST', path, json=body)
                self.assertEqual((answer.status_code, answer.json()), (422, {
                    'code': 'invalid', 'message': 'no tax invoicing', 'details': {'reason': REFUSED_REASON},
                }))
                self.assert_nothing_made()

    def test_the_invited_customer_reads_that_it_is_not_offered(self):
        path, token = f'{PUBLIC_BOOKINGS}/{self.invitation.id}', self.invitation.access_token
        slots = self.api('GET', f'{path}/slots?access_token={token}&{self.window()}')
        body = {'access_token': token, 'start': slots.json()['items'][0]['start']}
        answer = self.api('POST', f'{path}/schedule', json=body)
        self.assertEqual((answer.status_code, answer.json()), (422, {
            'code': 'invalid', 'message': 'the type of this booking is no longer offered',
        }))
        self.assert_nothing_made()
        self.refused = False
        self.assertEqual(self.api('POST', f'{path}/schedule', json=body).status_code, 200)
