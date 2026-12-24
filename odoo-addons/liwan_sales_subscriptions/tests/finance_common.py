# Part of Odoo. See LICENSE file for full copyright and licensing details.
from unittest import SkipTest

from odoo.modules.registry import Registry
from odoo.tests.common import get_db_name

from .common import DealCase, RiyalCompanyCase
from odoo.addons.liwan_api.tests.common import set_probe_feature

BILLING_BRIDGE = 'liwan_subscriptions_finance'
SALES_BILLING_BRIDGE = 'liwan_sales_finance'
FINANCE_ACCOUNTANT = 'liwan_finance.role_finance_accountant'
FINANCE_MANAGER = 'liwan_finance.role_finance_manager'


class SaudiBooksCase(RiyalCompanyCase):
    """The Saudi chart, loaded before anything is posted."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['account.chart.template'].try_loading('sa', cls.env.company)


class FinanceDealCase(DealCase, SaudiBooksCase):
    """Deals invoiced by the real run of ``liwan_subscriptions_finance``, for a company registered for VAT whose prices
    contain the tax: three seats at 115, so 345 a cycle.

    The bridge depends on no accounting application, so the class is skipped where that bridge is not installed.
    """

    @classmethod
    def setUpClass(cls):
        if not {BILLING_BRIDGE, SALES_BILLING_BRIDGE} <= set(Registry(get_db_name())._init_modules):
            reason = f'{BILLING_BRIDGE} is not installed: the bridge alone has no invoices to settle'
            raise SkipTest(reason)
        super().setUpClass()
        set_probe_feature(cls, key='finance.enabled', enabled=True)
        cls.vat = cls.env['account.tax'].search([
            ('company_id', '=', cls.company.id), ('type_tax_use', '=', 'sale'), ('amount_type', '=', 'percent'), ('amount', '=', 15),
            ('country_id', '=', cls.env.ref('base.sa').id),
        ], limit=1)
        cls.seats.taxes_id = cls.vat
        cls.desk.taxes_id = cls.vat
        cls.accountant = cls.dealer('deal_accountant', FINANCE_MANAGER)
        cls.biller = cls.dealer('deal_biller', 'liwan_sales.role_sales_manager', FINANCE_ACCOUNTANT)

    def setUp(self):
        super().setUp()
        # The hourly run commits its progress, which a test cursor refuses.
        self.patch(type(self.env['ir.cron']), '_commit_progress', lambda cron, *args, **kwargs: float('inf'))

    def seats_deal(self, mode='full', percent=None, quantity=3, price=115.0, **values):
        return self.deal(mode, percent, lines=[self.deal_line(self.seats, quantity, price)], **values)

    def run_billing(self):
        self.env['liwan.subscription']._liwan_run_billing()
        self.env.invalidate_all()

    def bills(self, subscription, states=('draft', 'posted')):
        return self.env['account.move'].search([
            ('liwan_subscription_id', '=', subscription.id), ('move_type', '=', 'out_invoice'), ('state', 'in', states),
        ], order='id')

    def first_bill(self, order):
        """The one invoice the run makes for the first cycle of ``order``."""
        subscription = self.opened(order)
        self.today = subscription.founding_ends_on
        self.run_billing()
        bill = self.bills(subscription)
        self.assertEqual((len(bill), bill.state), (1, 'posted'))
        return subscription, bill
