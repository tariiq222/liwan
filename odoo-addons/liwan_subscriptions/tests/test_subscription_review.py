# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from psycopg2 import IntegrityError

from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import SUBSCRIPTIONS, LiwanSubscriptionsCase, billing_period
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_subscriptions.models import gate
from odoo.addons.liwan_subscriptions.models.periods import CYCLES, period_end
from odoo.addons.liwan_subscriptions.models.subscription_notice import (
    CUSTOMER_TEXTS,
    SELLER_EVENTS,
)
from odoo.addons.liwan_subscriptions.serializers.subscription import parse_filters


@tagged('post_install', '-at_install', 'liwan')
class TestManualSettlementAfterAVoid(LiwanSubscriptionsCase):
    """A voided invoice leaves its charge row; a manual settlement rebuilds it from today's state."""

    def voided(self, founding_in=0):
        subscription = self.make(founding_in=founding_in)
        self.bill(subscription, 9001)
        subscription._liwan_report_invoice_voided(9001)
        return subscription

    def test_void_then_a_cycle_change_then_a_manual_activation_bills_the_new_cycle(self):
        subscription = self.voided()
        subscription._liwan_change_cycle('yearly', {self.crm.id: 1200.0, self.desk.id: 480.0}, 'annual deal')
        subscription._liwan_manual_settle('cash', 'activate', *billing_period(subscription.founding_ends_on, months=12))
        charge = subscription.charge_ids
        self.assertEqual((subscription.status, subscription.cycle), ('active', 'yearly'))
        self.assertEqual(subscription.paid_until, period_end(subscription.founding_ends_on, 12, 0))
        self.assertEqual((len(charge), charge.sequence, charge.settlement, charge.period_end), (1, 0, 'manual', subscription.paid_until))
        self.assertEqual(sorted(charge.line_ids.mapped('unit_price')), [480.0, 1200.0])

    def test_void_then_a_founding_end_change_then_a_manual_activation_bills_from_the_new_day(self):
        subscription = self.make(founding_in=5)
        self.bill(subscription, 9002)
        subscription._liwan_report_invoice_voided(9002)
        subscription._liwan_set_founding_end(self.day(2), 'sooner')
        self.today = self.day(3)
        subscription._liwan_manual_settle('cash', 'activate', *billing_period(subscription.founding_ends_on))
        charge = subscription.charge_ids
        self.assertEqual((charge.period_start, charge.due_on), (self.day(-1), self.day(-1)))
        self.assertEqual(subscription.paid_until, period_end(self.day(-1), 1, 0))
        self.assertEqual(subscription.status, 'active')

    def test_void_then_a_line_edit_then_a_manual_activation_bills_the_new_lines(self):
        subscription = self.voided()
        subscription._liwan_set_lines([{'product_id': self.crm.id, 'quantity': 2, 'unit_price': 50.0}], 'smaller', expected_revision=subscription.revision, expected_lines=subscription._liwan_reviewed_lines())
        subscription._liwan_manual_settle('cash', 'activate', *billing_period(subscription.founding_ends_on))
        charge = subscription.charge_ids
        self.assertEqual([(line.product_id, line.quantity, line.unit_price) for line in charge.line_ids], [(self.crm.product_variant_id, 2, 50.0)])
        self.assertEqual(subscription.status, 'active')

    def test_a_charge_whose_period_is_not_the_expected_one_is_a_mismatch(self):
        subscription = self.make(founding_in=0)
        charge = self.bill(subscription, 9003)
        self.env.cr.execute('UPDATE liwan_subscription_charge SET period_end = period_end + 1 WHERE id = %s', (charge.id,))
        charge.invalidate_recordset()
        self.assertEqual(subscription._liwan_report_invoice_paid(9003), 'mismatch')
        self.assertEqual((subscription.status, subscription.paid_until), ('founding', False))


