# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Every subscription has its turn in the hourly run of the invoices, however little time one call of the cron has."""
from unittest.mock import patch

from odoo import SUPERUSER_ID, api
from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import BILLING_CRON, SubscriptionsFinanceCase
from odoo.addons.liwan_subscriptions.tests.turns_common import (
    CommittedTurnsCase,
    RowBudget,
)

BILLING_LOGGER = 'odoo.addons.liwan_subscriptions_finance.models.subscription'


@tagged('post_install', '-at_install', 'liwan')
class TestTurnsOfTheInvoices(SubscriptionsFinanceCase):
    """A call has time for two rows and there are five."""

    def limit_the_run(self):
        self.budget = budget = RowBudget(2)
        self.patch(type(self.env['ir.cron']), '_commit_progress', lambda cron, *args, **kwargs: budget.commit(*args, **kwargs))

    def run_limited(self):
        self.budget.begin()
        self.run_billing()

    def test_repeated_calls_invoice_every_subscription(self):
        rows = [self.make(founding_in=0) for _ in range(5)]
        self.today = rows[0].founding_ends_on
        self.limit_the_run()
        for invoiced in (2, 4, 5):
            self.run_limited()
            self.assertEqual([len(self.invoices_of(row)) for row in rows], [1] * invoiced + [0] * (5 - invoiced))

    def test_reports_to_catch_up_and_periods_to_invoice_share_the_time(self):
        """Three invoices that a hook did not report as gone, and two subscriptions never invoiced."""
        lost = [self.billed()[0] for _ in range(3)]
        for subscription in lost:
            self.env.cr.execute("UPDATE account_move SET state = 'cancel' WHERE id = %s", [self.invoices_of(subscription).id])
        self.env.invalidate_all()
        fresh = [self.make(founding_in=0) for _ in range(2)]
        self.limit_the_run()
        self.run_limited()
        self.assertEqual([len(self.invoices_of(row)) for row in fresh], [1, 1])
        for _ in range(2):
            self.run_limited()
        self.assertEqual([len(self.invoices_of(row)) for row in lost], [1, 1, 1])

    def test_a_catch_up_that_fails_does_not_stop_the_invoice_of_the_same_subscription(self):
        subscription = self.make(founding_in=0)
        with patch.object(type(subscription), '_liwan_catch_up', side_effect=ZeroDivisionError), mute_logger(BILLING_LOGGER):
            self.run_billing()
        self.assertEqual(self.invoices_of(subscription).state, 'posted')


@tagged('post_install', '-at_install', 'liwan')
class TestInvoiceTurnsAcrossCronCalls(CommittedTurnsCase):
    """The loop of Odoo's cron, several jobs per pass."""

    def setUp(self):
        super().setUp()
        self.forget_cron(BILLING_CRON)
        model = type(self.env['liwan.subscription'])
        case = self
        self.broken = None

        def invoice(record):
            case.visits.append(record.id)
            if record.id == case.broken:
                raise ZeroDivisionError

        self.patch(model, '_liwan_catch_up', lambda record: None)
        self.patch(model, '_liwan_invoice_due', invoice)

    def test_a_pass_goes_on_where_the_last_job_stopped_and_then_ends(self):
        self.assert_every_row_has_its_turn(BILLING_CRON)

    @mute_logger(BILLING_LOGGER)
    def test_a_held_row_and_a_failing_one_neither_stop_the_pass(self):
        self.broken = self.ids[1]
        self.assert_a_held_row_keeps_its_place(BILLING_CRON)

    def test_a_subscription_that_ends_after_its_turn_is_taken_again_by_the_pass_that_goes_on(self):
        self.assertEqual(self.job(BILLING_CRON), ('partially done', self.ids[:2]))
        with self.registry.cursor() as cursor:
            api.Environment(cursor, SUPERUSER_ID, self.context)['liwan.subscription'].browse(self.ids[0])._liwan_end('over')
        self.patch(type(self.env['account.move']), 'search', self.found_for(self.ids[0]))
        self.assertEqual(self.job(BILLING_CRON), ('partially done', [self.ids[0], self.ids[2]]))

    def found_for(self, subscription_id):
        """An ``account.move`` search that finds one open invoice of the subscription: a committed one could not be removed."""
        def search(model, *args, **kwargs):
            return model.new({'liwan_subscription_id': subscription_id})
        return search
