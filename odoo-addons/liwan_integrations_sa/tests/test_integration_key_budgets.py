# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The per-minute counters of an integration key, one set per budget (spec 2027-01-01, section 9.4)."""
import importlib.util
from pathlib import Path

from odoo import fields
from odoo.tests import tagged
from odoo.tools.sql import index_exists

from .test_integration_keys_auth import IntegrationKeyCase
from odoo.addons.liwan_integrations_sa.models.constants import (
    BUDGET_READS,
    BUDGET_REQUESTS,
)
from odoo.addons.liwan_integrations_sa.models.integration_key_usage import (
    CLIENT_OVERFLOW,
    Budget,
    VisitorCount,
    charge_key,
    count_visitor,
    counter_transaction,
)

MIGRATION = Path(__file__).parents[1] / 'migrations' / '19.0.1.8.0' / 'pre-bucket-budget.py'
PREVIOUS = '19.0.1.7.0'
OLD_INDEX = 'liwan_integration_key_bucket_key_minute_client_unique'
VISITOR = '203.0.113.9'


def budget(name=BUDGET_REQUESTS, *, visitor_limit=5, key_limit=60, rows_max=50):
    return Budget(name, visitor_limit, key_limit, rows_max)


@tagged('post_install', '-at_install', 'liwan')
class TestIntegrationKeyBudgets(IntegrationKeyCase):

    def setUp(self):
        super().setUp()
        self.key, _value = self.make_publishable()
        self.now = fields.Datetime.now()

    def count(self, visitors, counted):
        """Count one request of each of ``visitors`` in turn in the budget ``counted``; the answers, in order."""
        with counter_transaction(self.env, self.key) as cr:
            return [count_visitor(cr, self.key, self.now, visitor, counted) for visitor in visitors]

    def rows(self):
        """``{(budget, client_ip): request_count}`` of the key's buckets; ``client_ip`` is False on the key's own."""
        buckets = self.env['liwan.integration.key.bucket'].search([('key_id', '=', self.key.id)])
        return {(bucket.budget, bucket.client_ip): bucket.request_count for bucket in buckets}

    def test_reads_and_requests_count_apart(self):
        self.assertEqual(self.count([VISITOR] * 3, budget(BUDGET_READS))[-1], VisitorCount(3, False))
        self.assertEqual(self.count([VISITOR], budget()), [VisitorCount(1, False)])
        self.assertEqual(self.rows(), {(BUDGET_READS, VISITOR): 3, (BUDGET_REQUESTS, VISITOR): 1})

    def test_a_visitor_count_stops_one_above_its_limit(self):
        counts = self.count([VISITOR] * 8, budget(visitor_limit=5))
        self.assertEqual([count.requests for count in counts], [1, 2, 3, 4, 5, 6, 6, 6])
        self.assertEqual(counts[-1], VisitorCount(6, False))
        self.assertEqual(self.rows(), {(BUDGET_REQUESTS, VISITOR): 6})

    def test_visitors_past_the_row_maximum_share_one_row(self):
        visitors = ['10.0.0.1', '10.0.0.2', '10.0.0.3', '10.0.0.1']
        self.assertEqual(self.count(visitors, budget(rows_max=2)), [
            VisitorCount(1, False), VisitorCount(1, False), VisitorCount(1, True), VisitorCount(2, False),
        ])
        self.assertEqual(self.rows(), {
            (BUDGET_REQUESTS, '10.0.0.1'): 2, (BUDGET_REQUESTS, '10.0.0.2'): 1, (BUDGET_REQUESTS, CLIENT_OVERFLOW): 1,
        })
        # The rows of one budget leave the row maximum of the other alone.
        self.assertEqual(self.count(['10.0.0.3'], budget(BUDGET_READS, rows_max=2)), [VisitorCount(1, False)])

    def test_the_shared_row_stops_one_above_the_key_limit(self):
        counts = self.count([f'10.0.0.{host}' for host in range(1, 8)], budget(visitor_limit=1, key_limit=3, rows_max=0))
        self.assertEqual(counts, [VisitorCount(requests, True) for requests in (1, 2, 3, 4, 4, 4, 4)])
        self.assertEqual(self.rows(), {(BUDGET_REQUESTS, CLIENT_OVERFLOW): 4})

    def test_the_key_read_budget_has_its_own_row(self):
        with counter_transaction(self.env, self.key) as cr:
            self.assertEqual(charge_key(cr, self.key, self.now, BUDGET_REQUESTS), 1)
            self.assertEqual([charge_key(cr, self.key, self.now, BUDGET_READS) for _ in range(2)], [1, 2])
        self.assertEqual(self.rows(), {(BUDGET_REQUESTS, False): 1, (BUDGET_READS, False): 2})

    def test_a_charge_waits_over_the_limit_of_its_budget(self):
        now = self.now.replace(second=20)
        self.key.rate_limit_per_minute = 1
        self.assertEqual([self.key._liwan_charge_request(now=now) for _ in range(2)], [0, 40])
        self.assertEqual([self.key._liwan_charge_request(BUDGET_READS, limit=2, now=now) for _ in range(3)], [0, 0, 40])

    def test_a_use_charges_the_key_and_counts_the_visitor_in_one_budget(self):
        now = self.now.replace(second=20)
        reads = budget(BUDGET_READS, key_limit=1)
        uses = [self.key._liwan_record_use(now, budget=reads, charge=True, client_ip=VISITOR) for _ in range(2)]
        self.assertEqual(uses, [(0, VisitorCount(1, False)), (40, VisitorCount(2, False))])
        self.assertEqual(self.rows(), {(BUDGET_READS, False): 2, (BUDGET_READS, VISITOR): 2})
        self.assertEqual(self.key._liwan_record_use(now, budget=reads, charge=False), (0, None), 'no client, no visitor')


@tagged('post_install', '-at_install', 'liwan')
class TestBucketBudgetMigration(IntegrationKeyCase):
    """The pre- script empties the one-budget buckets and drops their unique index."""

    def setUp(self):
        super().setUp()
        spec = importlib.util.spec_from_file_location('pre_bucket_budget', MIGRATION)
        self.migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.migration)
        key, _value = self.make_key()
        # The layout of 19.0.1.7.0: no budget column (its index goes with it) and one row per key, minute and client.
        self.env.cr.execute('ALTER TABLE liwan_integration_key_bucket DROP COLUMN budget')
        self.env.cr.execute(
            f"CREATE UNIQUE INDEX {OLD_INDEX} ON liwan_integration_key_bucket (key_id, minute, COALESCE(client_ip, ''))",
        )
        self.env.cr.execute(
            'INSERT INTO liwan_integration_key_bucket (key_id, company_id, minute, request_count) VALUES (%s, %s, %s, 1)',
            [key.id, key.company_id.id, fields.Datetime.now()],
        )

    def bucket_count(self):
        self.env.cr.execute('SELECT count(*) FROM liwan_integration_key_bucket')
        return self.env.cr.fetchone()[0]

    def test_the_migration_empties_the_buckets_and_drops_the_old_index(self):
        for run in ('first', 'second'):
            with self.subTest(run=run):
                self.migration.migrate(self.env.cr, PREVIOUS)
                self.assertEqual(self.bucket_count(), 0)
                self.assertFalse(index_exists(self.env.cr, OLD_INDEX))

    def test_a_fresh_install_runs_nothing(self):
        self.migration.migrate(self.env.cr, None)
        self.assertGreaterEqual(self.bucket_count(), 1)
        self.assertTrue(index_exists(self.env.cr, OLD_INDEX))
