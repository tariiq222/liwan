# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A quotation opened from a ticket: the routes, the ticket reference and the customer it bills."""
from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import new_test_user

from odoo.addons.liwan_helpdesk.tests.common import (
    company_values,
    seed_team,
    set_feature,
)
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT
from odoo.addons.liwan_sales.tests.common import SalesWriteCase


class TicketQuotationTest(SalesWriteCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # The bridge needs the desk's write right and the sales quotation right on the same person.
        company = cls.env.company
        cls.env['liwan.access.service']._liwan_replace_assignments(cls.agent, [{
            'role_id': cls.env.ref('liwan_sales.role_sales_agent').id, 'company_id': company.id,
        }, {
            'role_id': cls.env.ref('liwan_helpdesk.role_helpdesk_agent').id, 'company_id': company.id,
        }])
        cls.helpdesk_team = cls.env['helpdesk.ticket.team'].search([('company_id', '=', company.id)], limit=1)
        # The desk's team visibility reaches a ticket through team membership, so both sellers join the team.
        cls.helpdesk_team.write({'user_ids': [(6, 0, [cls.agent.id, cls.agent2.id])]})

    def ticket(self, partner=None):
        return self.env['helpdesk.ticket'].create({
            'name': 'Printer is down', 'description': '<p>d</p>', 'company_id': self.env.company.id,
            'team_id': self.helpdesk_team.id,
            'stage_id': self.helpdesk_team._get_applicable_stages()[:1].id,
            'partner_id': (partner or self.customer).id,
        })

    def quotations(self, ticket_id):
        response = self.api('GET', f'/api/v1/helpdesk/tickets/{ticket_id}/quotations')
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_a_quotation_is_opened_on_the_tickets_customer(self):
        self.as_user(self.agent)
        ticket = self.ticket()
        created = self.api('POST', f'/api/v1/helpdesk/tickets/{ticket.id}/quotations', json={
            'lines': [{'kind': 'product', 'product_id': self.plain.id, 'quantity': 2}],
        })
        self.assertEqual(created.status_code, 200, created.text)
        order = self.env['sale.order'].browse(created.json()['id'])
        self.assertEqual(order.helpdesk_ticket_id, ticket)
        self.assertEqual(order.partner_id, self.customer)
        listing = self.quotations(ticket.id)
        self.assertEqual(listing['total'], 1)
        self.assertEqual(listing['items'][0]['name'], order.name)

    def test_quotation_terms_follow_the_sales_wire_contract(self):
        self.as_user(self.agent)
        ticket = self.ticket()
        url = f'/api/v1/helpdesk/tickets/{ticket.id}/quotations'
        lines = [{'kind': 'product', 'product_id': self.plain.id, 'quantity': 1}]
        created = self.api('POST', url, json={'lines': lines, 'terms': 'Pay within 30 days.'})
        self.assertEqual(created.status_code, 200, created.text)
        order = self.env['sale.order'].browse(created.json()['id'])
        self.assertIn('Pay within 30 days.', order.note)
        refused = self.api('POST', url, json={'lines': lines, 'note': 'Old field'})
        self.assertEqual((refused.status_code, refused.json()['code']), (422, 'invalid'))

    @classmethod
    def make_support(cls):
        """The vendor support account, while the tenant keeps support access on."""
        cls.env['liwan.entitlement.service']._liwan_profile().with_context(
            **{OPERATOR_CONTEXT: True},
        ).write({'support_access_enabled': True})
        return new_test_user(
            cls.env, login='ticket_sale_support', password='ticket_sale_support_pass_123', name='Support', groups='liwan_core.group_vendor_support',
            company_id=cls.env.company.id, company_ids=[Command.set(cls.env.company.ids)],
        )

    def test_a_quotation_of_support_has_no_salesperson(self):
        support = self.make_support()
        self.as_user(support)
        url = f'/api/v1/helpdesk/tickets/{self.ticket().id}/quotations'
        body = {'lines': [{'kind': 'product', 'product_id': self.plain.id, 'quantity': 1}]}
        created = self.api('POST', url, json=body)
        self.assertEqual((created.status_code, created.json()['salesperson']), (200, None), created.text)
        order = self.env['sale.order'].browse(created.json()['id'])
        self.assertFalse(order.user_id)
        for customer in (self.customer, self.party('Another customer')):
            edited = self.patch_order(support, order.id, {'customer_id': customer.id, 'validity_date': None})
            self.assertEqual((edited['customer']['id'], edited['salesperson']), (customer.id, None))
            self.assertFalse(order.user_id)
        named = self.api('POST', url, json={**body, 'salesperson_id': self.agent.id})
        self.assertEqual((named.status_code, named.json()['salesperson']['id']), (200, self.agent.id), named.text)
        for salesperson in (support.id, str(support.id), [str(support.id)]):
            refused = self.api('POST', url, json={**body, 'salesperson_id': salesperson})
            self.assertEqual((refused.status_code, refused.json()['field']), (422, 'salesperson_id'), refused.text)

    def test_support_follows_no_quotation_of_a_ticket(self):
        support = self.make_support()
        created = self.as_user(support).api('POST', f'/api/v1/helpdesk/tickets/{self.ticket().id}/quotations', json={
            'lines': [{'kind': 'product', 'product_id': self.plain.id, 'quantity': 1}],
        })
        self.assertEqual(created.status_code, 200, created.text)
        order = self.env['sale.order'].browse(created.json()['id'])
        self.assertNotIn(support.partner_id, order.message_partner_ids)
        self.patch_order(support, order.id, {'customer_id': self.party('Another customer').id})
        self.assertNotIn(support.partner_id, order.message_partner_ids)

    def test_a_ticket_without_a_customer_and_a_closed_one_take_no_quotation(self):
        self.as_user(self.agent)
        bare = self.ticket()
        bare.write({'partner_id': False})
        refused = self.api('POST', f'/api/v1/helpdesk/tickets/{bare.id}/quotations', json={
            'lines': [{'kind': 'product', 'product_id': self.plain.id, 'quantity': 1}],
        })
        self.assertEqual((refused.status_code, refused.json()['field']), (422, 'customer_id'))
        closed = self.ticket()
        closed.write({'stage_id': self.helpdesk_team._get_applicable_stages().filtered(
            lambda stage: stage.closed)[:1].id})
        self.assertEqual(self.api('POST', f'/api/v1/helpdesk/tickets/{closed.id}/quotations', json={
            'lines': [{'kind': 'product', 'product_id': self.plain.id, 'quantity': 1}],
        }).status_code, 422)

    def test_the_body_is_validated_and_a_foreign_ticket_is_not_found(self):
        self.as_user(self.agent)
        ticket = self.ticket()
        self.assertEqual(self.api('POST', f'/api/v1/helpdesk/tickets/{ticket.id}/quotations', json={
            'lines': [{'kind': 'product', 'product_id': self.plain.id, 'quantity': 1}], 'price_unit': 1,
        }).status_code, 422)
        self.assertEqual(self.api('GET', '/api/v1/helpdesk/tickets/999999999/quotations').status_code, 404)
        # The quotations of a ticket belong to the ticket: a seller who holds sales.read but cannot read the desk's
        # tickets sees no ticket here, and the answer is the same 404 as a missing one.
        outsider = self.custom_user('helpdesk_sales_outsider', ['sales.read', 'sales.quotations.manage'])
        self.as_user(outsider)
        self.assertEqual(self.api('GET', f'/api/v1/helpdesk/tickets/{ticket.id}/quotations').status_code, 404)


class TicketQuotationCompanyTest(SalesWriteCase):
    """A ticket's quotation belongs to the ticket's company, never to the company the session works in.

    The fixture is a fresh chart-less company and one branch of it, the shape the desk's own branch cases use:
    creating a company schedules the load of its parent's chart template, so a branch of the tenant's charted root
    fails the class setup. The seller is homed in that parent, which is the session's working company, and holds
    both roles in the branch alone, which is where the ticket lives; the customer and the service product are
    shared, so the only company fact under test is the one the route resolves.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        set_feature(cls)
        cls.ticket_root = cls.env['res.company'].create(company_values(cls.env, 'Quotation root company'))
        cls.ticket_company = cls.env['res.company'].create(
            company_values(cls.env, 'Quotation branch company', parent_id=cls.ticket_root.id))
        cls.team = seed_team(cls.env, cls.ticket_company, 'Quotation branch support')
        cls.stage = cls.team._get_applicable_stages().sorted('sequence').filtered(
            lambda stage: not stage.closed)[:1]
        cls.service = cls.env['product.template'].create({
            'name': 'Ticket service', 'type': 'service', 'liwan_product': True, 'list_price': 40.0,
            'company_id': False, 'taxes_id': [Command.clear()],
        })
        roles = ('liwan_sales.role_sales_agent', 'liwan_helpdesk.role_helpdesk_agent')
        cls.seller = cls._granted('quotation_branch_seller', cls.ticket_root, [cls.ticket_root, cls.ticket_company], {
            cls.ticket_root: roles, cls.ticket_company: roles,
        })
        cls.team.write({'user_ids': [(4, cls.seller.id)]})

    @classmethod
    def _granted(cls, login, home, companies, roles):
        """A member of ``companies``, homed in ``home``, holding one assignment per company and role xmlid."""
        user = new_test_user(
            cls.env, login=login, password=f'{login}_pass_123', name=login, groups='liwan_core.group_employee',
            company_id=home.id, company_ids=[Command.set([company.id for company in companies])],
        )
        for company, role_xmlids in roles.items():
            for role_xmlid in role_xmlids:
                cls.env['liwan.access.assignment'].create({
                    'user_id': user.id, 'company_id': company.id, 'role_id': cls.env.ref(role_xmlid).id,
                })
        return user

    def ticket(self):
        """A ticket of the branch, as the engine holds it before any route touches it."""
        return self.env['helpdesk.ticket'].with_company(self.ticket_company).create({
            'name': 'Branch printer is down', 'description': '<p>It does not print.</p>',
            'company_id': self.ticket_company.id, 'team_id': self.team.id, 'stage_id': self.stage.id,
            'user_id': self.seller.id, 'partner_id': self.customer.id,
        })

    def quotations(self, ticket_id):
        response = self.api('GET', f'/api/v1/helpdesk/tickets/{ticket_id}/quotations')
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_a_quotation_is_opened_in_the_tickets_company(self):
        ticket = self.ticket()
        self.as_user(self.seller)
        created = self.api('POST', f'/api/v1/helpdesk/tickets/{ticket.id}/quotations', json={
            'lines': [{'kind': 'product', 'product_id': self.service.id, 'quantity': 2}],
        })
        self.assertEqual(created.status_code, 200, created.text)
        order = self.env['sale.order'].browse(created.json()['id'])
        self.assertEqual(order.company_id, self.ticket_company)
        self.assertEqual(order.helpdesk_ticket_id, ticket)
        # The ticket's own list answers it, although the session works in another company.
        self.assertEqual([row['id'] for row in self.quotations(ticket.id)['items']], [order.id])

    def test_the_list_reads_the_tickets_company(self):
        ticket = self.ticket()
        order = self.env['sale.order'].with_company(self.ticket_company).with_context(
            mail_auto_subscribe_no_notify=True).create({
            'partner_id': self.customer.id, 'company_id': self.ticket_company.id, 'user_id': self.seller.id,
            'liwan_staff_document': True, 'helpdesk_ticket_id': ticket.id,
            'order_line': [Command.create({
                'product_id': self.service.product_variant_id.id, 'product_uom_qty': 1, 'price_unit': 40.0,
            })],
        })
        self.as_user(self.seller)
        listing = self.quotations(ticket.id)
        self.assertEqual(([row['id'] for row in listing['items']], listing['total']), ([order.id], 1))

    def test_a_link_to_another_companys_ticket_is_refused(self):
        ticket = self.ticket()
        order = self.make_order(self.seller)
        with self.assertRaises(UserError):
            order.write({'helpdesk_ticket_id': ticket.id})
        self.assertFalse(order.helpdesk_ticket_id)