@tagged('post_install', '-at_install', 'liwan')
class TestBrokenPeriodDoesNotStopTheRest(LiwanSubscriptionsCase):

    def broken(self):
        subscription = self.active()
        self.env.cr.execute('UPDATE liwan_subscription SET paid_until = paid_until - 3 WHERE id = %s', (subscription.id,))
        subscription.invalidate_recordset()
        self.today = subscription.paid_until + timedelta(days=1)
        return subscription

    def test_the_company_wide_list_skips_and_tells_the_seller_once_a_day(self):
        broken = self.broken()
        fine = self.make(founding_in=0)
        Subscription = self.env['liwan.subscription']
        due = Subscription._liwan_billing_subscriptions()._liwan_due_charges(self.today)
        ids = [item['subscription'].id for item in due]
        self.assertIn(fine.id, ids)
        self.assertNotIn(broken.id, ids)
        Subscription._liwan_billing_subscriptions()._liwan_due_charges(self.today)
        notices = self.env['liwan.subscription.notice'].search([('subscription_id', '=', broken.id), ('kind', '=', 'period_mismatch')])
        self.assertEqual(len(notices), 1)
        self.assertEqual(len(broken.log_ids.filtered(lambda row: row.kind == 'alert')), 1)

    def test_the_timers_alert_and_the_hourly_run_goes_on(self):
        broken = self.broken()
        fine = self.make(founding_in=0)
        self.patch(type(self.env['ir.cron']), '_commit_progress', lambda cron, *args, **kwargs: float('inf'))
        self.assertEqual(broken._liwan_timer_decision(self.today), 'period_mismatch')
        with mute_logger('odoo.addons.liwan_subscriptions.models.subscription_timers'):
            self.env['liwan.subscription']._liwan_run_timers()
        self.assertTrue(fine.grace_ends_on)
        self.assertEqual(broken.status, 'active')
        self.assertTrue(self.env['liwan.subscription.notice'].search([('subscription_id', '=', broken.id), ('kind', '=', 'period_mismatch')]))

    def test_an_empty_recordset_has_nothing_due_and_the_explicit_list_has_everything(self):
        subscription = self.make(founding_in=0)
        Subscription = self.env['liwan.subscription']
        self.assertEqual(Subscription._liwan_due_charges(self.today), [])
        self.assertIn(subscription, Subscription._liwan_billing_subscriptions())
        ended = self.make(founding_in=0)
        ended._liwan_end('x')
        self.assertNotIn(ended, Subscription._liwan_billing_subscriptions())


@tagged('post_install', '-at_install', 'liwan')
class TestSellerNotices(LiwanSubscriptionsCase):

    def alerts(self, subscription):
        return subscription.log_ids.filtered(lambda row: row.kind == 'alert')

    def test_there_is_one_event_wording_for_every_notice_a_seller_can_get(self):
        self.assertEqual(len(SELLER_EVENTS), 21)
        self.assertTrue(set(CUSTOMER_TEXTS) <= set(SELLER_EVENTS))
        self.assertEqual(len(CYCLES), 3)

    def test_void_after_settlement_unknown_payment_and_refund_ignored_leave_a_log_row_once(self):
        settled = self.make(founding_in=0)
        charge = self.bill(settled, 9101)
        settled._liwan_report_invoice_paid(9101)
        settled._liwan_report_invoice_voided(9101)
        settled._liwan_report_invoice_voided(9101)
        self.assertEqual(len(self.alerts(settled)), 1)
        self.assertIn('voided after', self.alerts(settled).detail)
        self.assertEqual(charge.settlement, 'paid')
        voided = self.make(founding_in=0)
        self.bill(voided, 9102)
        voided._liwan_report_invoice_voided(9102)
        for _ in range(2):
            self.assertEqual(voided._liwan_report_invoice_paid(9102), 'unknown')
        self.assertEqual(len(self.alerts(voided)), 1)
        unpaid = self.make(founding_in=0)
        self.bill(unpaid, 9103)
        for _ in range(2):
            self.assertEqual(unpaid._liwan_report_invoice_refunded(9103), 'unknown')
        self.assertEqual(len(self.alerts(unpaid)), 1)

    def test_await_invoice_leaves_one_log_row_a_day(self):
        self.patch(type(self.env['liwan.subscription']), '_liwan_invoicing_linked', lambda record: True)
        subscription = self.make(founding_in=0)
        for _ in range(2):
            subscription._liwan_settle_timers()
        self.assertEqual(len(self.alerts(subscription)), 1)
        self.today += timedelta(days=1)
        subscription._liwan_settle_timers()
        self.assertEqual(len(self.alerts(subscription)), 2)

    def test_the_bell_row_carries_the_event_and_the_subscription(self):
        subscription = self.make(founding_in=0)
        subscription._liwan_alert('await_invoice', self.today, detail='x')
        page = self.env['liwan.notify.service'].with_user(self.manager)._liwan_list(20)
        rows = [row for row in page['items'] if row['kind'] == 'subscriptions.notice']
        self.assertEqual([(row['event'], row['subscription_id'], row['title']) for row in rows], [('await_invoice', subscription.id, subscription.reference)])


