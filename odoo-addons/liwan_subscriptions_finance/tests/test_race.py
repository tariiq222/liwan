# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import SUPERUSER_ID, api
from odoo.tests import tagged

from .race_common import CommittedSubscriptionCase


@tagged('post_install', '-at_install', 'liwan')
class TestTwoWorkersOneSubscription(CommittedSubscriptionCase):
    """Real cursors, not the test cursor: a worker that finds the subscription held by another transaction skips it."""

    def test_the_worker_that_loses_the_lock_skips_the_subscription_and_the_winner_works_alone(self):
        worked = []
        with self.registry.cursor() as holder, self.registry.cursor() as loser:
            holder.execute('SELECT id FROM liwan_subscription WHERE id = %s FOR NO KEY UPDATE', [self.subscription_id])
            env = api.Environment(loser, SUPERUSER_ID, self.context)
            subscription = env['liwan.subscription'].browse(self.subscription_id)
            self.assertFalse(subscription._liwan_try_lock())
            self.assertTrue(env['liwan.subscription']._liwan_run_locked(subscription, lambda item: worked.append(item.id)))
            self.assertEqual(worked, [])
            holder.rollback()
            self.assertTrue(subscription._liwan_try_lock())
            env['liwan.subscription']._liwan_run_locked(subscription, lambda item: worked.append(item.id))
        self.assertEqual(worked, [self.subscription_id])
