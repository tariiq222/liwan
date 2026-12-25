# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Two confirmations of one quotation on real cursors open one subscription, and a payment handed over after its end while the
hourly run works is told once."""
from datetime import timedelta
from uuid import uuid4

from psycopg2.errors import LockNotAvailable, SerializationFailure

from odoo import SUPERUSER_ID, Command, api, fields
from odoo.tests import TransactionCase, new_test_user, tagged
from odoo.tools import mute_logger

from .common import SALES_AGENT
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_subscriptions.tests.common import MANAGER_ROLE


@tagged('post_install', '-at_install', 'liwan')
class TestRacedConfirmation(TransactionCase):
    """Committed fixtures, cleaned up afterwards: a lock held by the test's own cursor would hide the race."""

    def setUp(self):
        super().setUp()
        self.assertTrue(self.env.cr.dbname.startswith('liwan_scratch_'), 'committed fixtures require a scratch database')
        self.company_id = self.env.ref('base.main_company').id
        self.context = {'allowed_company_ids': [self.company_id], 'mail_auto_subscribe_no_notify': True}
        tag = uuid4().hex[:8]
        with self.registry.cursor() as cursor:
            env = api.Environment(cursor, SUPERUSER_ID, self.context)
            user = new_test_user(
                env, login=f'deal_race_{tag}', password=f'deal_race_{tag}_pass_123', name='Race seller',
                groups='liwan_core.group_employee',
            )
            env['liwan.access.service']._liwan_replace_assignments(user, [
                {'role_id': env.ref(role).id, 'company_id': self.company_id} for role in (SALES_AGENT, MANAGER_ROLE)
            ])
            template = env['product.template'].create({
                'name': f'Race plan {tag}', 'type': 'service', 'list_price': 10.0, 'default_code': f'DEAL-{tag}',
                'liwan_product': True, 'taxes_id': [Command.clear()],
            })
            partner = env['liwan.customers.service']._liwan_create({'name': f'Race customer {tag}', 'is_company': True})
            order = env['sale.order'].create({
                'partner_id': partner.id, 'user_id': user.id, 'liwan_staff_document': True, 'require_signature': False,
                'require_payment': False, 'liwan_answer_mode': 'accept', 'liwan_subscription_cycle': 'monthly',
                'liwan_founding_ends_on': fields.Date.today() + timedelta(days=10), 'liwan_subscription_admin_name': 'Sara',
                'liwan_subscription_admin_login': 'sara@rowad.example.sa',
                'order_line': [Command.create({'product_id': template.product_variant_id.id, 'product_uom_qty': 2})],
            })
            order.action_quotation_sent()
            order._portal_ensure_token()
            self.ids = {'user': user.id, 'template': template.id, 'partner': partner.id, 'order': order.id}
        self.addCleanup(self.discard)
        # The committed tenant profile of the scratch database is not touched: the plan answers open for every cursor.
        self.patch(type(self.env['liwan.entitlement.service']), '_liwan_feature_write', lambda service, key: True)

    def discard(self):
        with self.registry.cursor() as cursor:
            env = api.Environment(cursor, SUPERUSER_ID, self.context)
            order = env['sale.order'].browse(self.ids['order'])
            subscriptions = tuple(env['liwan.subscription'].search([('partner_id', '=', self.ids['partner'])]).ids) or (0,)
            env.flush_all()
            cursor.execute('UPDATE sale_order SET liwan_subscription_id = NULL, state = %s WHERE id = %s', ['cancel', order.id])
            env['mail.message'].search([('model', '=', 'liwan.subscription'), ('res_id', 'in', subscriptions)]).unlink()
            for table in ('liwan_subscription_notice', 'liwan_subscription_log', 'liwan_subscription_line'):
                cursor.execute(f'DELETE FROM {table} WHERE subscription_id IN %s', [subscriptions])
            cursor.execute('DELETE FROM liwan_subscription WHERE id IN %s', [subscriptions])
            env.invalidate_all()
            order.unlink()
            env['res.partner'].browse(self.ids['partner']).unlink()
            env['product.template'].browse(self.ids['template']).unlink()
            user = env['res.users'].browse(self.ids['user'])
            env['liwan.access.service']._liwan_replace_assignments(user, [])
            user.unlink()

    def answer(self, cursor):
        """The customer's acceptance on ``cursor``, as the public route makes it."""
        env = api.Environment(cursor, SUPERUSER_ID, self.context)
        answers = env['liwan.sales.answer']
        order = env['sale.order'].browse(self.ids['order'])
        order = answers._liwan_open(order.id, order.access_token)
        answers._liwan_require_answerable(order, accepting=True)
        return answers._liwan_accept(order, None)

    def confirm(self, cursor):
        """The salesperson's confirmation on ``cursor``, as the staff route makes it."""
        env = api.Environment(cursor, self.ids['user'], self.context)
        return env['liwan.sales.service']._liwan_transition(self.ids['order'], 'confirm')

    def sent_with(self, confirms):
        """Commit the snapshot of the tenant's setting that the send took."""
        with self.registry.cursor() as cursor:
            env = api.Environment(cursor, SUPERUSER_ID, self.context)
            env['sale.order'].browse(self.ids['order']).liwan_acceptance_confirms = confirms

    def assert_conflict(self, operation, cursor):
        with self.assertRaises(LiwanAccessRule) as caught:
            operation(cursor)
        self.assertEqual((caught.exception.status, caught.exception.code), (409, 'conflict'))

    def assert_already_answered(self, cursor):
        with self.assertRaises(LiwanAccessRule) as caught:
            self.answer(cursor)
        self.assertEqual(caught.exception.code, 'already_answered')
        cursor.rollback()

    def assert_one_opened(self):
        with self.registry.cursor() as cursor:
            env = api.Environment(cursor, SUPERUSER_ID, self.context)
            opened = env['liwan.subscription'].search([('partner_id', '=', self.ids['partner'])])
            self.assertEqual(len(opened), 1)
            self.assertEqual(env['sale.order'].browse(self.ids['order']).liwan_subscription_id, opened)

    @mute_logger('odoo.sql_db')
    def test_a_raced_acceptance_is_a_conflict_or_a_retry_and_one_subscription_is_opened(self):
        self.sent_with(confirms=True)
        with self.registry.cursor() as winner, self.registry.cursor() as loser:
            stale = api.Environment(loser, SUPERUSER_ID, self.context)
            self.assertEqual(stale['sale.order'].browse(self.ids['order']).state, 'sent')
            self.assertEqual(self.answer(winner).state, 'sale')
            self.assert_conflict(self.answer, loser)
            self.assert_conflict(self.confirm, loser)
            winner.commit()
            # The loser read before the winner committed: the database refuses it and Odoo runs the request again.
            with self.assertRaises(SerializationFailure):
                self.answer(loser)
            loser.rollback()
            self.assert_already_answered(loser)
        self.assert_one_opened()

    @mute_logger('odoo.sql_db')
    def test_a_staff_confirm_that_loses_to_the_acceptance_opens_it_when_it_runs_again(self):
        self.sent_with(confirms=False)
        with self.registry.cursor() as customer, self.registry.cursor() as staff:
            order = self.answer(customer)
            self.assertEqual((order.state, order.liwan_answer, order.liwan_subscription_id.id), ('sent', 'accepted', False))
            self.assert_conflict(self.confirm, staff)
            customer.commit()
            with self.assertRaises(SerializationFailure):
                self.confirm(staff)
            staff.rollback()
            self.assertEqual(self.confirm(staff).state, 'sale')
            staff.commit()
            self.assert_already_answered(customer)
        self.assert_one_opened()

    @mute_logger('odoo.sql_db')
    def test_an_acceptance_that_loses_to_a_staff_confirm_is_refused_when_it_runs_again(self):
        self.sent_with(confirms=False)
        with self.registry.cursor() as staff, self.registry.cursor() as customer:
            self.assertEqual(self.confirm(staff).state, 'sale')
            self.assert_conflict(self.answer, customer)
            staff.commit()
            with self.assertRaises(SerializationFailure):
                self.answer(customer)
            customer.rollback()
            self.assert_already_answered(customer)
        self.assert_one_opened()

    # ---- a payment after the end, against the hourly run ----

    def ended_and_marked(self):
        """The id of a subscription that ended and whose late payment nobody was told of yet, committed. The money is not real:
        a posted payment cannot be removed from the database again, so the subscription only answers that it holds some."""
        self.sent_with(confirms=False)
        model = type(self.env['liwan.subscription'])
        none = self.env['liwan.subscription.charge']
        self.patch(model, '_liwan_held_payments', lambda record: (True, none))
        self.patch(model, '_liwan_mail_team', lambda record, *args: None)
        self.patch(type(self.env['ir.cron']), '_commit_progress', lambda cron, *args, **kwargs: float('inf'))
        feature_open = [True]
        self.patch(type(self.env['liwan.entitlement.service']), '_liwan_feature_write', lambda service, key: feature_open[0])
        with self.registry.cursor() as cursor:
            subscription = self.confirm(cursor).liwan_subscription_id
            subscription._liwan_end('the customer left')
            feature_open[0] = False
            subscription._liwan_receive_payment()
            feature_open[0] = True
            return subscription.id

    def hand_over(self, cursor, subscription_id):
        """What a captured payment does to its subscription, on ``cursor``."""
        subscription = api.Environment(cursor, SUPERUSER_ID, self.context)['liwan.subscription'].browse(subscription_id)
        subscription._liwan_lock()._liwan_receive_payment()

    def hourly(self, cursor):
        api.Environment(cursor, SUPERUSER_ID, self.context)['liwan.subscription']._liwan_run_timers()

    def told(self, subscription_id):
        with self.registry.cursor() as cursor:
            return api.Environment(cursor, SUPERUSER_ID, self.context)['liwan.subscription.notice'].search_count([
                ('subscription_id', '=', subscription_id), ('kind', '=', 'payment_on_ended'), ('audience', '=', 'team'),
            ])

    @mute_logger('odoo.sql_db')
    def test_the_hourly_run_passes_over_a_subscription_that_is_receiving_a_payment(self):
        subscription_id = self.ended_and_marked()
        self.assertEqual(self.told(subscription_id), 0)
        with self.registry.cursor() as payer, self.registry.cursor() as timers:
            self.hand_over(payer, subscription_id)
            self.hourly(timers)
            timers.commit()
            self.assertEqual(self.told(subscription_id), 0)
            payer.commit()
            self.hourly(timers)
            timers.commit()
        # Both arrivals were still to be told: the last one stands for them.
        self.assertEqual(self.told(subscription_id), 1)

    @mute_logger('odoo.sql_db')
    def test_a_payment_that_waits_for_the_hourly_run_is_handed_over_when_it_runs_again(self):
        subscription_id = self.ended_and_marked()
        with self.registry.cursor() as timers, self.registry.cursor() as payer:
            payer.execute("SET LOCAL lock_timeout = '200ms'")
            self.hourly(timers)
            with self.assertRaises(LockNotAvailable):
                self.hand_over(payer, subscription_id)
            payer.rollback()
            stale = api.Environment(payer, SUPERUSER_ID, self.context)['liwan.subscription'].browse(subscription_id)
            self.assertTrue(stale.refund_due_at)
            timers.commit()
            with self.assertRaises(SerializationFailure):
                self.hand_over(payer, subscription_id)
            payer.rollback()
            self.hand_over(payer, subscription_id)
            payer.commit()
        self.assertEqual(self.told(subscription_id), 2)
