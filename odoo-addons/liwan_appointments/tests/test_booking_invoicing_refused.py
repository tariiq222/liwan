# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo import fields
from odoo.tests import tagged

from .paid_booking_common import LiwanPaidBookingCase
from .test_booking_payment_routes import BOOKINGS, PUBLIC_BOOKINGS
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_payments.models.order_service import InvoicingRefused

REFUSED_REASON = 'tax_setup'


class RefusedBookingCase(LiwanPaidBookingCase):
    """An invitation to a paying type that nobody scheduled yet."""

    def setUp(self):
        super().setUp()
        self.customer.write({'phone': '+966500000009', 'liwan_party': True})
        self.invitation = self.book(scheduled=False)
        self.invitation._portal_ensure_token()
        self.counts = self.count()

    def count(self):
        return [self.env[model].search_count([]) for model in ('sale.order', 'resource.booking')]

    def assert_nothing_made(self):
        self.env.invalidate_all()
        self.assertEqual((self.invitation.start, self.count()), (False, self.counts))

    def window(self):
        today = fields.Date.today()
        return f'from={today + timedelta(days=2)}&to={today + timedelta(days=9)}'

    def first_slot(self):
        slots = self.api('GET', f'/api/v1/appointments/types/{self.paid_type.id}/slots?{self.window()}')
        return slots.json()['items'][0]['start']


@tagged('post_install', '-at_install', 'liwan')
class TestBookingInvoicingRefused(RefusedBookingCase):
    """A prepaid booking whose payment could not be invoiced is not scheduled: staff read why, the invited customer does not."""

    def setUp(self):
        super().setUp()
        self.refused = True
        self.patch(self.registry['liwan.payments.service'], '_liwan_require_order_invoicing', self.require)

    def require(self, _company, _partner):
        if self.refused:
            raise InvoicingRefused(REFUSED_REASON, 'no tax invoicing')

    def test_staff_read_the_reason(self):
        self.authenticate('appointments_booker', 'appointments_booker_pass_123')
        start = self.first_slot()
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

    def test_an_invitation_that_could_schedule_nothing_is_not_handed_out(self):
        self.authenticate('appointments_booker', 'appointments_booker_pass_123')
        free = self.book(self.booking_type, scheduled=False)
        path = f'{BOOKINGS}/{self.invitation.id}/invitation'
        answer = self.api('POST', path)
        self.assertEqual((answer.status_code, answer.json()), (422, {
            'code': 'invalid', 'message': 'no tax invoicing', 'details': {'reason': REFUSED_REASON},
        }))
        self.assertEqual(self.api('POST', f'{BOOKINGS}/{free.id}/invitation').status_code, 200)
        self.refused = False
        self.assertEqual(self.api('POST', path).json()['path'], self.invitation.get_portal_url())
        self.schedule(self.invitation)
        self.assertTrue(self.order_of(self.invitation))
        self.refused = True
        self.assertEqual(self.api('POST', path).status_code, 200, 'an order that exists keeps its pay link')

    def test_a_booking_scheduled_before_its_type_took_payment_keeps_its_link(self):
        self.authenticate('appointments_booker', 'appointments_booker_pass_123')
        scheduled = self.book(self.booking_type)
        self.booking_type.with_user(self.manager)._liwan_set_payment(online_payment='full', price=115.0)
        self.assertTrue(scheduled.start)
        self.assertFalse(scheduled.sudo().sale_order_line_id)
        answer = self.api('POST', f'{BOOKINGS}/{scheduled.id}/invitation')
        self.assertEqual((answer.status_code, answer.json()), (200, {'path': scheduled.get_portal_url()}))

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


@tagged('post_install', '-at_install', 'liwan')
class TestBookingOfVatCompany(RefusedBookingCase):
    """The rule of ``liwan_finance`` itself, through the routes."""

    def test_a_vat_company_whose_journal_is_not_linked_takes_prepaid_bookings_once_it_is(self):
        self.owe_zatca()
        self.authenticate('appointments_booker', 'appointments_booker_pass_123')
        path, body = f'{BOOKINGS}/{self.invitation.id}', {'start': self.first_slot()}
        for finance, reason in ((True, 'zatca_not_linked'), (False, 'tax_invoicing_needs_finance')):
            set_probe_feature(self, 'finance.enabled', finance)
            for action, payload in (('schedule', body), ('invitation', {})):
                with self.subTest(finance=finance, action=action):
                    answer = self.api('POST', f'{path}/{action}', json=payload)
                    self.assertEqual((answer.status_code, answer.json().get('details')), (422, {'reason': reason}), answer.text)
        self.assert_nothing_made()
        with self.zatca_linked():
            answer = self.api('POST', f'{path}/schedule', json=body)
        self.assertEqual(answer.status_code, 200, answer.text)
        self.assertTrue(self.order_of(self.invitation))
