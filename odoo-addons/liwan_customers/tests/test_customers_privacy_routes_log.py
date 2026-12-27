# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The erase route and the log of a privacy request: the receipt date in, the dates and the kept keys out.

A caller without ``customers.erase`` (403) and a customer the caller cannot see (404) are proved by
``test_customers_privacy``.
"""
import datetime

from odoo.tests import tagged

from odoo.addons.liwan_customers.models import privacy_hooks
from odoo.addons.liwan_customers.tests.test_customers_privacy import ADMIN, url
from odoo.addons.liwan_customers.tests.test_customers_privacy_sealed import (
    KEPT_MODEL,
    REASON,
    SEALED_KEY,
    PrivacyRequestCase,
)


@tagged('post_install', '-at_install', 'liwan')
class TestCustomersPrivacyRoutesLog(PrivacyRequestCase):

    def setUp(self):
        super().setUp()
        self.holder, self.other = self.make_customers()
        self.today = self.env['liwan.entitlement.service']._liwan_company_today(self.root_company)

    def post_erase(self, customer, **extra):
        """Preview and erase ``customer`` as the administrator, with ``extra`` in the erase body; the erase response."""
        self.sign_in(ADMIN)
        token = self.preview(customer)['token']
        return self.api('POST', url(customer.id, 'erase'), {
            'token': token, 'confirmation': customer.name, 'reason': REASON, **extra,
        })

    def erased_body(self, customer, **extra):
        response = self.post_erase(customer, **extra)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def assert_refused_and_untouched(self, response, code, field):
        self.assertEqual((response.status_code, response.json()['code'], response.json()['field']), (422, code, field),
                         response.text)
        self.env.invalidate_all()
        self.assertEqual((self.holder.name, self.holder.active), ('First Customer', True))
        self.assertFalse(self.log(self.holder))

    def test_the_receipt_date_is_stored_and_answered_with_the_reply_date_and_the_kept_keys(self):
        self.seal()
        self.stub_retained('posted_invoices')
        received_on = self.today - datetime.timedelta(days=12)
        body = self.erased_body(self.other, received_on=received_on.isoformat())
        reply_due = received_on + datetime.timedelta(days=30)
        self.assertEqual((body['received_on'], body['reply_due'], body['retained']),
                         (received_on.isoformat(), reply_due.isoformat(), ['posted_invoices']))
        request = self.log(self.other)
        self.assertEqual((request.id, request.received_on, request.reply_due, request.retained),
                         (body['request_id'], received_on, reply_due, ['posted_invoices']))

    def test_the_receipt_date_is_today_when_the_body_omits_it(self):
        self.seal()
        body = self.erased_body(self.other)
        self.assertEqual((body['received_on'], body['reply_due'], body['retained']),
                         (self.today.isoformat(), (self.today + datetime.timedelta(days=30)).isoformat(), []))
        self.assertEqual(self.log(self.other).received_on, self.today)

    def test_a_malformed_or_future_receipt_date_is_refused_and_nothing_is_erased(self):
        tomorrow = (self.today + datetime.timedelta(days=1)).isoformat()
        for value in ('2026-13-01', '01/11/2026', '20261101', '2026-11-01T10:00:00', '', 20261101, tomorrow):
            with self.subTest(value=value):
                self.assert_refused_and_untouched(
                    self.post_erase(self.holder, received_on=value), 'invalid', 'received_on',
                )

    def test_an_unknown_body_field_is_still_refused(self):
        self.assert_refused_and_untouched(
            self.post_erase(self.holder, reply_due=self.today.isoformat()), 'unknown_field', 'reply_due',
        )

    def test_a_customer_with_a_sealed_record_is_answered_like_one_without(self):
        self.seal(KEPT_MODEL)
        bodies = [self.erased_body(customer) for customer in (self.holder, self.other)]
        self.assertEqual(set(bodies[0]), {
            'customer_id', 'erased', 'request_id', 'items', 'received_on', 'reply_due', 'retained',
        })
        for body in bodies:
            del body['customer_id'], body['request_id']
        self.assertEqual(bodies[0], bodies[1])
        self.assertEqual(bodies[0]['retained'], [SEALED_KEY])

    def test_erasing_an_erased_customer_answers_no_dates_and_nothing_kept(self):
        self.seal(KEPT_MODEL)
        self.erased_body(self.holder)
        self.env.invalidate_all()
        self.assertEqual(self.holder.name, privacy_hooks.ERASED_NAME % self.holder.id)
        self.assertEqual(self.erased_body(self.holder, received_on=self.today.isoformat()), {
            'customer_id': self.holder.id, 'erased': False, 'request_id': None, 'items': [],
            'received_on': None, 'reply_due': None, 'retained': [],
        })
        self.assertEqual(len(self.log(self.holder)), 1)
