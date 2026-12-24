# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import timedelta
from uuid import uuid4

from psycopg2.errors import SerializationFailure

from odoo import SUPERUSER_ID, api, fields
from odoo.tests import TransactionCase, new_test_user, tagged

from .common import MANAGER_ROLE, billing_period, refusal_json
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule


class CommittedCustomerCase(TransactionCase):
    """A committed seller, product and customer for tests on real cursors, not the test cursor; all of it is removed at
    the end."""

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
            cursor.execute(
                'DELETE FROM liwan_subscription_charge_line WHERE charge_id IN '
                '(SELECT id FROM liwan_subscription_charge WHERE subscription_id IN %s)', [ids],
            )
            for table in (
                'liwan_subscription_notice', 'liwan_subscription_log', 'liwan_subscription_charge', 'liwan_subscription_line',
            ):
                cursor.execute(f'DELETE FROM {table} WHERE subscription_id IN %s', [ids])
            cursor.execute('DELETE FROM liwan_subscription WHERE id IN %s', [ids])
            env = api.Environment(cursor, SUPERUSER_ID, self.context)
            env['res.partner'].browse(self.partner_id).unlink()
            env['product.template'].browse(self.template_id).unlink()
            env['liwan.access.service']._liwan_replace_assignments(env['res.users'].browse(self.user_id), [])
            env['res.users'].browse(self.user_id).unlink()

    def create(self, cursor, founding_ends_on=None):
        """The first create of the customer's subscription as the seller, on ``cursor``."""
        env = api.Environment(cursor, self.user_id, self.context)
        return env['liwan.subscription']._liwan_create_subscription({
            'customer_id': self.partner_id, 'lines': [{'product_id': self.template_id, 'quantity': 1}],
            'admin_name': 'Sara', 'admin_login': 'sara@rowad.example.sa',
            'founding_ends_on': founding_ends_on or fields.Date.today() + timedelta(days=10),
        })


@tagged('post_install', '-at_install', 'liwan')
class TestOneLivePerCustomerAcrossTransactions(CommittedCustomerCase):
    """Two transactions whose snapshots both open before the first commits."""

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


@tagged('post_install', '-at_install', 'liwan')
class TestOneSettlementPerRequestAcrossTransactions(CommittedCustomerCase):
    """Two identical manual settlements whose snapshots both open before the first commits: Odoo replays the one that
    loses the row on a fresh snapshot, and there it is refused."""

    def setUp(self):
        super().setUp()
        self.today = fields.Date.today()
        case = self
        Subscription = type(self.env['liwan.subscription'])
        self.patch(Subscription, '_liwan_today', lambda model, company=None: case.today)
        self.patch(Subscription, '_liwan_invoicing_linked', lambda record: False)
        self.patch(Subscription, '_liwan_notify', lambda record, *args, **kwargs: False)
        with self.registry.cursor() as cursor:
            self.subscription_id = self.create(cursor, self.today).id

    def settle(self, cursor, mode, period):
        env = api.Environment(cursor, self.user_id, self.context)
        env['liwan.subscription'].browse(self.subscription_id)._liwan_manual_settle('cheque', mode, *period)

    def settled(self):
        """The settled periods, in order."""
        with self.registry.cursor() as cursor:
            cursor.execute(
                'SELECT period_start, period_end FROM liwan_subscription_charge '
                'WHERE subscription_id = %s AND settlement IS NOT NULL ORDER BY sequence',
                [self.subscription_id],
            )
            return cursor.fetchall()

    def race(self, mode, period):
        """Two identical requests on two cursors: the first commits, the second loses the row."""
        with self.registry.cursor() as first, self.registry.cursor() as second:
            for cursor in (first, second):
                cursor.execute('SELECT status FROM liwan_subscription WHERE id = %s', [self.subscription_id])
            self.settle(first, mode, period)
            first.commit()
            with self.assertRaises(SerializationFailure):
                self.settle(second, mode, period)
            second.rollback()

    def replay_details(self, mode, period):
        """The details of the 409 the replayed request answers."""
        with self.registry.cursor() as cursor, self.assertRaises(LiwanAccessRule) as caught:
            self.settle(cursor, mode, period)
        self.assertEqual((caught.exception.status, caught.exception.code), (409, 'conflict'))
        return caught.exception.details

    def test_two_identical_activations_settle_one_period_and_the_other_is_409(self):
        first = billing_period(self.today)
        self.race('activate', first)
        self.assertEqual(self.replay_details('activate', first), refusal_json('not_activatable', first, billing_period(self.today, 1)))
        self.assertEqual(self.settled(), [first])

    def test_two_identical_covers_settle_one_period_and_the_other_is_409(self):
        anchor = self.today
        first, second, third = (billing_period(anchor, index) for index in range(3))
        with self.registry.cursor() as cursor:
            self.settle(cursor, 'activate', first)
        # The last day of the second period: covered today, the third one is due at midnight.
        self.today = second[1]
        self.race('cover', second)
        self.assertEqual(self.replay_details('cover', second), refusal_json('nothing_due', second, third))
        self.today = third[0]
        self.assertEqual(self.replay_details('cover', second), refusal_json('period_changed', second, third))
        self.assertEqual(self.settled(), [first, second])

    def test_two_identical_covers_of_a_period_that_starts_today_settle_it_once(self):
        first, second = billing_period(self.today), billing_period(self.today, 1)
        with self.registry.cursor() as cursor:
            self.settle(cursor, 'activate', first)
        # The second period is over: the cover starts today, and the request after it names a day that has passed.
        self.today = second[1] + timedelta(days=1)
        lapsed, following = billing_period(self.today), billing_period(self.today, 1)
        self.race('cover', lapsed)
        self.assertEqual(self.replay_details('cover', lapsed), refusal_json('nothing_due', lapsed, following))
        self.today = following[0]
        self.assertEqual(self.replay_details('cover', lapsed), refusal_json('period_changed', lapsed, following))
        self.assertEqual(self.settled(), [first, lapsed])
