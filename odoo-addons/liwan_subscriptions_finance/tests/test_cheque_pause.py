# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A cheque under collection and not past its date stops the grace and suspension clocks and the payment notices.

The days are counted from the due day of the invoice, day 0: with seven grace days and no cheque the last day to pay is
day 6. A pause that begins on day ``k`` and ends before day ``n`` moves it by ``n - k`` days.
"""
from odoo import Command
from odoo.tests import tagged

from . import test_cheques
from .cheque_common import ChequeCase
from .common import FINANCE_ACCOUNTANT
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT
from odoo.addons.liwan_subscriptions.tests.common import billing_period

CHEQUES = '/api/v1/finance/cheques'
PAYMENTS_CLERK = ['finance.invoices.read', 'finance.payments.read', 'finance.payments.manage', 'finance.payments.post']
GRACE_END = 6
SUSPENSION_DAYS = 30


class PauseCase(ChequeCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.finance_settings.cheques_postdated = 'on'

    def on_day(self, offset):
        return self.day(offset, self.START)

    def go_to(self, offset, billing=True):
        """Day ``offset``, with one hourly run of each job."""
        self.today = self.on_day(offset)
        if billing:
            self.run_billing()
        self.env['liwan.subscription']._liwan_run_timers()
        self.env.invalidate_all()

    def overdue(self, offset=0):
        """A subscription invoiced on day 0 whose clock ran until day ``offset``, and its invoice."""
        subscription, invoice = self.billed()
        self.go_to(offset, billing=False)
        self.assertEqual(subscription.grace_ends_on, self.on_day(GRACE_END))
        return subscription, invoice

    def cheque_of(self, invoice, dated, amount=None):
        """A cheque received today and dated day ``dated``."""
        maturity = self.on_day(dated)
        return self.record_cheque(invoice, amount, day=self.today, maturity=maturity if maturity > self.today else False)

    def unallocate(self, cheque):
        self.receivable(cheque.move_id).remove_move_reconcile()
        self.env.invalidate_all()

    def cancel(self, cheque):
        cheque.action_cancel()
        self.env.invalidate_all()

    def told(self, subscription, *kinds):
        """The days the customer was told to pay by, per notice of ``kinds``."""
        notices = self.env['liwan.subscription.notice'].search([
            ('subscription_id', '=', subscription.id), ('audience', '=', 'customer'), ('kind', 'in', kinds),
        ], order='id')
        return [(notice.reference_date - self.START).days for notice in notices]

    def assert_grace_ends(self, subscription, offset):
        self.assertEqual((subscription.status, subscription.grace_ends_on), ('founding', self.on_day(offset)))

    def assert_suspended_after(self, subscription, offset):
        """The grace ends on day ``offset`` and the subscription is suspended on the next day, not before."""
        self.go_to(offset)
        self.assert_grace_ends(subscription, offset)
        self.go_to(offset + 1)
        self.assertEqual(subscription.status, 'suspended')


@tagged('post_install', '-at_install', 'liwan')
class TestGracePause(PauseCase):

    def test_the_clock_waits_for_the_cheque_and_goes_on_the_day_after_its_date(self):
        subscription, invoice = self.overdue(4)
        self.cheque_of(invoice, dated=25)
        self.assert_grace_ends(subscription, 28)
        for offset in (5, 7, 15, 25):
            self.go_to(offset)
            self.assert_waiting(subscription, invoice)
            self.assertEqual(self.told(subscription, 'payment_overdue'), [GRACE_END])
        self.go_to(26)
        self.assertEqual(self.told(subscription, 'payment_overdue'), [GRACE_END, 28])
        self.assert_suspended_after(subscription, 28)

    def test_the_date_passes_the_same_way_when_no_job_ran_for_days(self):
        subscription, invoice = self.overdue(4)
        self.cheque_of(invoice, dated=25)
        self.go_to(28)
        self.assert_grace_ends(subscription, 28)
        self.assertEqual(self.told(subscription, 'payment_overdue'), [GRACE_END, 28])
        self.go_to(29)
        self.assertEqual(subscription.status, 'suspended')

    def test_a_cheque_that_is_gone_gives_back_the_days_that_did_not_pass(self):
        """Recorded on day 4, gone on day 14: ten days of pause, whatever undid it and whatever day a person typed."""
        ways = {
            'bounced today': lambda cheque: cheque._liwan_bounce_cheque(self.today, 'Returned'),
            'bounce typed on the day of the cheque': lambda cheque: cheque._liwan_bounce_cheque(cheque.date, 'Returned'),
            'bounce typed after the date of the cheque': lambda cheque: cheque._liwan_bounce_cheque(self.on_day(60), 'Returned'),
            'cancelled': self.cancel,
            'unallocated': self.unallocate,
        }
        for name, undo in ways.items():
            with self.subTest(way=name):
                self.today = self.START
                subscription, invoice = self.overdue(4)
                cheque = self.cheque_of(invoice, dated=25)
                self.go_to(10)
                self.today = self.on_day(14)
                undo(cheque)
                for _hour in range(2):
                    self.go_to(14)
                    self.assert_grace_ends(subscription, 16)
                    self.assertEqual(self.told(subscription, 'payment_overdue'), [GRACE_END, 16])
                self.assert_suspended_after(subscription, 16)

    def test_a_replaced_cheque_waits_for_the_new_date_up_to_the_end_of_the_period(self):
        for undo in (self.cancel, self.unallocate):
            for run_between in (False, True):
                with self.subTest(undo=undo.__name__, run_between=run_between):
                    self.today = self.START
                    subscription, invoice = self.overdue(4)
                    cheque = self.cheque_of(invoice, dated=25)
                    self.go_to(14)
                    undo(cheque)
                    if run_between:
                        self.go_to(14)
                    self.cheque_of(invoice, dated=40)
                    self.go_to(14)
                    self.assert_grace_ends(subscription, 33)
                    self.assert_suspended_after(subscription, 33)

    def test_a_second_cheque_after_the_clock_went_on_adds_only_its_own_pause(self):
        subscription, invoice = self.overdue(4)
        cheque = self.cheque_of(invoice, dated=25)
        self.go_to(10)
        self.cancel(cheque)
        self.go_to(10)
        self.go_to(11)
        self.assert_grace_ends(subscription, 12)
        self.cheque_of(invoice, dated=20)
        self.assert_grace_ends(subscription, 22)
        self.assert_suspended_after(subscription, 22)

    def test_the_boundaries_of_the_day_the_cheque_arrives(self):
        """The new last day is the date of the cheque plus the days that were left when the pause began."""
        for arrives, left in ((0, 7), (1, 6), (6, 1), (7, 0)):
            with self.subTest(arrives=arrives):
                self.today = self.START
                subscription, invoice = self.overdue(min(arrives, GRACE_END))
                self.today = self.on_day(arrives)
                self.cheque_of(invoice, dated=20)
                self.assert_grace_ends(subscription, 20 + left)
                self.assert_suspended_after(subscription, 20 + left)

    def test_a_cheque_gone_on_the_day_it_came_changes_no_date_and_repeats_no_mail(self):
        for arrives in (0, 1, 6):
            with self.subTest(arrives=arrives):
                self.today = self.START
                subscription, invoice = self.overdue(arrives)
                self.cancel(self.cheque_of(invoice, dated=20))
                self.go_to(arrives)
                self.assertEqual(self.told(subscription, 'payment_overdue'), [GRACE_END])
                self.assert_suspended_after(subscription, GRACE_END)

    def test_a_cheque_before_the_clock_started_sends_nothing_and_leaves_the_whole_grace(self):
        subscription, invoice = self.billed()
        self.cheque_of(invoice, dated=20)
        self.go_to(0)
        self.go_to(20)
        self.assertEqual(self.told(subscription, 'payment_overdue'), [])
        self.go_to(21)
        self.assertEqual(self.told(subscription, 'payment_overdue'), [27])
        self.assert_suspended_after(subscription, 27)

    def test_the_days_before_the_cheque_count_when_no_job_had_started_the_clock(self):
        subscription, invoice = self.billed()
        self.today = self.on_day(2)
        self.cheque_of(invoice, dated=20)
        self.assert_grace_ends(subscription, 25)
        self.go_to(20)
        self.assertEqual(self.told(subscription, 'payment_overdue'), [])
        self.assert_suspended_after(subscription, 25)

    def test_a_cheque_after_the_whole_grace_passed_without_a_job_leaves_no_day_after_its_date(self):
        """The grace never started, or started and ran out: day 9 has no day left, and a bounce gives none back."""
        for started in (False, True):
            with self.subTest(started=started):
                self.today = self.START
                subscription, invoice = self.overdue(0) if started else self.billed()
                self.today = self.on_day(9)
                cheque = self.cheque_of(invoice, dated=20)
                self.assert_grace_ends(subscription, 20)
                self.today = self.on_day(12)
                self.cancel(cheque)
                self.go_to(12)
                self.assertEqual(subscription.status, 'suspended')

    def test_a_cheque_without_a_maturity_date_is_waited_for_on_its_own_day_only(self):
        subscription, invoice = self.overdue(2)
        self.record_cheque(invoice, day=self.today)
        self.assert_grace_ends(subscription, 7)
        self.go_to(3)
        self.assertEqual(self.told(subscription, 'payment_overdue'), [GRACE_END, 7])
        self.assert_suspended_after(subscription, 7)

    def test_a_cheque_past_its_date_when_it_is_recorded_pauses_nothing(self):
        subscription, invoice = self.overdue(4)
        self.record_cheque(invoice, day=self.on_day(1), maturity=self.on_day(3))
        self.go_to(4)
        self.assert_suspended_after(subscription, GRACE_END)

    def test_an_invoice_reissued_during_the_pause_starts_its_own_grace_when_the_cheque_is_due(self):
        subscription, invoice = self.overdue(4)
        cheque = self.cheque_of(invoice, dated=25)
        self.today = self.on_day(8)
        invoice.button_cancel()
        self.run_billing()
        replacement = self.invoices_of(subscription)
        self.assertNotEqual(replacement, invoice)
        (self.receivable(replacement) | self.receivable(cheque.move_id)).reconcile()
        self.go_to(8)
        self.assert_grace_ends(subscription, 32)
        self.assert_suspended_after(subscription, 32)


@tagged('post_install', '-at_install', 'liwan')
class TestWhatPauses(PauseCase):

    def test_a_cheque_short_of_the_open_amount_pauses_nothing(self):
        subscription, invoice = self.overdue(4)
        self.cheque_of(invoice, dated=25, amount=300.0)
        self.assertEqual(invoice.payment_state, 'partial')
        self.assert_suspended_after(subscription, GRACE_END)

    def test_two_cheques_that_cover_the_invoice_wait_for_the_earliest_date(self):
        subscription, invoice = self.overdue(4)
        self.cheque_of(invoice, dated=30, amount=300.0)
        self.assert_grace_ends(subscription, GRACE_END)
        self.cheque_of(invoice, dated=20)
        self.assert_grace_ends(subscription, 23)
        self.assert_suspended_after(subscription, 23)

    def test_a_second_cheque_during_the_pause_of_two_leaves_the_later_one_to_wait_for(self):
        subscription, invoice = self.overdue(4)
        early = self.cheque_of(invoice, dated=20, amount=300.0)
        self.cheque_of(invoice, dated=30)
        self.assert_grace_ends(subscription, 23)
        self.go_to(20)
        self.collect(early)
        self.assert_grace_ends(subscription, 33)
        self.assert_suspended_after(subscription, 33)

    def test_a_part_replaced_by_a_later_cheque_during_the_pause_moves_the_date_once(self):
        subscription, invoice = self.overdue(4)
        early = self.cheque_of(invoice, dated=20, amount=300.0)
        self.cheque_of(invoice, dated=30)
        self.go_to(10)
        self.unallocate(early)
        self.cheque_of(invoice, dated=40)
        self.go_to(10)
        self.assert_grace_ends(subscription, 33)

    def test_a_card_for_a_part_and_a_cheque_for_the_rest_pause_and_the_collection_pays(self):
        subscription, invoice = self.overdue(4)
        self.register_payment(invoice, amount=300.0)
        self.assert_grace_ends(subscription, GRACE_END)
        cheque = self.cheque_of(invoice, dated=20)
        self.go_to(12)
        self.assert_grace_ends(subscription, 23)
        self.go_to(20)
        self.collect(cheque)
        self.assertFalse(subscription.grace_ends_on)
        self.assert_paid_once(subscription, invoice)

    def test_a_deposit_changes_nothing_and_a_late_collection_still_pays(self):
        subscription, invoice = self.overdue(4)
        cheque = self.cheque_of(invoice, dated=20)
        self.go_to(21)
        self.assert_grace_ends(subscription, 23)
        deposit = self.env['account.check.deposit'].create({
            'company_id': self.company.id, 'deposit_date': self.today, 'journal_id': self.receiving.id, 'bank_journal_id': self.bank.id,
        })
        deposit._liwan_edit_batch({}, cheque)
        deposit.validate_deposit()
        self.go_to(22)
        self.assert_grace_ends(subscription, 23)
        self.bank_match(deposit._liwan_deposit_counterpart())
        self.assert_paid_once(subscription, invoice)

    def test_a_card_moves_no_deadline(self):
        subscription, invoice = self.overdue(4)
        self.register_payment(invoice, amount=300.0)
        self.assert_grace_ends(subscription, GRACE_END)
        self.register_payment(invoice)
        self.assertFalse(subscription.charge_ids.liwan_clock_resumes_on)
        self.assert_paid_once(subscription, invoice)

    def test_the_next_period_starts_a_clock_of_its_own(self):
        """A card pays while the cheque's date is still far away: nothing of that pause reaches the renewal."""
        subscription, invoice = self.overdue(4)
        cheque = self.cheque_of(invoice, dated=60)
        self.unallocate(cheque)
        self.register_payment(invoice)
        self.assertEqual(subscription.status, 'active')
        renewal = (subscription.renewal_date - self.START).days
        self.go_to(renewal)
        self.assertEqual((subscription.status, subscription.grace_ends_on), ('active', self.on_day(renewal + GRACE_END)))


