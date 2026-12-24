# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Two confirmations of one quotation on real cursors open one subscription."""
from datetime import timedelta
from uuid import uuid4

from psycopg2.errors import SerializationFailure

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
