# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command
from odoo.tests import new_test_user, tagged

from .common import SalesWriteCase
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT


@tagged('post_install', '-at_install', 'liwan')
class TestSupportSalesperson(SalesWriteCase):
    """The salesperson an order gets by itself: the seller who makes it, never vendor support or the owner of its customer."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['liwan.entitlement.service']._liwan_profile().with_context(
            **{OPERATOR_CONTEXT: True},
        ).write({'support_access_enabled': True})
        cls.support = new_test_user(
            cls.env, login='sales_support_writer', password='sales_support_writer_pass_123', name='Sales support',
            groups='liwan_core.group_vendor_support', company_id=cls.company.id, company_ids=[Command.set(cls.company.ids)],
        )
        cls.led_customer = cls.party('Customer with a salesperson')
        cls.led_customer.user_id = cls.agent2

    def order_of(self, user, customer):
        """A quotation ``user`` creates with no salesperson named, so stock computes it."""
        return self.env['sale.order'].with_user(user).with_company(self.company).create({
            'partner_id': customer.id, 'company_id': self.company.id, 'liwan_staff_document': True,
        }).with_env(self.env)

    def test_an_order_support_creates_has_no_salesperson(self):
        self.assertTrue(self.support.has_group('sales_team.group_sale_salesman'), 'stock would take support as the salesperson')
        self.assertFalse(self.order_of(self.support, self.customer).user_id)

    def test_an_order_never_takes_the_owner_of_its_customer(self):
        contact = self.env['res.partner'].create({'name': 'Contact', 'parent_id': self.led_customer.id, 'liwan_party': True})
        contact.user_id = False
        for customer in (self.led_customer, contact):
            for maker, salesperson in (
                (self.support, self.env['res.users']), (self.agent, self.agent), (self.manager, self.manager),
            ):
                with self.subTest(customer=customer.name, maker=maker.login):
                    self.assertEqual(self.order_of(maker, customer).user_id, salesperson)

    def test_an_order_made_by_a_user_outside_the_salesman_group_has_no_salesperson(self):
        self.assertFalse(self.outsider.has_group('sales_team.group_sale_salesman'))
        # The user holds no quotation rights, so the order is made with elevated rights and still in their name.
        order = self.env['sale.order'].with_user(self.outsider).sudo().with_company(self.company).create({
            'partner_id': self.led_customer.id, 'company_id': self.company.id, 'liwan_staff_document': True,
        })
        self.assertEqual(order.create_uid, self.outsider)
        self.assertFalse(order.user_id)

    def test_a_saved_order_keeps_its_salesperson_or_none_when_its_customer_changes(self):
        for salesperson in (self.env['res.users'], self.agent):
            order = self.make_order(salesperson, lines=[])
            with self.subTest(salesperson=salesperson.login):
                order.with_user(self.manager).with_company(self.company).write({'partner_id': self.led_customer.id})
                self.assertEqual(order.user_id, salesperson)

    def test_a_quotation_support_writes_has_the_salesperson_it_names_or_none(self):
        body = self.body()
        written = self.post(self.support, body)
        self.assertIsNone(written['salesperson'])
        self.assertEqual(self.post(self.support, {**body, 'salesperson_id': self.agent.id})['salesperson']['id'], self.agent.id)
        copied = self.act(self.support, written['id'], 'duplicate')
        self.assertIsNone(copied['salesperson'])
        refused = self.api_as(self.support, 'POST', '/api/v1/sales/orders', {**body, 'salesperson_id': self.support.id})
        self.assertEqual((refused.status_code, refused.json()['field']), (422, 'salesperson_id'), refused.text)

    def test_an_order_a_seller_creates_is_theirs(self):
        self.assertEqual(self.order_of(self.agent, self.customer).user_id, self.agent)

    def test_an_order_support_edits_keeps_no_salesperson(self):
        order = self.make_order(None, lines=[])
        for customer in (self.customer, self.customer, self.party('Another customer')):
            edited = self.patch_order(self.support, order.id, {'customer_id': customer.id, 'terms': f'For {customer.name}'})
            self.assertEqual((edited['customer']['id'], edited['salesperson']), (customer.id, None))
            self.assertFalse(order.user_id)

    def test_an_unassigned_quotation_stays_unassigned_until_someone_assigns_it(self):
        order = self.make_order(None, lines=[])
        # The owner of the new customer is not even allowed to hold quotations.
        self.led_customer.user_id = self.outsider
        for customer in (self.led_customer, self.customer):
            edited = self.patch_order(self.manager, order.id, {'customer_id': customer.id})
            self.assertEqual((edited['customer']['id'], edited['salesperson']), (customer.id, None))
        edited = self.patch_order(self.manager, order.id, {'customer_id': self.led_customer.id, 'salesperson_id': self.agent.id})
        self.assertEqual((edited['customer']['id'], edited['salesperson']['id']), (self.led_customer.id, self.agent.id))
        edited = self.patch_order(self.manager, order.id, {'customer_id': self.customer.id})
        self.assertEqual(edited['salesperson']['id'], self.agent.id)

    def test_an_order_support_edits_keeps_the_salesperson_it_has(self):
        order = self.make_order(self.agent, lines=[])
        edited = self.patch_order(self.support, order.id, {'customer_id': self.customer.id})
        self.assertEqual(edited['salesperson']['id'], self.agent.id)