@tagged('post_install', '-at_install', 'liwan')
class TestEndedMailAfterAClosedDoor(LiwanSubscriptionsCase):

    def setUp(self):
        super().setUp()
        self.patch(type(self.env['ir.cron']), '_commit_progress', lambda cron, *args, **kwargs: float('inf'))

    def test_the_customers_ended_mail_goes_out_when_the_door_opens_again(self):
        self.outward = False
        subscription = self.make()
        subscription._liwan_end('over')
        self.assertEqual(self.mails, [])
        self.outward = True
        self.env['liwan.subscription']._liwan_run_timers()
        self.assertEqual(len(self.mails), 1)
        self.env['liwan.subscription']._liwan_run_timers()
        self.assertEqual(len(self.mails), 1)

    def test_a_failing_ended_mail_does_not_stop_the_others_or_the_timers(self):
        self.outward = False
        broken = self.make()
        broken._liwan_end('over')
        fine = self.make()
        fine._liwan_end('over')
        overdue = self.make(founding_in=0)
        self.outward = True
        original = type(self.env['liwan.mail.send'])._liwan_send

        def send(model, record_model, res_id, *args, **kwargs):
            if res_id == broken.id:
                message = 'smtp down'
                raise RuntimeError(message)
            return original(model, record_model, res_id, *args, **kwargs)

        self.patch(type(self.env['liwan.mail.send']), '_liwan_send', send)
        with mute_logger('odoo.addons.liwan_subscriptions.models.subscription_timers'):
            self.env['liwan.subscription']._liwan_run_timers()
        mailed = [mail['res_id'] for mail in self.mails]
        self.assertIn(fine.id, mailed)
        self.assertNotIn(broken.id, mailed)
        self.assertTrue(overdue.grace_ends_on)

    def test_an_end_older_than_three_days_is_not_mailed_late(self):
        self.outward = False
        subscription = self.make()
        subscription._liwan_end('over')
        self.outward = True
        self.today = subscription.ended_on + timedelta(days=4)
        self.env['liwan.subscription']._liwan_run_timers()
        self.assertEqual(self.mails, [])


@tagged('post_install', '-at_install', 'liwan')
class TestWire(LiwanSubscriptionsCase):

    def test_a_charge_has_no_kind_and_the_detail_carries_the_servers_day(self):
        subscription = self.make(founding_in=0)
        self.bill(subscription, 9201)
        body = self.call(self.reader, 'GET', f'{SUBSCRIPTIONS}/{subscription.id}')
        self.assertNotIn('kind', body['charges'][0])
        self.assertEqual(body['today'], self.today.isoformat())

    def test_a_line_without_a_code_dumps_none(self):
        subscription = self.make()
        self.env.cr.execute('UPDATE product_product SET default_code = NULL WHERE id = %s', (self.crm.product_variant_id.id,))
        self.env.invalidate_all()
        body = self.call(self.reader, 'GET', f'{SUBSCRIPTIONS}/{subscription.id}')
        self.assertIn(None, [line['product_code'] for line in body['lines']])

    def test_the_customer_filter_reads_decimal_digits_only(self):
        self.assertEqual(parse_filters({'customer_id': '12'}), [('partner_id', '=', 12)])
        self.assertEqual(parse_filters({'customer_id': '٣'}), [('partner_id', '=', 3)])
        for bad in ('²', '1.5', '-1', '0', ''):
            with self.assertRaises(ApiError):
                parse_filters({'customer_id': bad})

    def test_usage_is_a_non_negative_number(self):
        line = self.make().line_ids[:1]
        with gate.opened('liwan.subscription.line'):
            line.write({'usage_used': 12.5, 'usage_limit': 100.0})
        self.assertEqual((line.usage_used, line.usage_limit), (12.5, 100.0))
        for name in ('usage_used', 'usage_limit'):
            with self.subTest(field=name), mute_logger('odoo.sql_db'), self.assertRaises(IntegrityError), \
                    self.env.cr.savepoint(), gate.opened('liwan.subscription.line'):
                line.write({name: -1.0})
                line.flush_recordset()


@tagged('post_install', '-at_install', 'liwan')
class TestNonSaasMode(LiwanSubscriptionsCase):
    """R8: the application works in the sovereign (non-SaaS) mode with its feature enabled."""

    def test_the_routes_work_in_non_saas(self):
        profile = self.env.ref('liwan_platform.tenant_profile')
        self.env.cr.execute(
            'UPDATE liwan_tenant_profile SET commercial_mode = %s, entitlement_source = %s, valid_until = NULL WHERE id = %s',
            ['non_saas', 'local_policy', profile.id],
        )
        profile.invalidate_recordset()
        body = {
            'customer_id': self.new_party().id, 'lines': [{'product_id': self.crm.id, 'quantity': 1}],
            'admin_name': 'A', 'admin_login': 'a@x.sa', 'founding_ends_on': self.day(10).isoformat(),
        }
        created = self.call(self.manager, 'POST', SUBSCRIPTIONS, body)
        self.assertEqual(created['status'], 'founding')
        listed = self.call(self.reader, 'GET', SUBSCRIPTIONS)
        self.assertIn(created['id'], [row['id'] for row in listed['items']])
        self.assertEqual(self.call(self.reader, 'GET', f'{SUBSCRIPTIONS}/settings')['grace_days'], 7)
