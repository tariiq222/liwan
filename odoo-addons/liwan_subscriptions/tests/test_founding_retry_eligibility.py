# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The source's current, read-only decision; it never grants a second founding job."""
from datetime import timedelta

from odoo import fields
from odoo.tests import tagged

from .common import SubscriptionEventsCase
from odoo.addons.liwan_api.tests.common import set_probe_feature

BASE = '/api/v1/integration/subscriptions'


@tagged('post_install', '-at_install', 'liwan')
class TestFoundingRetryEligibility(SubscriptionEventsCase):

    def failed(self):
        subscription = self.make()
        subscription._liwan_apply_delivery('failed', self.moment, reason='worker interrupted')
        return subscription

    def decision(self, subscription):
        return subscription._liwan_founding_retry_eligibility()

    def test_a_pending_retry_keeps_the_original_deadline_and_the_read_writes_nothing(self):
        subscription = self.failed()
        started = subscription.delivery_failed_at
        self.moment += timedelta(hours=1)
        subscription._liwan_apply_delivery('pending', self.moment)
        before = subscription.read()[0], self.events(subscription), subscription.log_ids.ids
        for _read in range(2):
            self.assertEqual(self.decision(subscription), {
                'allowed': True, 'reason': None, 'checked_at': self.moment,
                'retry_before': started + timedelta(hours=72),
            })
        self.assertEqual((subscription.read()[0], self.events(subscription), subscription.log_ids.ids), before)
        self.assertEqual(subscription.delivery_failed_at, started)

    def test_the_deadline_refuses_at_exactly_72_hours_before_the_timer_marks_refund_due(self):
        subscription = self.failed()
        self.moment += timedelta(hours=72) - timedelta(seconds=1)
        self.assertTrue(self.decision(subscription)['allowed'])
        self.moment += timedelta(seconds=1)
        self.assertEqual(self.decision(subscription)['reason'], 'delivery_failure_expired')
        self.assertFalse(subscription.refund_due_at)
        self.assertFalse(self.decision(subscription)['allowed'])

    def test_terminal_or_incompatible_states_and_missing_or_future_clocks_refuse(self):
        fresh = self.make()
        self.assertEqual(self.decision(fresh)['reason'], 'delivery_failure_not_recorded')
        failed = self.failed()
        failed._liwan_write({'refund_due_at': self.moment})
        self.assertEqual(self.decision(failed)['reason'], 'refund_due')
        failed._liwan_write({'refund_due_at': False, 'delivery_failed_at': self.moment + timedelta(seconds=1)})
        self.assertEqual(self.decision(failed)['reason'], 'delivery_failure_clock_invalid')
        failed._liwan_write({'delivery_failed_at': False})
        self.assertEqual(self.decision(failed)['reason'], 'delivery_failure_clock_invalid')
        ended = self.failed()
        ended._liwan_end('stop interrupted delivery')
        self.assertEqual(self.decision(ended)['reason'], 'subscription_not_founding')
        delivered = self.failed()
        self.moment += timedelta(seconds=1)
        delivered._liwan_apply_delivery('delivered', self.moment)
        self.assertEqual(self.decision(delivered)['reason'], 'already_delivered')

    def key(self, scopes=('subscriptions.read',), company=None):
        return self.env['liwan.integration.key'].with_company(company or self.company)._liwan_create_key({
            'name': 'Founding recovery reader', 'kind': 'secret', 'scopes': list(scopes),
        })

    def get(self, subscription, value=None):
        headers = {'Authorization': f'Bearer {value}'} if value else {}
        return self.url_open(f'{BASE}/{subscription.id}/founding-retry-eligibility', method='GET', headers=headers)

    def test_the_scoped_read_exposes_only_the_current_decision_and_no_session(self):
        subscription = self.failed()
        _key, value = self.key()
        response = self.get(subscription, value)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {
            'subscription_id': subscription.id, 'revision': subscription.revision, 'allowed': True, 'reason': None,
            'checked_at': '2027-01-10T09:00:00Z', 'retry_before': '2027-01-13T09:00:00Z',
        })
        self.assertEqual(response.headers['Cache-Control'], 'no-store')
        self.assertNotIn('Set-Cookie', response.headers)

    def test_key_scope_company_bound_key_and_closed_feature_share_the_refusal(self):
        subscription = self.failed()
        key, value = self.key()
        _wrong, wrong = self.key(('subscriptions.delivery.write',))
        other = self.env['res.company'].create({'name': 'Other founding company'})
        _foreign, foreign = self.key(company=other)
        bound, bound_value = self.key()
        self.env.cr.execute("UPDATE liwan_integration_key SET bound_model='liwan.subscription',bound_res_id=%s WHERE id=%s", (subscription.id, bound.id))
        bound.invalidate_recordset()
        baseline = self.get(subscription)
        self.assertEqual(baseline.status_code, 404)
        for candidate in ('liwan_sk_' + 'A' * 43, wrong, foreign, bound_value):
            response = self.get(subscription, candidate)
            self.assertEqual((response.status_code, response.content), (404, baseline.content))
        self.assertEqual(self.get(self.env['liwan.subscription'].browse(999999999), value).content, baseline.content)
        key.active = False
        self.assertEqual(self.get(subscription, value).content, baseline.content)
        _enabled, enabled = self.key()
        set_probe_feature(self, key='subscriptions.enabled', enabled=False)
        self.assertEqual(self.get(subscription, enabled).content, baseline.content)

    def test_delivery_key_receives_a_terminal_deadline_refusal_without_financial_access(self):
        subscription = self.make()
        self.today = subscription.founding_ends_on
        self.assertEqual(self.pay(subscription), 'applied')
        reported = fields.Datetime.now() - timedelta(minutes=2)
        subscription._liwan_apply_delivery('failed', reported, reason='worker interrupted')
        before = subscription.read()[0], self.events(subscription), subscription.log_ids.ids
        self.moment += timedelta(hours=72)
        _key, value = self.key(('subscriptions.delivery.write',))

        def deliver(at, **extra):
            return self.url_open(f'{BASE}/{subscription.id}/delivery', method='PUT', headers={
                'Authorization': f'Bearer {value}', 'Content-Type': 'application/json',
            }, json={'state': 'delivered', 'reported_at': at.strftime('%Y-%m-%dT%H:%M:%SZ'), **extra})

        # The caller timestamp predates the cutoff but is newer than its failed report.
        response = deliver(reported + timedelta(seconds=1), workspace_url='https://late.example.sa')
        self.assertEqual((response.status_code, response.json()), (200, {
            'applied': False, 'reason': 'delivery_deadline_reached',
        }), response.text)
        subscription.invalidate_recordset()
        self.assertEqual((subscription.read()[0], self.events(subscription), subscription.log_ids.ids), before)
        self.assertEqual(self.decision(subscription)['reason'], 'delivery_failure_expired')
        # Ordinary ordering refusals retain their original shape, even after the source deadline.
        stale = deliver(reported)
        self.assertEqual((stale.status_code, stale.json()), (200, {'applied': False}), stale.text)
        invalid = deliver(reported + timedelta(seconds=2), workspace_url='http://invalid.example.sa')
        self.assertEqual((invalid.status_code, invalid.json().get('field')), (422, 'workspace_url'), invalid.text)
        subscription.invalidate_recordset()
        self.assertEqual((subscription.read()[0], self.events(subscription), subscription.log_ids.ids), before)
