# Part of Odoo. See LICENSE file for full copyright and licensing details.
import base64
import ipaddress
import json
import os
from datetime import date, datetime, timedelta
from unittest.mock import patch

from odoo import Command
from odoo.tests import new_test_user

from odoo.addons.liwan_api.tests.common import LiwanApiCase
from odoo.addons.liwan_core.models import secret_box
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_subscriptions.models.periods import period_end, period_start
from odoo.addons.liwan_subscriptions.models.subscription_actions import (
    LiwanSubscriptionActions,
)
from odoo.addons.liwan_subscriptions.serializers.subscription import dump_subscription

SUBSCRIPTIONS = '/api/v1/subscriptions'
MANAGER_ROLE = 'liwan_subscriptions.role_subscriptions_manager'
# The capability sets of the users that tell the routes apart.
READ = 'subscriptions.read'
MANAGE = 'subscriptions.manage'
ACTIVATE = 'subscriptions.activate'
END = 'subscriptions.end'
SETTINGS = 'subscriptions.settings.manage'


# What ``line_options`` and ``line_limits`` answer for a line without the key.
ABSENT = 'absent'


def line_options(body):
    """The ``options`` of each line of a served body or a snapshot, by product code."""
    return {line['product_code']: line.get('options', ABSENT) for line in body['lines']}


def line_limits(body):
    """The ``limits`` of each line of a served body or a snapshot, by product code."""
    return {line['product_code']: line.get('limits', ABSENT) for line in body['lines']}


def billing_period(anchor, index=0, months=1):
    """``(first day, last day)`` of period ``index`` of the series anchored on ``anchor``."""
    return period_start(anchor, months, index), period_end(anchor, months, index)


def period_json(period):
    """A period as the routes carry it."""
    return {'period_start': period[0].isoformat(), 'period_end': period[1].isoformat()}


def refusal_json(reason, requested, covered):
    """The details of a 409 of activate or cover: the ``requested`` period and the ``covered`` one (None: both actions are refused)."""
    start, end = requested
    return {
        'reason': reason, 'requested_period_start': start.isoformat(), 'requested_period_end': end.isoformat(),
        **(period_json(covered) if covered else {'period_start': None, 'period_end': None}),
    }


class LiwanSubscriptionsCase(LiwanApiCase):
    """The shared liwan_api fixture plus Subscriptions users, two products with a code, parties and a controlled day.

    ``self.today`` is the day of the company: every date of the addon comes from ``_liwan_today`` and the test moves it
    by assigning ``self.today``. Customer mail goes to ``self.mails`` and may be switched off with ``self.outward``.
    """
    START = date(2027, 1, 10)
    # The moment of the controlled clock (naive UTC): the revision stamp and the delivery clock read it through ``_liwan_now``.
    MOMENT = datetime(2027, 1, 10, 9, 0, 0)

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
        self.moment = self.MOMENT
        self.outward = True
        self.mails = []
        case = self
        self.patch(type(self.env['liwan.subscription']), '_liwan_today', lambda model, company=None: case.today)
        self.patch(type(self.env['liwan.subscription']), '_liwan_now', lambda model: case.moment)
        self.patch(type(self.env['liwan.entitlement.service']), '_liwan_may_act_outward', lambda model: case.outward)
        # An installed billing bridge answers True; a test of the linked behaviour patches it back.
        self.patch(type(self.env['liwan.subscription']), '_liwan_invoicing_linked', lambda record: False)

        def send(model, record_model, res_id, kind, recipients, subject, body, *args, **kwargs):
            case.mails.append({'res_id': res_id, 'recipients': list(recipients), 'subject': subject, 'body': str(body)})
            return model.env['mail.mail'].sudo().create({'subject': subject, 'email_to': recipients[0], 'state': 'cancel'})

        self.patch(type(self.env['liwan.mail.send']), '_liwan_send', send)

    def refuse_modules(self):
        """Pin the hook on the modules of a line to the refusal of this addon: an installed extension overrides it."""
        self.patch(
            type(self.env['liwan.subscription']), '_liwan_check_line_options',
            LiwanSubscriptionActions._liwan_check_line_options,
        )

    def refuse_limits(self):
        """Pin the hook on the limits of a line to the refusal of this addon: an installed extension overrides it."""
        self.patch(
            type(self.env['liwan.subscription']), '_liwan_check_line_limits',
            LiwanSubscriptionActions._liwan_check_line_limits,
        )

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

    def lines_review(self, subscription):
        detail = dump_subscription(subscription)
        return {
            'expected_revision': detail['revision'],
            'expected_lines': [{
                **{key: row[key] for key in ('id', 'product_id', 'quantity', 'unit_price', 'free_until')},
                'options': row.get('options'),
            } for row in detail['lines']],
        }

    def call(self, user, method, path, json=None, expect=200):
        response = self.api_as(user, method, path, json)
        self.assertEqual(response.status_code, expect, response.text)
        return response.json()