@tagged('post_install', '-at_install', 'liwan')
class TestSuspensionPause(PauseCase):

    def test_a_cheque_after_the_suspension_moves_its_end_and_lifts_nothing(self):
        subscription, invoice = self.overdue(0)
        self.go_to(7)
        end = 7 + SUSPENSION_DAYS - 1
        self.assertEqual((subscription.status, subscription.suspension_ends_on), ('suspended', self.on_day(end)))
        self.go_to(10)
        cheque = self.cheque_of(invoice, dated=40)
        self.assertEqual((subscription.status, subscription.suspension_ends_on), ('suspended', self.on_day(end + 31)))
        for offset in (35, end + 1, 40):
            self.go_to(offset)
            self.assertEqual(subscription.status, 'suspended')
            self.assertEqual(self.told(subscription, 'suspended', 'suspension_ending', 'ended'), [end])
        self.today = self.on_day(40)
        cheque._liwan_bounce_cheque(self.today, 'Returned')
        self.go_to(40)
        self.assertEqual(subscription.suspension_ends_on, self.on_day(end + 30))
        self.assertEqual(self.told(subscription, 'suspended'), [end, end + 30])
        self.go_to(end + 30)
        self.assertEqual(subscription.status, 'suspended')
        self.go_to(end + 31)
        self.assertEqual(subscription.status, 'ended')

    def test_a_paused_subscription_gives_the_outside_nothing_that_says_suspended(self):
        """What leaves for the control plane is the status and the revision of a snapshot, and no event is emitted."""
        subscription, invoice = self.overdue(4)
        events = self.env['liwan.integration.event'].search_count([])
        before = (subscription.status, subscription.revision)
        self.cheque_of(invoice, dated=25)
        for offset in (7, 8, 25, 26, 28):
            self.go_to(offset)
            self.assertEqual((subscription.status, subscription.revision), before)
        self.assertNotIn('status', self.log_kinds(subscription))
        self.assertEqual(self.told(subscription, 'suspended', 'suspension_ending', 'ended'), [])
        self.assertEqual(self.env['liwan.integration.event'].search_count([]), events)
        self.go_to(29)
        self.assertEqual((subscription.status, subscription.revision), ('suspended', before[1] + 1))


