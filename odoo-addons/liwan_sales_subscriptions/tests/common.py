# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import date, timedelta

from odoo import Command, fields

from odoo.addons.liwan_api.tests.common import LiwanApiCase, set_probe_feature
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_sales.tests.common import Scope
from odoo.addons.liwan_sales.tests.payment_common import ORDERS, SalesPaymentsCase
from odoo.addons.liwan_subscriptions.tests.common import MANAGER_ROLE, SUBSCRIPTIONS

SALES_AGENT = 'liwan_sales.role_sales_agent'
SALES_MANAGER = 'liwan_sales.role_sales_manager'
SUBSCRIPTIONS_FEATURE = 'subscriptions.enabled'
SALES_FEATURE = 'sales.enabled'


class RiyalCompanyCase(LiwanApiCase):
    """The company sells and keeps its books in SAR from before the payments fixture posts its first invoice."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        riyal = cls.env.ref('base.SAR')
        riyal.active = True
        cls.env.company.currency_id = riyal


class DealCase(SalesPaymentsCase, RiyalCompanyCase):
    """Quotations with subscription terms of a seller who holds both applications, with a live gateway.

    ``self.today`` is the day Subscriptions judges by; it starts in the past, because a Saudi company's invoice posts only
    on a day that is not after the real one. A deal is one line of three seats at 100 SAR, untaxed.
    """
    START = date(2025, 3, 10)

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        set_probe_feature(cls, key=SUBSCRIPTIONS_FEATURE, enabled=True)
        cls.seller = cls.dealer('deal_seller', SALES_AGENT, MANAGER_ROLE)
        cls.seller2 = cls.dealer('deal_seller2', SALES_AGENT, MANAGER_ROLE)
        cls.boss = cls.dealer('deal_boss', SALES_MANAGER, MANAGER_ROLE)
        cls.sales_boss = cls.dealer('deal_sales_boss', SALES_MANAGER)
        cls.office = Scope(cls.company, cls.seller, cls.seller2, cls.boss)
        cls.seats = cls.plan('Seats', 'DEAL-SEATS')
        cls.desk = cls.plan('Desk', 'DEAL-DESK')

    @classmethod
    def dealer(cls, login, *roles, company=None):
        company = company or cls.company
        user = cls._member(login, company, roles[0])
        for role in roles[1:]:
            cls.env['liwan.access.assignment'].create({
                'user_id': user.id, 'role_id': cls.env.ref(role).id, 'company_id': company.id,
            })
        return user

    @classmethod
    def plan(cls, name, code, taxes=None):
        return cls.env['product.template'].create({
            'name': name, 'type': 'service', 'list_price': 100.0, 'default_code': code, 'liwan_product': True,
            'taxes_id': [Command.set(taxes.ids if taxes else [])],
        })

    def setUp(self):
        super().setUp()
        self.today = self.START
        case = self
        self.patch(type(self.env['liwan.subscription']), '_liwan_today', lambda model, company=None: case.today)

    # ---- fixtures ----

    @staticmethod
    def deal_line(template, quantity=3, price=100.0, **values):
        return Command.create({
            'product_id': template.product_variant_id.id, 'product_uom_qty': quantity, 'price_unit': price, **values,
        })

    def terms(self, cycle='monthly', founding_in=14):
        return {
            'liwan_subscription_cycle': cycle, 'liwan_founding_ends_on': self.today + timedelta(days=founding_in),
            'liwan_subscription_admin_name': 'Sara', 'liwan_subscription_admin_login': 'sara@rowad.example.sa',
        }

    def quotation(self, scope=None, **values):
        order = super().quotation(scope or self.office, **values)
        order.partner_id.liwan_party = True
        return order

    def draft_deal(self, cycle='monthly', founding_in=14, lines=None, **values):
        """A draft with subscription terms, written as the superuser."""
        return self.quotation(
            lines=lines or [self.deal_line(self.seats)], pricelist_id=self.sar_pricelist.id,
            **self.terms(cycle, founding_in), **values,
        )

    def deal(self, mode='off', percent=None, answer='accept', confirms=True, cycle='monthly', founding_in=14, lines=None, **values):
        """A quotation with subscription terms sent to its customer, which asks to be paid in ``mode``. The tenant lets an
        acceptance confirm the order unless ``confirms`` is False, which is the default of a tenant."""
        return self.payable(
            mode, percent, answer, confirms=confirms, scope=self.office, lines=lines or [self.deal_line(self.seats)],
            **self.terms(cycle, founding_in), **values,
        )

    def accepted(self, order, body=None):
        response = self.accept(order, body)
        self.assertEqual(response.status_code, 200, response.text)
        order.invalidate_recordset()
        return order

    def opened(self, order):
        """The subscription ``order`` opened, after checking the two go together."""
        order.invalidate_recordset()
        self.assertEqual(order.state, 'sale')
        self.assertTrue(order.liwan_subscription_id)
        return order.liwan_subscription_id

    def live_subscription(self, order):
        """A live subscription the customer of ``order`` already has."""
        return self.env['liwan.subscription'].with_user(self.seller)._liwan_create_subscription({
            'customer_id': order.partner_id.id, 'lines': [{'product_id': self.desk.id, 'quantity': 1, 'unit_price': 5.0}],
            'admin_name': 'Omar', 'admin_login': 'omar@rowad.example.sa', 'founding_ends_on': self.today,
        }).with_env(self.env)

    def subscriptions_of(self, order):
        return self.env['liwan.subscription'].search([('partner_id', '=', order.partner_id.id)])

    def feature(self, key, enabled):
        set_probe_feature(self, key=key, enabled=enabled)

    def take_roles(self, user, *roles):
        """Leave ``user`` only ``roles``."""
        self.env['liwan.access.service']._liwan_replace_assignments(user, [
            {'role_id': self.env.ref(role).id, 'company_id': self.company.id} for role in roles
        ])

    def held_reason(self, operation):
        """``details.reason`` of the 422 ``operation`` raises, undone as a request would undo it."""
        with self.assertRaises(LiwanAccessRule) as caught, self.env.cr.savepoint():
            operation()
        self.env.invalidate_all()
        self.assertEqual(caught.exception.status, 422)
        return caught.exception.details['reason']

    # ---- the routes ----

    def terms_url(self, order):
        return f'{ORDERS}/{order.id}/subscription'

    def contract_url(self, subscription, suffix=''):
        return f'{SUBSCRIPTIONS}/{subscription.id}/contract{suffix}'

    def terms_body(self, **extra):
        return {
            'cycle': 'monthly', 'founding_ends_on': fields.Date.to_string(self.today + timedelta(days=14)),
            'admin_name': 'Sara', 'admin_login': 'sara@rowad.example.sa', **extra,
        }

    def ask(self, user, method, url, json=None, expect=200):
        response = self.api_as(user, method, url, json)
        self.assertEqual(response.status_code, expect, response.text)
        return response.json()

    # ---- the books, without Finance ----

    def subscription_invoice(self, order, amount=300.0):
        """A posted customer invoice of ``amount``, standing in for the one the Finance bridge makes."""
        move = self.env['account.move'].create({
            'move_type': 'out_invoice', 'partner_id': order.partner_id.id, 'currency_id': self.env.ref('base.SAR').id,
            'invoice_date': '2025-03-24',
            'invoice_line_ids': [Command.create({'name': 'Seats', 'quantity': 1, 'price_unit': amount, 'tax_ids': []})],
        })
        move.action_post()
        return move

    def report_created(self, subscription, move):
        due = subscription._liwan_due_charge(self.today, ahead=True)
        subscription._liwan_report_invoice_created(due, move.id)
        move.invalidate_recordset()
        return move
