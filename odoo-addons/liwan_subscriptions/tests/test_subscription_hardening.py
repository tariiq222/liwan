# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo import Command
from odoo.tests import new_test_user, tagged

from .common import SUBSCRIPTIONS, LiwanSubscriptionsCase, billing_period
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_subscriptions.serializers.parsing import (
    parse_create,
    parse_cycle,
    parse_edit,
)


@tagged('post_install', '-at_install', 'liwan')
class TestLogKeepsNoPersonalValues(LiwanSubscriptionsCase):

    def test_an_erase_leaves_no_old_administrator_value_in_the_log(self):
        subscription = self.make()
        subscription._liwan_edit({'admin_name': 'Mona Secret', 'admin_login': 'mona.secret@rowad.example.sa'}, 'handover')
        subscription._liwan_edit({'admin_name': 'Third Person'}, 'handover again')
        self.assertTrue(subscription.log_ids.filtered(lambda row: row.kind == 'edit'))
        subscription._liwan_end('over')
        self.env['liwan.customers.privacy.hooks']._liwan_subject_erase(subscription.partner_id)
        text = ' '.join(f'{row.detail or ""} {row.reason or ""}' for row in subscription.log_ids)
        for personal in ('Sara', 'sara@rowad.example.sa', 'Mona Secret', 'mona.secret', 'Third Person'):
            self.assertNotIn(personal, text)
        self.assertIn('admin_name changed', text)

    def test_a_reference_edit_still_records_its_values(self):
        subscription = self.make()
        subscription._liwan_edit({'external_ref': 'EXT-1'}, 'tag')
        self.assertIn('EXT-1', subscription.log_ids.filtered(lambda row: row.kind == 'edit').detail)


@tagged('post_install', '-at_install', 'liwan')
class TestCompanyFences(LiwanSubscriptionsCase):

    def test_a_customer_of_another_company_is_refused_at_every_path(self):
        other = self.env['res.company'].create({'name': 'Fence company'})
        stranger = self.env['res.partner'].create({
            'name': 'Stranger', 'is_company': True, 'liwan_party': True, 'company_id': other.id,
        })
        self.refused(
            lambda: self.env['liwan.subscription'].create({
                'company_id': self.company.id, 'partner_id': stranger.id, 'currency_id': self.company.currency_id.id,
                'admin_name': 'X', 'admin_login': 'x@x.sa', 'cycle': 'monthly', 'founding_ends_on': self.day(5),
            }),
            422, 'invalid', field='customer_id',
        )

    def test_a_customer_of_the_company_or_an_ancestor_is_accepted(self):
        branch = self.env['res.company'].create({'name': 'Fence branch', 'parent_id': self.company.id})
        parent_party = self.env['res.partner'].create({
            'name': 'Parent party', 'is_company': True, 'liwan_party': True, 'company_id': self.company.id,
        })
        subscription = self.env['liwan.subscription'].create({
            'company_id': branch.id, 'partner_id': parent_party.id, 'currency_id': branch.currency_id.id,
            'admin_name': 'X', 'admin_login': 'x@x.sa', 'cycle': 'monthly', 'founding_ends_on': self.day(5),
        })
        self.assertTrue(subscription)

    def test_the_salesperson_belongs_to_the_company_and_reads_subscriptions(self):
        self.refused(lambda: self.make(user_id=self.outsider.id), 422, 'invalid', field='user_id')
        other = self.env['res.company'].create({'name': 'Seller company'})
        foreign = new_test_user(
            self.env, login='subscriptions_foreign', name='Foreign', groups='liwan_core.group_employee',
            company_id=other.id, company_ids=[Command.set([other.id])],
        )
        self.refused(lambda: self.make(user_id=foreign.id), 422, 'invalid', field='user_id')
        subscription = self.make(user_id=self.reader.id)
        self.assertEqual(subscription.user_id, self.reader)
        self.refused(lambda: subscription._liwan_edit({'user_id': self.outsider.id}, 'x'), 422, 'invalid', field='user_id')
        self.refused(lambda: subscription._liwan_edit({'user_id': foreign.id}, 'x'), 422, 'invalid', field='user_id')
        self.assertEqual(subscription.user_id, self.reader)