SHAPE_SCALARS = (str, int, float, bool)


def shape_problems(actual, expected, path='data'):
    """Where ``actual`` differs from ``expected`` in keys or in the type of a value both hold (a ``None`` on either side is
    a nullable member, so it matches anything)."""
    if expected is None or actual is None:
        return []
    if isinstance(expected, dict):
        if not isinstance(actual, dict) or set(actual) != set(expected):
            return [f'{path}: keys {sorted(actual) if isinstance(actual, dict) else actual!r} != {sorted(expected)}']
        return [problem for key in expected for problem in shape_problems(actual[key], expected[key], f'{path}.{key}')]
    if isinstance(expected, list):
        if not isinstance(actual, list):
            return [f'{path}: not a list']
        return [problem for item in actual for problem in shape_problems(item, expected[0], f'{path}[]')] if expected else []
    return [] if type(actual) is type(expected) else [f'{path}: {type(actual).__name__} != {type(expected).__name__}']


class SubscriptionEventsCase(LiwanSubscriptionsCase):
    """A real endpoint that receives the three subscription events, so each event is stored in the outbox of the
    transaction: ``self.events()`` reads what a receiver would be sent, and a rolled-back change leaves nothing there."""
    TYPES = ('subscription.created', 'subscription.updated', 'subscription.ended')
    FIXTURES = 'packages/contracts/fixtures/events'

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        key = base64.urlsafe_b64encode(os.urandom(32)).decode()
        key_patch = patch.dict(os.environ, {secret_box.KEYS_ENV: f'k1:{key}', secret_box.KEY_ID_ENV: 'k1'})
        key_patch.start()
        cls.addClassCleanup(key_patch.stop)

    def setUp(self):
        super().setUp()
        webhook = type(self.env['liwan.integration.webhook'])
        self.patch(webhook, '_liwan_resolve', lambda model, host, port: [ipaddress.ip_address('93.184.216.34')])
        self.env['liwan.integration.endpoint'].with_company(self.company)._liwan_create_endpoint({
            'name': 'Control plane', 'url': 'https://hooks.example.com/in', 'event_types': list(self.TYPES),
        })

    def events(self, subscription=None):
        """The stored events of the company in sequence order, as their envelopes; those of ``subscription`` when given."""
        rows = self.env['liwan.integration.event'].search([('company_id', '=', self.company.id)], order='sequence')
        envelopes = [json.loads(row.body) for row in rows]
        return [item for item in envelopes if subscription is None or item['data']['id'] == subscription.id]

    def read_fixture(self, name):
        root = os.path.abspath(os.path.join(os.path.dirname(__file__), *['..'] * 3))
        with open(os.path.join(root, self.FIXTURES, f'{name}.json'), encoding='utf-8') as handle:
            return json.load(handle)

    def fixture(self, name):
        return self.read_fixture(name)['event']

    def dress(self, party):
        """Give the customer every member the snapshot can carry."""
        party.write({
            'street': 'King Fahd Road 100', 'city': 'Riyadh', 'zip': '12211', 'country_id': self.env.ref('base.sa').id,
            'vat': '300000000000003', 'company_registry': '1010000000', 'phone': '+966500000001', 'ref': 'CUST-0318',
        })
        return party