@tagged('post_install', '-at_install', 'liwan')
class TestWhoPauses(PauseCase):

    branch_user = test_cheques.TestWhoCollectsACheque.branch_user
    branch_billed = test_cheques.TestWhoCollectsACheque.branch_billed

    def stored(self, subscription):
        """Everything a clock could write."""
        self.env.invalidate_all()
        return (
            subscription.status, subscription.grace_ends_on, subscription.revision, subscription.write_date,
            subscription.charge_ids.liwan_clock_resumes_on, subscription.charge_ids.liwan_suspension_resumes_on,
            subscription.charge_ids.write_date, len(subscription.log_ids),
            self.env['liwan.subscription.notice'].search_count([('subscription_id', '=', subscription.id)]),
        )

    def record_through_finance(self, user, invoice, journal, dated=25):
        """``user`` records the cheque of ``invoice``, postdated to day ``dated``, through the Finance route."""
        response = self.api_as(user, 'POST', CHEQUES, {
            'invoice_ids': invoice.ids, 'amount': invoice.amount_residual, 'payment_date': str(self.today), 'journal_id': journal.id,
            'cheque_number': 'CH-77', 'cheque_bank_name': 'Drawer Bank', 'maturity_date': str(self.on_day(dated)),
        })
        self.assertEqual(response.status_code, 201, response.text)
        self.env.invalidate_all()

    def test_a_clerk_without_subscriptions_rights_records_the_cheque_and_the_clock_waits(self):
        clerk = self.custom_user('subs_pause_clerk', PAYMENTS_CLERK)
        subscription, invoice = self.overdue(4)
        self.assertFalse(self.env['liwan.access.service']._liwan_has_capability(clerk, 'subscriptions.read'))
        self.record_through_finance(clerk, invoice, self.receiving)
        self.assert_grace_ends(subscription, 28)

    def branch_clerk(self, branch):
        """A Finance user of ``branch`` only, and the journal of the branch that receives cheques."""
        self.env['liwan.finance.settings']._liwan_ensure(branch).write({'module_cheques': True, 'cheques_postdated': 'on'})
        journal = self.env['account.journal'].with_company(branch)._liwan_setup_cheque_journal()
        return self.branch_user(branch, 'subs_pause_branch', FINANCE_ACCOUNTANT), journal

    def timers_asked(self):
        """How many times the timers were asked to run at once."""
        cron = self.env.ref('liwan_subscriptions.ir_cron_liwan_subscriptions_timers')
        return self.env['ir.cron.trigger'].search_count([('cron_id', '=', cron.id)])

    def test_a_clerk_of_the_branch_records_the_cheque_of_the_branch(self):
        branch, subscription, invoice = self.branch_billed()
        self.go_to(4, billing=False)
        clerk, journal = self.branch_clerk(branch)
        asked = self.timers_asked()
        self.record_through_finance(clerk, invoice, journal)
        self.assert_grace_ends(subscription, 28)
        self.assertEqual(self.timers_asked(), asked)

    def test_a_clerk_of_the_branch_beside_a_cheque_of_the_parent_asks_the_timers_to_pause(self):
        """The clerk may not read the parent's cheque: the clock is left to the timers, which are asked to run at once."""
        branch, subscription, invoice = self.branch_billed()
        self.go_to(4, billing=False)
        self.cheque_of(invoice, dated=20, amount=300.0)
        clerk, journal = self.branch_clerk(branch)
        asked = self.timers_asked()
        self.record_through_finance(clerk, invoice, journal)
        self.assert_grace_ends(subscription, GRACE_END)
        self.assertEqual(self.timers_asked(), asked + 1)
        self.go_to(4)
        self.assert_grace_ends(subscription, 23)

    def test_a_cheque_for_an_older_invoice_leaves_the_clock_of_the_period_that_is_due(self):
        """Period one was covered by hand and its invoice is still open; period two waits for a cheque of the parent company,
        which the clerk of the branch may not read."""
        branch, subscription, older = self.branch_billed()
        self.go_to(0, billing=False)
        subscription._liwan_manual_settle('agreed', 'activate', *billing_period(subscription.founding_ends_on))
        self.go_to(31)
        invoice = self.invoices_of(subscription) - older
        self.cheque_of(invoice, dated=50)
        ends_on = subscription.grace_ends_on
        self.assertEqual(ends_on, self.on_day(57))
        clerk, journal = self.branch_clerk(branch)
        self.record_through_finance(clerk, older, journal, dated=45)
        self.assertIn(older.payment_state, ('paid', 'in_payment'))
        self.assertEqual(subscription.grace_ends_on, ends_on)
        self.go_to(31)
        self.assertEqual(subscription.grace_ends_on, ends_on)

    def test_a_clerk_of_the_bank_only_allocates_the_cheque_and_the_clock_waits(self):
        clerk = self.custom_user('subs_pause_bank', ['finance.bank.read', 'finance.bank.manage'])
        subscription, invoice = self.overdue(4)
        cheque = self.cheque_of(invoice, dated=25)
        self.unallocate(cheque)
        self.go_to(4)
        self.assert_grace_ends(subscription, GRACE_END)
        (self.receivable(invoice) | self.receivable(cheque.move_id)).with_user(clerk).reconcile()
        self.env.invalidate_all()
        self.assert_grace_ends(subscription, 28)

    def test_a_payer_who_may_not_write_the_subscription_is_not_refused_and_the_run_pauses(self):
        """The invoicing group normally carries the technical right to report; without it the cheque is recorded all the same."""
        billing = self.env.ref('liwan_subscriptions.group_subscriptions_billing')
        self.env.ref('account.group_account_invoice').implied_ids = [Command.unlink(billing.id)]
        clerk = self.custom_user('subs_pause_no_rights', PAYMENTS_CLERK)
        subscription, invoice = self.overdue(4)
        self.assertFalse(subscription.with_user(clerk).has_access('write'))
        before, asked = self.stored(subscription), self.timers_asked()
        self.record_through_finance(clerk, invoice, self.receiving)
        self.assertEqual((self.stored(subscription), self.timers_asked()), (before, asked + 1))
        self.go_to(4)
        self.assert_grace_ends(subscription, 28)

    def test_a_cheque_left_to_the_timers_pauses_the_clock_in_the_pass_that_goes_on(self):
        """The run is in the middle of its pass and the subscription had its turn already."""
        billing = self.env.ref('liwan_subscriptions.group_subscriptions_billing')
        self.env.ref('account.group_account_invoice').implied_ids = [Command.unlink(billing.id)]
        clerk = self.custom_user('subs_pause_after_turn', PAYMENTS_CLERK)
        subscription, invoice = self.overdue(4)
        started = subscription._liwan_pass_start()
        self.patch(type(subscription), '_liwan_pass_start', lambda model: started)
        self.go_to(4, billing=False)
        self.record_through_finance(clerk, invoice, self.receiving)
        self.assert_grace_ends(subscription, GRACE_END)
        self.go_to(4, billing=False)
        self.assert_grace_ends(subscription, 28)

    def test_a_seller_without_finance_rights_acts_during_the_pause(self):
        subscription, invoice = self.overdue(4)
        self.cheque_of(invoice, dated=25)
        self.today = self.on_day(10)
        subscription.with_user(self.manager)._liwan_edit({'admin_name': 'Noura'}, 'new administrator')
        self.env.invalidate_all()
        self.assert_grace_ends(subscription, 28)
        self.assertEqual(self.told(subscription, 'payment_overdue'), [GRACE_END])

    def test_a_read_only_tenant_is_written_nothing_and_its_pause_ends_when_it_is_active_again(self):
        profile = self.env.ref('liwan_platform.tenant_profile').with_context(**{OPERATOR_CONTEXT: True})
        subscription, invoice = self.overdue(4)
        self.cancel(self.cheque_of(invoice, dated=25))
        before = self.stored(subscription)
        profile.write({'status': 'suspended', 'suspension_reason': 'non_payment'})
        for offset in (4, 5, 9):
            self.go_to(offset)
            self.assertEqual(self.stored(subscription), before)
        profile.write({'status': 'active'})
        self.go_to(10)
        self.assert_grace_ends(subscription, 12)