@tagged('post_install', '-at_install', 'liwan')
class TestParsers(LiwanSubscriptionsCase):

    def body(self, **extra):
        return {
            'customer_id': 1, 'lines': [{'product_id': 1, 'quantity': 1}], 'admin_name': 'A', 'admin_login': 'a@x.sa', **extra,
        }

    def refused_parse(self, call, field):
        with self.assertRaises(ApiError) as caught:
            call()
        self.assertEqual((caught.exception.status, caught.exception.code, caught.exception.field), (422, 'invalid', field))

    def test_the_cycle_is_one_of_the_three_at_the_parser(self):
        self.assertEqual(parse_create(self.body(cycle='quarterly'))['cycle'], 'quarterly')
        for bad in ('weekly', 'Monthly', 5, '', []):
            self.refused_parse(lambda bad=bad: parse_create(self.body(cycle=bad)), 'cycle')
            self.refused_parse(lambda bad=bad: parse_cycle({'reason': 'r', 'cycle': bad, 'prices': []}), 'cycle')
        self.assertEqual(parse_cycle({'reason': 'r', 'cycle': 'yearly', 'prices': []})[0], 'yearly')

    def test_edit_validates_the_customer_id_like_create(self):
        for bad in (0, -1, '5', True, None, 1.5):
            self.refused_parse(lambda bad=bad: parse_edit({'reason': 'r', 'customer_id': bad}), 'customer_id')
            self.refused_parse(lambda bad=bad: parse_create(self.body(customer_id=bad)), 'customer_id')
        self.assertEqual(parse_edit({'reason': 'r', 'customer_id': 7})[0], {'customer_id': 7})

    def test_the_edit_route_refuses_a_bad_customer_id_with_422_and_a_good_one_with_409(self):
        subscription = self.make()
        path = f'{SUBSCRIPTIONS}/{subscription.id}'
        self.assertEqual(self.call(self.manager, 'PATCH', path, {'reason': 'x', 'customer_id': 'abc'}, expect=422)['field'], 'customer_id')
        body = self.call(self.manager, 'PATCH', path, {'reason': 'x', 'customer_id': subscription.partner_id.id}, expect=409)
        self.assertEqual(body['details']['reason'], 'customer_fixed')

    def test_the_routes_refuse_a_bad_cycle_with_422_on_the_field(self):
        subscription = self.make()
        body = {'customer_id': self.new_party().id, 'lines': [{'product_id': self.crm.id, 'quantity': 1}], 'admin_name': 'A', 'admin_login': 'a@x.sa', 'cycle': 'weekly'}
        self.assertEqual(self.call(self.manager, 'POST', SUBSCRIPTIONS, body, expect=422)['field'], 'cycle')
        change = {'reason': 'r', 'cycle': 'weekly', 'prices': [{'product_id': self.crm.id, 'unit_price': 1}]}
        self.assertEqual(self.call(self.manager, 'POST', f'{SUBSCRIPTIONS}/{subscription.id}/cycle', change, expect=422)['field'], 'cycle')


@tagged('post_install', '-at_install', 'liwan')
class TestBridgeAlerts(LiwanSubscriptionsCase):

    def notices(self, subscription, kind):
        return self.env['liwan.subscription.notice'].search([('subscription_id', '=', subscription.id), ('kind', '=', kind)])

    def test_a_refund_of_an_older_period_only_tells_the_seller(self):
        subscription = self.active()
        first = subscription.charge_ids.invoice_id
        self.today = subscription.renewal_date
        self.assertEqual(self.pay(subscription), 'applied')
        self.assertEqual(subscription._liwan_report_invoice_refunded(first), 'applied')
        self.assertEqual(subscription.status, 'active')
        self.assertEqual(len(self.notices(subscription, 'refund_old_period')), 1)
        subscription._liwan_report_invoice_refunded(first)
        self.assertEqual(len(self.notices(subscription, 'refund_old_period')), 1)

    def test_a_refund_of_the_latest_period_ends_the_subscription(self):
        subscription = self.active()
        self.assertEqual(subscription._liwan_report_invoice_refunded(subscription.charge_ids.invoice_id), 'applied')
        self.assertEqual(subscription.status, 'ended')

    def test_a_refund_of_an_unpaid_invoice_is_ignored_and_announced(self):
        subscription = self.make(founding_in=0)
        charge = self.bill(subscription)
        self.assertEqual(subscription._liwan_report_invoice_refunded(charge.invoice_id), 'unknown')
        self.assertEqual(subscription.status, 'founding')
        self.assertEqual(len(self.notices(subscription, 'refund_ignored')), 1)

    def test_an_invoice_paid_after_a_manual_cover_is_a_double_payment_the_seller_hears_of_once(self):
        subscription = self.make(founding_in=0)
        charge = self.bill(subscription)
        subscription._liwan_manual_settle('cash', 'activate', *billing_period(subscription.founding_ends_on))
        paid_until = subscription.paid_until
        self.assertEqual(subscription._liwan_report_invoice_paid(charge.invoice_id), 'applied')
        self.assertEqual(subscription._liwan_report_invoice_paid(charge.invoice_id), 'already')
        self.assertEqual((subscription.paid_until, charge.settlement), (paid_until, 'paid'))
        self.assertEqual(len(self.notices(subscription, 'double_payment')), 1)

    def test_a_payment_on_an_ended_subscription_marks_the_charge(self):
        subscription = self.make(founding_in=0)
        charge = self.bill(subscription)
        subscription._liwan_end('gone')
        subscription._liwan_report_invoice_paid(charge.invoice_id)
        self.assertTrue(charge.paid_on_ended)
        self.today += timedelta(days=3)
        self.assertEqual(subscription._liwan_refund_allowed()['reason'], 'payment_on_ended')

    def test_a_settled_normal_payment_before_the_end_is_not_a_payment_on_ended(self):
        subscription = self.active()
        subscription._liwan_end('later')
        self.assertFalse(subscription.charge_ids.paid_on_ended)
        self.assertEqual(subscription._liwan_refund_allowed()['reason'], 'after_founding')

    def test_a_blank_looking_code_is_not_a_code_for_a_new_line(self):
        blank = self.product('Blank code', ' ', 1.0)
        self.refused(lambda: self.make(lines=[{'product_id': blank.id, 'quantity': 1}]), 422, 'invalid', field='lines')

    def test_the_reference_is_protected(self):
        subscription = self.make()
        self.refused(lambda: subscription.write({'reference': 'SUB-FAKE'}), 403, 'forbidden')
