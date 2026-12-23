# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import timedelta
from uuid import uuid4

from psycopg2.errors import SerializationFailure

from odoo import SUPERUSER_ID, api, fields
from odoo.tests import TransactionCase, new_test_user, tagged

from .common import MANAGER_ROLE
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule


@tagged('post_install', '-at_install', 'liwan')
class TestOneLivePerCustomerAcrossTransactions(TransactionCase):
    """Real cursors, not the test cursor: two transactions whose snapshots both open before the first commits."""

    def setUp(self):
        super().setUp()
        self.assertTrue(self.env.cr.dbname.startswith('liwan_scratch_'), 'committed fixtures require a scratch database')
        self.company_id = self.env.ref('base.main_company').id
        self.context = {'allowed_company_ids': [self.company_id]}
        tag = uuid4().hex[:8]
        with self.registry.cursor() as cursor:
            env = api.Environment(cursor, SUPERUSER_ID, self.context)
            env['liwan.subscriptions.settings']._liwan_current()
            self.user_id = new_test_user(
                env, login=f'concurrency_{tag}', password=f'concurrency_{tag}_pass_123', name='Concurrency seller',
                groups='liwan_core.group_employee',
            ).id
            env['liwan.access.service']._liwan_replace_assignments(env['res.users'].browse(self.user_id), [{
                'role_id': env.ref(MANAGER_ROLE).id, 'company_id': self.company_id,
            }])
            self.template_id = env['product.template'].create({
                'name': f'Concurrency product {tag}', 'type': 'service', 'list_price': 10.0, 'default_code': f'CON-{tag}',
                'liwan_product': True,
            }).id
            self.partner_id = env['liwan.customers.service']._liwan_create({
                'name': f'Concurrency customer {tag}', 'is_company': True, 'email': f'{tag}@example.sa',
            }).id
        self.addCleanup(self.discard)

    def discard(self):
        with self.registry.cursor() as cursor:
            cursor.execute('SELECT id FROM liwan_subscription WHERE partner_id = %s', [self.partner_id])
            ids = tuple(row[0] for row in cursor.fetchall()) or (0,)
            for table in ('liwan_subscription_notice', 'liwan_subscription_log', 'liwan_subscription_line'):
                cursor.execute(f'DELETE FROM {table} WHERE subscription_id IN %s', [ids])
            cursor.execute('DELETE FROM liwan_subscription WHERE id IN %s', [ids])
            env = api.Environment(cursor, SUPERUSER_ID, self.context)
            env['res.partner'].browse(self.partner_id).unlink()
            env['product.template'].browse(self.template_id).unlink()
            env['liwan.access.service']._liwan_replace_assignments(env['res.users'].browse(self.user_id), [])
            env['res.users'].browse(self.user_id).unlink()

    def create(self, cursor):
        """The first create of the customer's subscription as the seller, on ``cursor``."""
        env = api.Environment(cursor, self.user_id, self.context)
        return env['liwan.subscription']._liwan_create_subscription({
            'customer_id': self.partner_id, 'lines': [{'product_id': self.template_id, 'quantity': 1}],
            'admin_name': 'Sara', 'admin_login': 'sara@rowad.example.sa',
            'founding_ends_on': fields.Date.today() + timedelta(days=10),
        })

    def live(self):
        with self.registry.cursor() as cursor:
            cursor.execute("SELECT count(*) FROM liwan_subscription WHERE partner_id = %s AND status <> 'ended'", [self.partner_id])
            return cursor.fetchone()[0]

    def test_the_second_create_of_a_snapshot_that_predates_the_first_commit_is_refused(self):
        with self.registry.cursor() as first, self.registry.cursor() as second:
            for cursor in (first, second):
                cursor.execute('SELECT count(*) FROM liwan_subscription')
            self.create(first)
            first.commit()
            with self.assertRaises(SerializationFailure):
                self.create(second)
            second.rollback()
        self.assertEqual(self.live(), 1)

    def test_the_retry_on_a_fresh_snapshot_sees_the_first_subscription_and_is_refused(self):
        with self.registry.cursor() as cursor:
            self.create(cursor)
        with self.registry.cursor() as cursor, self.assertRaises(LiwanAccessRule) as caught:
            self.create(cursor)
        self.assertEqual((caught.exception.status, caught.exception.details['reason']), (409, 'customer_has_live_subscription'))
        self.assertEqual(self.live(), 1)
