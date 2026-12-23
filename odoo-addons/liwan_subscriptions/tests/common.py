# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import date, timedelta

from odoo import Command
from odoo.tests import new_test_user

from odoo.addons.liwan_api.tests.common import LiwanApiCase
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

SUBSCRIPTIONS = '/api/v1/subscriptions'
MANAGER_ROLE = 'liwan_subscriptions.role_subscriptions_manager'
# The capability sets of the users that tell the routes apart.
READ = 'subscriptions.read'
MANAGE = 'subscriptions.manage'
ACTIVATE = 'subscriptions.activate'
END = 'subscriptions.end'
SETTINGS = 'subscriptions.settings.manage'


class LiwanSubscriptionsCase(LiwanApiCase):
    """The shared liwan_api fixture plus Subscriptions users, two products with a code, parties and a controlled day.

    ``self.today`` is the day of the company: every date of the addon comes from ``_liwan_today`` and the test moves it
    by assigning ``self.today``. Customer mail goes to ``self.mails`` and may be switched off with ``self.outward``.
    """
    START = date(2027, 1, 10)

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.manager = cls._member('subscriptions_manager')
        cls.reader = cls.custom_user('subscriptions_reader', [READ])
        cls.manage_only = cls.custom_user('subscriptions_manage_only', [READ, MANAGE])
        cls.activate_only = cls.custom_user('subscriptions_activate_only', [READ, ACTIVATE])
        cls.end_only = cls.custom_user('subscriptions_end_only', [READ, END])
        cls.settings_only = cls.custom_user('subscriptions_settings_only', [READ, SETTINGS])
        cls.outsider = new_test_user(
            cls.env, login='subscriptions_outsider', password='subscriptions_outsider_pass_123',
            name='No Subscriptions access', groups='liwan_core.group_employee',
        )
        cls.crm = cls.product('Subscriptions CRM', 'APP-CRM', 100.0)
        cls.desk = cls.product('Subscriptions Helpdesk', 'APP-HELPDESK', 40.0)
        cls.settings = cls.env['liwan.subscriptions.settings']._liwan_current()
        cls.parties = 0
        cls.bill_count = 0

    @classmethod
    def _member(cls, login):
        user = new_test_user(
            cls.env, login=login, password=f'{login}_pass_123', name=login, groups='liwan_core.group_employee',
        )
        cls.env['liwan.access.service']._liwan_replace_assignments(user, [{
            'role_id': cls.env.ref(MANAGER_ROLE).id, 'company_id': cls.company.id,
        }])
        return user

    @classmethod
    def custom_user(cls, login, capability_keys):
        """A user whose only role is a custom one of ``capability_keys``."""
        user = new_test_user(
            cls.env, login=login, password=f'{login}_pass_123', name=login, groups='liwan_core.group_employee',
        )
        role = cls.env['liwan.access.role'].create({
            'key': login, 'name_ar': login, 'name_en': login, 'type': 'custom', 'assignable': True,
            'permission_ids': [Command.set(cls.env['liwan.access.permission'].search([('key', 'in', capability_keys)]).ids)],
        })
        cls.env['liwan.access.service']._liwan_replace_assignments(user, [{'role_id': role.id, 'company_id': cls.company.id}])
        return user

    @classmethod
    def product(cls, name, code, price):
        return cls.env['product.template'].create({
            'name': name, 'type': 'service', 'list_price': price, 'default_code': code, 'liwan_product': True,
        })

    @classmethod
    def new_party(cls, name=None):
        cls.parties += 1
        return cls.env['liwan.customers.service']._liwan_create({
            'name': name or f'Subscriptions customer {cls.parties}', 'is_company': True,
            'email': f'customer{cls.parties}@example.sa',
        })

    def setUp(self):
        super().setUp()
        self.today = self.START
        self.outward = True
        self.mails = []
        case = self
        self.patch(type(self.env['liwan.subscription']), '_liwan_today', lambda model, company=None: case.today)
        self.patch(type(self.env['liwan.entitlement.service']), '_liwan_may_act_outward', lambda model: case.outward)
        # An installed billing bridge answers True; a test of the linked behaviour patches it back.
        self.patch(type(self.env['liwan.subscription']), '_liwan_invoicing_linked', lambda record: False)

        def send(model, record_model, res_id, kind, recipients, subject, body, *args, **kwargs):
            case.mails.append({'res_id': res_id, 'recipients': list(recipients), 'subject': subject, 'body': str(body)})
            return model.env['mail.mail'].sudo().create({'subject': subject, 'email_to': recipients[0], 'state': 'cancel'})

        self.patch(type(self.env['liwan.mail.send']), '_liwan_send', send)

    # ---- fixtures ----

    def day(self, days=0, base=None):
        return (base or self.today) + timedelta(days=days)

    def default_lines(self):
        return [
            {'product_id': self.crm.id, 'quantity': 5, 'unit_price': 100.0},
            {'product_id': self.desk.id, 'quantity': 5, 'unit_price': 40.0},
        ]

    def make(self, cycle='monthly', founding_in=14, lines=None, party=None, **extra):
        """A founding subscription of a new customer, made as the Subscriptions manager and returned as the superuser."""
        values = {
            'customer_id': (party or self.new_party()).id, 'lines': self.default_lines() if lines is None else lines,
            'admin_name': 'Sara', 'admin_login': 'sara@rowad.example.sa', 'cycle': cycle,
            'founding_ends_on': self.today + timedelta(days=founding_in), **extra,
        }
        return self.env['liwan.subscription'].with_user(self.manager)._liwan_create_subscription(values).with_env(self.env)

    def bill(self, subscription, invoice_id=None):
        """The invoice of the charge due now (or next, in advance) as the billing bridge reports it; the charge row."""
        type(self).bill_count += 1
        invoice_id = invoice_id or 1000 + self.bill_count
        due = subscription._liwan_due_charge(self.today, ahead=True)
        return subscription._liwan_report_invoice_created(due, invoice_id)

    def pay(self, subscription):
        """Invoice the due charge and report it paid; the answer of the payment."""
        charge = self.bill(subscription)
        return subscription._liwan_report_invoice_paid(charge.invoice_id)

    def active(self, **kwargs):
        """An active subscription: founding, then its first period invoiced and paid on the first billing day."""
        subscription = self.make(**kwargs)
        self.today = subscription.founding_ends_on
        self.assertEqual(self.pay(subscription), 'applied')
        return subscription

    def log_kinds(self, subscription):
        return subscription.log_ids.sorted('id').mapped('kind')

    def refused(self, call, status, code, reason=None, field=None):
        """Run ``call`` and check the structured refusal it raises; return the error."""
        with self.assertRaises(LiwanAccessRule) as caught:
            with self.env.cr.savepoint():
                call()
        error = caught.exception
        self.assertEqual((error.status, error.code), (status, code), str(error))
        if reason:
            self.assertEqual((error.details or {}).get('reason'), reason)
        if field:
            self.assertEqual(error.field, field)
        return error

    # ---- the routes ----

    def api_as(self, user, method, path, json=None):
        self.authenticate(user.login, f'{user.login}_pass_123')
        return self.api(method, path, json=json)

    def call(self, user, method, path, json=None, expect=200):
        response = self.api_as(user, method, path, json)
        self.assertEqual(response.status_code, expect, response.text)
        return response.json()
