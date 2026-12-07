# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Two down payments decided on one snapshot never pass the order total: the billing lock writes the order's guard row."""
from uuid import uuid4

from psycopg2.errors import SerializationFailure

from odoo import SUPERUSER_ID, Command, api
from odoo.exceptions import ConcurrencyError
from odoo.models import Model
from odoo.tests import TransactionCase, tagged
from odoo.tools import mute_logger

from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

SHARE = {'method': 'percent', 'percent': 60}


@tagged('post_install', '-at_install', 'liwan')
class TestInvoiceConcurrency(TransactionCase):

    def _env(self, cursor, company_id):
        return api.Environment(cursor, SUPERUSER_ID, {'allowed_company_ids': [company_id]})

    def _fixture(self, with_guard):
        self.assertTrue(self.env.cr.dbname.startswith('liwan_scratch_'), 'A committed fixture needs a scratch database')
        tag = uuid4().hex[:8]
        company_id = self.env.ref('base.main_company').id
        with self.registry.cursor() as setup:
            env = self._env(setup, company_id)
            settings = env['liwan.sales.settings']._liwan_current()
            fixture = {'company': company_id, 'down_payment': settings.invoice_down_payment}
            settings.invoice_down_payment = 'allow'
            partner = env['res.partner'].create({'name': f'Billing race {tag}', 'liwan_party': True})
            product = env['product.product'].create({
                'name': f'Billing race {tag}', 'type': 'service', 'list_price': 100.0, 'taxes_id': [Command.clear()],
            })
            order = env['sale.order'].with_context(mail_auto_subscribe_no_notify=True).create({
                'partner_id': partner.id, 'company_id': company_id, 'liwan_staff_document': True,
                'order_line': [Command.create({'product_id': product.id, 'product_uom_qty': 2, 'price_unit': 100.0})],
            })
            env['liwan.sales.service']._liwan_move(order, 'confirm')
            if with_guard:
                env['liwan.sales.billing.guard']._liwan_touch(order)
            fixture.update(order=order.id, partner=partner.id, product=product.id, total=order.amount_total)
            setup.commit()
        return fixture

    def _cleanup(self, fixture):
        with self.registry.cursor() as cleanup:
            env = self._env(cleanup, fixture['company'])
            order = env['sale.order'].browse(fixture['order'])
            moves = order.invoice_ids
            Model.unlink(env['liwan.finance.audit.event'].search([('res_model', '=', 'account.move'), ('res_id', 'in', moves.ids)]))
            order._action_cancel()
            moves.with_context(force_delete=True).unlink()
            order.unlink()
            env['product.product'].browse(fixture['product']).product_tmpl_id.unlink()
            env['res.partner'].browse(fixture['partner']).unlink()
            env['liwan.sales.settings']._liwan_current().invoice_down_payment = fixture['down_payment']
            cleanup.commit()

    def _invoice(self, cursor, fixture):
        return self._env(cursor, fixture['company'])['liwan.sales.service']._liwan_invoice(fixture['order'], dict(SHARE))

    def _assert_the_room_is_never_passed(self, with_guard, stale_error):
        fixture = self._fixture(with_guard)
        try:
            with self.registry.cursor() as stale:
                stale.execute('SELECT 1')  # Fix the snapshot before the first down payment commits.
                with self.registry.cursor() as first:
                    self._invoice(first, fixture)
                    first.commit()
                with self.assertRaises(stale_error), mute_logger('odoo.sql_db'):
                    self._invoice(stale, fixture)
                stale.rollback()
            with self.registry.cursor() as retry:
                with self.assertRaises(LiwanAccessRule) as refusal:
                    self._invoice(retry, fixture)
                error = refusal.exception
                self.assertEqual((error.status, error.code, error.field), (422, 'invalid', 'percent'))
                self.assertAlmostEqual(error.details['max_amount'], fixture['total'] * 0.4)
                retry.rollback()
            with self.registry.cursor() as check:
                figures = self._env(check, fixture['company'])['sale.order'].browse(fixture['order'])._liwan_invoice_figures()
                self.assertAlmostEqual(figures['drafted'], fixture['total'] * 0.6)
                self.assertLessEqual(figures['drafted'] + figures['invoiced'], fixture['total'])
        finally:
            self._cleanup(fixture)

    def test_a_stale_down_payment_fails_serialization_on_the_guard_row(self):
        self._assert_the_room_is_never_passed(with_guard=True, stale_error=SerializationFailure)

    def test_a_stale_down_payment_meets_the_guard_row_the_first_one_created(self):
        self._assert_the_room_is_never_passed(with_guard=False, stale_error=ConcurrencyError)
