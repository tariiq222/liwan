# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import date

from odoo import Command
from odoo.tests import new_test_user

from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_subscriptions.tests.common import LiwanSubscriptionsCase

FINANCE_ACCOUNTANT = 'liwan_finance.role_finance_accountant'
FINANCE_MANAGER = 'liwan_finance.role_finance_manager'
FINANCE_SETTINGS = '/api/v1/finance/settings'
BILLING_CRON = 'liwan_subscriptions_finance.ir_cron_liwan_subscriptions_billing'


class SubscriptionsFinanceCase(LiwanSubscriptionsCase):
    """The Subscriptions fixture on a company with the Saudi chart, not registered for VAT, whose products carry no tax,
    plus two people who hold only a finance role. The hourly run commits its progress, which a test cursor refuses.

    The controlled day starts in the past: a Saudi company's invoice posts only on a day that is not after the real one.
    """
    START = date(2025, 3, 10)

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company.write({'currency_id': cls.env.ref('base.SAR').id, 'liwan_vat_registered': False})
        cls.env['account.chart.template'].try_loading('sa', cls.company)
        zatca = cls.env.ref('l10n_sa_edi.edi_sa_zatca', raise_if_not_found=False)
        if zatca:
            cls.env['account.journal'].search([('company_id', '=', cls.company.id)]).edi_format_ids = [Command.unlink(zatca.id)]
        for template in (cls.crm, cls.desk):
            template.taxes_id = [Command.clear()]
        for key in ('finance.enabled', 'subscriptions.enabled'):
            set_probe_feature(cls, key=key, enabled=True)
        cls.accountant = cls.finance_user('subs_accountant', FINANCE_ACCOUNTANT)
        cls.finance_boss = cls.finance_user('subs_finance_boss', FINANCE_MANAGER)

    @classmethod
    def finance_user(cls, login, role):
        user = new_test_user(cls.env, login=login, password=f'{login}_pass_123', name=login, groups='liwan_core.group_employee')
        cls.env['liwan.access.service']._liwan_replace_assignments(user, [{
            'role_id': cls.env.ref(role).id, 'company_id': cls.company.id,
        }])
        return user

    def setUp(self):
        # The Subscriptions fixture stands for a database without this bridge: keep the real invoicing link here.
        linked = type(self.env['liwan.subscription'])._liwan_invoicing_linked
        super().setUp()
        self.patch(type(self.env['liwan.subscription']), '_liwan_invoicing_linked', linked)
        self.patch(type(self.env['ir.cron']), '_commit_progress', lambda cron, *args, **kwargs: float('inf'))

    # ---- the run and what it made ----

    def run_billing(self):
        self.env['liwan.subscription']._liwan_run_billing()
        self.env.invalidate_all()

    def invoices_of(self, subscription, states=('draft', 'posted')):
        return self.env['account.move'].search([
            ('liwan_subscription_id', '=', subscription.id), ('move_type', '=', 'out_invoice'), ('state', 'in', states),
        ], order='id')

    def billed(self, **kwargs):
        """A subscription whose first billing day is today, invoiced by the run; its one invoice."""
        subscription = self.make(founding_in=0, **kwargs)
        self.today = subscription.founding_ends_on
        self.run_billing()
        return subscription, self.invoices_of(subscription)

    def register_payment(self, move, amount=None, user=None):
        """Register a payment on ``move`` through stock's wizard, as ``user`` (default: the superuser)."""
        wizard = self.env['account.payment.register'].with_user(user or self.env.user).with_context(
            active_model='account.move', active_ids=move.ids,
        ).create({'amount': amount if amount is not None else move.amount_residual})
        wizard.action_create_payments()
        self.env.invalidate_all()
        return move

    def credit_note(self, move):
        """A posted credit note that credits ``move`` in full, not reconciled with anything."""
        note = move._reverse_moves([{'date': move.date}])
        note.action_post()
        return note

    def configure_finance(self, **payload):
        revision = self.api_as(self.finance_boss, 'GET', FINANCE_SETTINGS).json()['revision']
        response = self.api_as(self.finance_boss, 'PATCH', FINANCE_SETTINGS, {'revision': revision, **payload})
        self.assertEqual(response.status_code, 200, response.text)
