# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Race two deliveries, and a delivery against a confirmation, of one customer in block mode across database transactions."""
from contextlib import contextmanager
from unittest.mock import patch
from uuid import uuid4

from psycopg2.errors import SerializationFailure

from odoo import SUPERUSER_ID, Command, api
from odoo.models import Model
from odoo.tests import TransactionCase, tagged
from odoo.tools import mute_logger

from odoo.addons.liwan_core.models.access_service import LiwanAccessRule


@tagged('post_install', '-at_install', 'liwan')
class TestDeliveryHoldRaces(TransactionCase):

    def setUp(self):
        super().setUp()
        # The features of the scratch tenant stay as they are: no committed profile to restore.
        self.startPatcher(patch.object(self.registry['sale.order'], '_liwan_credit_bridge_active', lambda order: True))

    def _env(self, cursor):
        return api.Environment(cursor, SUPERUSER_ID, {'allowed_company_ids': self.env.ref('base.main_company').ids})

    @contextmanager
    def fixtures(self):
        """Two confirmed orders and a draft of one customer, 100 each, limit 50; a confirmed order owes once it is delivered."""
        self.assertTrue(self.env.cr.dbname.startswith('liwan_scratch_'), 'committed fixtures require a scratch database')
        tag = uuid4().hex[:8]
        with self.registry.cursor() as cursor:
            env = self._env(cursor)
            company = env.company
            settings = env['liwan.finance.settings']._liwan_ensure(company)
            previous = company.account_use_credit_limit, settings.credit_limit_block
            company.account_use_credit_limit = False
            partner = env['res.partner'].create({'name': f'Delivery race {tag}', 'liwan_party': True})
            partner.credit_limit = 50.0
            on_delivery, on_order = env['product.product'].create([
                {'name': f'Delivery race {policy} {tag}', 'type': 'service', 'invoice_policy': policy, 'list_price': 100.0,
                 'taxes_id': [Command.clear()]}
                for policy in ('delivery', 'order')
            ])
            orders = env['sale.order'].with_context(mail_auto_subscribe_no_notify=True).create([
                {'partner_id': partner.id, 'company_id': company.id, 'liwan_staff_document': True,
                 'order_line': [Command.create({'product_id': product.id, 'product_uom_qty': 1, 'price_unit': price})]}
                for product, price in ((on_delivery, 100.0), (on_delivery, 100.0), (on_order, 40.0))
            ])
            orders[:2].action_confirm()
            company.account_use_credit_limit = True
            settings.credit_limit_block = True
            ids = {'orders': orders.ids, 'partner': partner.id, 'products': (on_delivery | on_order).ids}
            cursor.commit()
        try:
            yield ids['orders']
        finally:
            with self.registry.cursor() as cursor:
                env = self._env(cursor)
                env.company.account_use_credit_limit = previous[0]
                env['liwan.finance.settings']._liwan_ensure(env.company).credit_limit_block = previous[1]
                orders = env['sale.order'].browse(ids['orders'])
                orders.filtered(lambda order: order.state == 'sale')._action_cancel()
                Model.unlink(orders)
                env['product.product'].browse(ids['products']).product_tmpl_id.unlink()
                env['res.partner'].browse(ids['partner']).unlink()
                cursor.commit()

    def _deliver(self, cursor, order_id):
        """What validating the delivery does for the credit check: ask for the hold, then count the goods as delivered."""
        order = self._env(cursor)['sale.order'].browse(order_id)
        order._liwan_delivery_hold()
        order.order_line.qty_delivered = 1.0
        order.env.flush_all()

    def _confirm(self, cursor, order_id):
        self._env(cursor)['sale.order'].browse(order_id).action_confirm()

    def _race(self, winner, loser):
        """``loser`` is busy while ``winner`` is in flight and fails serialization once it committed, so that Odoo retries it."""
        with self.registry.cursor() as first, self.registry.cursor() as second:
            winner(first)
            with self.assertRaises(LiwanAccessRule) as busy, mute_logger('odoo.sql_db'):
                loser(second)
            self.assertEqual((busy.exception.status, busy.exception.code), (409, 'conflict'))
            second.rollback()
            second.execute('SELECT 1')  # Fix the snapshot before the winner commits.
            first.commit()
            with self.assertRaises(SerializationFailure), mute_logger('odoo.sql_db'):
                loser(second)
            second.rollback()

    def _assert_retry_held(self, operation, code):
        with self.registry.cursor() as retry:
            with self.assertRaises(LiwanAccessRule) as refusal:
                operation(retry)
            self.assertEqual((refusal.exception.status, refusal.exception.code), (422, code))
            retry.rollback()

    def test_two_deliveries_of_one_customer_never_both_pass_the_limit(self):
        with self.fixtures() as (one, other, _draft):
            self._race(lambda cr: self._deliver(cr, one), lambda cr: self._deliver(cr, other))
            self._assert_retry_held(lambda cr: self._deliver(cr, other), 'credit_limit_hold')

    def test_a_confirmation_racing_a_delivery_is_judged_after_it(self):
        with self.fixtures() as (one, _other, draft):
            self._race(lambda cr: self._deliver(cr, one), lambda cr: self._confirm(cr, draft))
            self._assert_retry_held(lambda cr: self._confirm(cr, draft), 'credit_limit_exceeded')

    def test_a_delivery_racing_a_confirmation_is_judged_after_it(self):
        with self.fixtures() as (one, _other, draft):
            self._race(lambda cr: self._confirm(cr, draft), lambda cr: self._deliver(cr, one))
            with self.registry.cursor() as retry:
                self._deliver(retry, one)  # The confirmed 40 is under the limit of 50.
                retry.rollback()
