# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Whole-line writes compare the employee's review under the subscription lock."""
from odoo.tests import tagged

from .common import SUBSCRIPTIONS, SubscriptionEventsCase
from odoo.addons.liwan_subscriptions.models import gate
from odoo.addons.liwan_subscriptions.serializers.subscription import dump_subscription


@tagged('post_install', '-at_install', 'liwan')
class TestSubscriptionAtomicLines(SubscriptionEventsCase):

    def setUp(self):
        super().setUp()
        self.subscription = self.make()
        self.url = f'{SUBSCRIPTIONS}/{self.subscription.id}/lines'

    def review(self):
        detail = dump_subscription(self.subscription)
        return {
            'expected_revision': detail['revision'],
            'expected_lines': [
                {**{key: line[key] for key in ('id', 'product_id', 'quantity', 'unit_price', 'free_until')},
                 'options': line.get('options')}
                for line in detail['lines']
            ],
        }

    def request(self, review, expect=409):
        return self.call(self.manager, 'PUT', self.url, {
            **review, 'reason': 'reviewed proposal', 'lines': self.default_lines(),
        }, expect=expect)

    def test_price_only_competing_save_is_conflict_before_timers(self):
        reviewed = self.review()
        line = self.subscription.line_ids.sorted('id')[0]
        with gate.opened('liwan.subscription.line'):
            line.write({'unit_price': line.unit_price + 0.01})
        self.assertEqual(self.subscription.revision, reviewed['expected_revision'])
        before = dump_subscription(self.subscription)
        timers = []
        self.patch(type(self.subscription), '_liwan_settle_timers', lambda record: timers.append(record.id))
        refusal = self.request(reviewed)
        self.assertEqual((refusal['code'], refusal['details']['reason']), ('conflict', 'revision_changed'))
        self.subscription.invalidate_recordset()
        self.assertEqual(dump_subscription(self.subscription), before)
        self.assertEqual(timers, [], 'a stale proposal must be refused before timer side effects')

    def test_replaced_line_identity_is_not_the_same_review(self):
        reviewed = self.review()
        line = self.subscription.line_ids.sorted('id')[0]
        with gate.opened('liwan.subscription.line'):
            values = {key: line[key] for key in ('subscription_id', 'product_id', 'quantity', 'unit_price', 'free_until', 'options')}
            values.update(subscription_id=self.subscription.id, product_id=line.product_id.id)
            line.unlink()
            self.env['liwan.subscription.line'].create(values)
        refusal = self.request(reviewed)
        self.assertEqual((refusal['code'], refusal['details']['reason']), ('conflict', 'revision_changed'))

    def test_current_review_accepts_fractional_prices_and_null_options(self):
        with gate.opened('liwan.subscription.line'):
            self.subscription.line_ids.sorted('id')[0].write({'unit_price': 12.34567})
        self.request(self.review(), expect=200)

    def test_a_request_cannot_omit_its_review(self):
        refusal = self.request({}, expect=422)
        self.assertEqual(refusal['code'], 'invalid')
