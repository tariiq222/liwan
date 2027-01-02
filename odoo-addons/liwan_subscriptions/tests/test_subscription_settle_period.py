# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A manual settlement names the period it means: only that period is settled, and any other request writes nothing."""
from datetime import date, timedelta

from odoo.tests import tagged

from .common import (
    SUBSCRIPTIONS,
    SubscriptionEventsCase,
    billing_period,
    period_json,
    refusal_json,
)

# Every row a settlement could write, by table: the ones of the subscription, and the outbox of the company.
OWN_ROWS = {
    'liwan_subscription': 'id = %s',
    'liwan_subscription_line': 'subscription_id = %s',
    'liwan_subscription_charge': 'subscription_id = %s',
    'liwan_subscription_charge_line': 'charge_id IN (SELECT id FROM liwan_subscription_charge WHERE subscription_id = %s)',
    'liwan_subscription_log': 'subscription_id = %s',
    'liwan_subscription_notice': 'subscription_id = %s',
}
OUTBOX = ('liwan_integration_event', 'liwan_integration_delivery')


class SettlePeriodCase(SubscriptionEventsCase):

    def rows(self, subscription):
        """The stored rows by table, whole: the clock fields, the charges, the log, the notices and the events."""
        self.env.flush_all()
        cr = self.env.cr
        found = {}
        for table, where in OWN_ROWS.items():
            cr.execute(f'SELECT to_jsonb(t) FROM {table} t WHERE {where} ORDER BY id', (subscription.id,))
            found[table] = [row[0] for row in cr.fetchall()]
        for table in OUTBOX:
            cr.execute(f'SELECT to_jsonb(t) FROM {table} t ORDER BY id')
            found[table] = [row[0] for row in cr.fetchall()]
        self.assertTrue(found['liwan_subscription'] and found['liwan_subscription_log'] and found['liwan_integration_event'])
        return found

    def assert_rows(self, subscription, before):
        """Nothing was written since ``before``, table by table."""
        self.env.invalidate_all()
        after = self.rows(subscription)
        for table, rows in before.items():
            self.assertEqual(after[table], rows, table)

    def settle(self, subscription, action, period, expect=200, **extra):
        body = {'reason': 'cheque', **period_json(period), **extra}
        answer = self.call(self.activate_only, 'POST', f'{SUBSCRIPTIONS}/{subscription.id}/{action}', body, expect=expect)
        self.env.invalidate_all()
        return answer

    def assert_refused(self, subscription, action, period, reason, covered):
        """The request is a 409 whose details are exactly ``reason``, the requested ``period`` and ``covered``, the one a
        settlement would cover now (None when both actions are refused), and it writes nothing."""
        before = self.rows(subscription)
        body = self.settle(subscription, action, period, expect=409)
        self.assertEqual((body['code'], body['details']), ('conflict', refusal_json(reason, period, covered)))
        self.assert_rows(subscription, before)

    def assert_changed(self, subscription, action, period, covered):
        self.assert_refused(subscription, action, period, 'period_changed', covered)

    def shown(self, subscription):
        """The period the detail shows, as the request sends it."""
        return self.call(self.reader, 'GET', f'{SUBSCRIPTIONS}/{subscription.id}')['settle_period']

    def last_charge(self, subscription):
        charge = subscription.charge_ids.sorted('sequence')[-1]
        return charge.settlement, (charge.period_start, charge.period_end)

    # ---- every state a manual settlement is allowed in: ``(subscription, action, the period it covers)`` ----

    def founding(self, invoiced=False, days=0, cycle='monthly'):
        """A founding subscription ``days`` after its first billing day."""
        subscription = self.make(cycle=cycle, founding_in=0)
        if invoiced:
            self.bill(subscription)
        self.today = self.day(days)
        return subscription

    def activate_founding(self, invoiced=False, days=0):
        return self.founding(invoiced, days), 'activate', billing_period(self.START)

    def activate_founding_voided(self):
        subscription = self.make(founding_in=0)
        subscription._liwan_report_invoice_voided(self.bill(subscription).invoice_id)
        return subscription, 'activate', billing_period(self.today)

    def activate_founding_lapsed(self, invoiced=False):
        return self.founding(invoiced, days=45), 'activate', billing_period(self.today)

    def activate_founding_late_in_a_long_period(self):
        """The grace clock never ran: the first step only starts it, so the calendar holds."""
        return self.founding(days=45, cycle='yearly'), 'activate', billing_period(self.START, months=12)

    def activate_suspension_due(self, invoiced=False, subscription=None):
        """The grace is over and the hourly run has not suspended the subscription yet: the action does it first."""
        subscription = subscription or self.founding(invoiced)
        subscription._liwan_settle_timers()
        self.today = self.day(1, subscription.grace_ends_on)
        return subscription, 'activate', billing_period(self.today)

    def activate_suspended(self, invoiced=False):
        subscription, action, covered = self.activate_suspension_due(invoiced)
        subscription._liwan_settle_timers()
        self.assertEqual(subscription.status, 'suspended')
        return subscription, action, covered

    def cover(self, invoiced=False, days=0):
        """An active subscription ``days`` after the first day of its second, unpaid period."""
        subscription = self.active()
        self.today = subscription.renewal_date
        if invoiced:
            self.bill(subscription)
        self.today = self.day(days)
        return subscription, 'cover', billing_period(subscription.founding_ends_on, 1)

    def cover_last_day(self, invoiced=False):
        subscription, action, covered = self.cover(invoiced)
        self.today = covered[1]
        return subscription, action, covered

    def cover_lapsed(self, invoiced=False):
        subscription, action, second = self.cover(invoiced)
        self.today = self.day(1, second[1])
        return subscription, action, billing_period(self.today)

    def activate_active_suspension_due(self, invoiced=False):
        return self.activate_suspension_due(subscription=self.cover(invoiced)[0])

    def cover_invoiced_in_advance(self):
        subscription = self.active()
        self.today = self.day(-10, subscription.renewal_date)
        self.bill(subscription)
        self.today = subscription.renewal_date
        return subscription, 'cover', billing_period(subscription.founding_ends_on, 1)

    def allowed(self):
        """``(name, subscription, action, covered)`` for every state above, each on its own day."""
        builders = {
            'founding, invoice voided': self.activate_founding_voided,
            'founding, late in a long period': self.activate_founding_late_in_a_long_period,
            'active, invoiced in advance': self.cover_invoiced_in_advance,
        }
        for name, build in (
            ('founding', self.activate_founding), ('founding, days late', lambda invoiced: self.activate_founding(invoiced, 5)),
            ('founding, period over', self.activate_founding_lapsed), ('founding, suspension due', self.activate_suspension_due),
            ('active, suspension due', self.activate_active_suspension_due),
            ('suspended', self.activate_suspended), ('active, first day', self.cover),
            ('active, in the period', lambda invoiced: self.cover(invoiced, 5)), ('active, last day', self.cover_last_day),
            ('active, period over', self.cover_lapsed),
        ):
            builders[name] = lambda build=build: build(False)
            builders[f'{name}, invoiced'] = lambda build=build: build(True)
        for name, build in builders.items():
            self.today = self.START
            yield (name, *build())


@tagged('post_install', '-at_install', 'liwan')
class TestTheSettledPeriodIsTheShownOne(SettlePeriodCase):

    def test_in_every_state_the_shown_the_reported_and_the_settled_period_are_one(self):
        for name, subscription, action, covered in self.allowed():
            with self.subTest(state=name):
                before = self.rows(subscription)
                self.assertEqual(self.shown(subscription), period_json(covered))
                self.assert_rows(subscription, before)
                start, end = covered
                one = timedelta(days=1)
                for named in ((start - one, end), (start + one, end), (start, end - one), (start, end + one), (end + one, end + one)):
                    self.assert_changed(subscription, action, named, covered)
                charges = len(subscription.charge_ids.filtered('settlement'))
                answer = self.settle(subscription, action, covered)
                self.assertEqual((answer['status'], answer['paid_until']), ('active', end.isoformat()))
                self.assertEqual(self.last_charge(subscription), ('manual', covered))
                self.assertEqual(len(subscription.charge_ids), charges + 1)
                # The same request again settles nothing: the coverage lasts, so there is no period to settle.
                following = billing_period(
                    subscription.anchor_date or subscription.founding_ends_on, 2 if action == 'cover' and not subscription.anchor_date else 1,
                    months=12 if subscription.cycle == 'yearly' else 1,
                )
                self.assertEqual(following[0], subscription.renewal_date)
                again = 'not_activatable' if action == 'activate' else 'nothing_due'
                self.assertIsNone(answer['settle_period'])
                self.assert_refused(subscription, action, covered, again, None)
                # Nor once the next period is due.
                self.today = following[0]
                self.assertEqual(self.shown(subscription), period_json(following))
                self.assert_changed(subscription, 'cover', covered, following)

    def test_a_period_is_shown_from_the_day_it_is_due_until_it_is_paid(self):
        subscription = self.make()
        first = billing_period(subscription.founding_ends_on)
        self.assertIsNone(self.shown(subscription))
        charge = self.bill(subscription)
        self.assertIsNone(self.shown(subscription))
        self.today = first[0]
        self.assertEqual(self.shown(subscription), period_json(first))
        subscription._liwan_report_invoice_paid(charge.invoice_id)
        self.assertIsNone(self.shown(subscription))
        self.today = first[1]
        self.assertIsNone(self.shown(subscription))
        self.today = self.day(1)
        self.assertEqual(self.shown(subscription), period_json(billing_period(first[0], 1)))

    def test_the_list_does_not_carry_the_period(self):
        self.make()
        for item in self.call(self.reader, 'GET', SUBSCRIPTIONS)['items']:
            self.assertNotIn('settle_period', item)


@tagged('post_install', '-at_install', 'liwan')
class TestThePageAndTheActionsAgree(SettlePeriodCase):
    """Every state of a subscription, due timer steps included: the detail shows a period exactly when one of the two
    actions accepts it, and shows the same one before and after the hourly run performs the due step."""

    def setUp(self):
        super().setUp()
        self.linked = False
        case = self
        self.patch(type(self.env['liwan.subscription']), '_liwan_invoicing_linked', lambda record: case.linked)

    def free_lines(self, **line):
        return [{'product_id': self.crm.id, 'quantity': 1, 'unit_price': 0.0, **line}]

    def free_first_period(self, days=0):
        """A first period with nothing to bill, ``days`` after its first day and not settled by the hourly run yet."""
        lines = self.free_lines(unit_price=100.0, free_until=billing_period(self.START)[1])
        subscription = self.make(founding_in=0, lines=lines if not days else self.free_lines())
        self.today = self.day(days)
        return subscription

    def free_next_period(self, days=0):
        subscription = self.active()
        subscription._liwan_set_lines(self.free_lines(), 'free from now on', expected_revision=subscription.revision, expected_lines=subscription._liwan_reviewed_lines())
        self.today = self.day(days, subscription.renewal_date)
        return subscription

    def billed(self, subscription):
        self.bill(subscription)
        return subscription

    def stopped(self, subscription, end_due=False):
        subscription._liwan_stop_renewal('leaving')
        if end_due:
            self.today = self.day(1, subscription._liwan_coverage_end())
        return subscription

    def ended(self, invoiced):
        subscription = self.founding(invoiced)
        subscription._liwan_end('left')
        return subscription

    def suspension_over(self):
        subscription = self.activate_suspended()[0]
        self.today = self.day(1, subscription.suspension_ends_on)
        return subscription

    def misfit(self, subscription, assignment, table, where):
        self.env.flush_all()
        self.env.cr.execute(f'UPDATE {table} SET {assignment} WHERE {where} = %s', (subscription.id,))
        self.env.invalidate_all()
        return subscription

    def grace_running(self):
        subscription = self.cover()[0]
        subscription._liwan_settle_timers()
        self.assertTrue(subscription.grace_ends_on)
        return subscription

    def awaiting_invoice(self):
        self.linked = True
        return self.cover()[0]

    def suspended_with_nothing_to_bill(self):
        """The invoice was voided after the lines became free: a suspended subscription has no timer step for that."""
        subscription = self.active()
        self.today = subscription.renewal_date
        charge = self.bill(subscription)
        subscription._liwan_set_lines(self.free_lines(), 'free from now on', expected_revision=subscription.revision, expected_lines=subscription._liwan_reviewed_lines())
        self.activate_suspension_due(subscription=subscription)
        subscription._liwan_settle_timers()
        subscription._liwan_report_invoice_voided(charge.invoice_id)
        self.assertEqual(subscription.status, 'suspended')
        return subscription

    def refused_states(self):
        """The states both actions refuse, by name."""
        return {
            'founding': self.make,
            'founding, invoiced in advance': lambda: self.billed(self.make()),
            'founding, renewal stopped': lambda: self.stopped(self.make()),
            'founding, end due': lambda: self.stopped(self.make(), end_due=True),
            'founding, free first period due': self.free_first_period,
            'founding, free first period over': lambda: self.free_first_period(45),
            'active': self.active,
            'active, invoiced in advance': lambda: self.billed(self.active()),
            'active, renewal stopped': lambda: self.stopped(self.active()),
            'active, end due': lambda: self.stopped(self.active(), end_due=True),
            'active, free period due': self.free_next_period,
            'active, free period over': lambda: self.free_next_period(45),
            'active, charge not the next period': lambda: self.misfit(
                self.cover(True)[0], 'period_end = period_end + 1', 'liwan_subscription_charge', 'settlement IS NULL AND subscription_id',
            ),
            'active, paid-until day ends no period': lambda: self.misfit(
                self.cover()[0], 'paid_until = paid_until - 3', 'liwan_subscription', 'id',
            ),
            'suspended, end due': self.suspension_over,
            'ended': lambda: self.ended(False),
            'ended, invoiced': lambda: self.ended(True),
        }

    def accepted_states(self):
        """The states one action accepts beyond ``allowed()``: ``(subscription, action)`` by name."""
        return {
            'active, grace running': lambda: (self.grace_running(), 'cover'),
            'active, waiting for its invoice': lambda: (self.awaiting_invoice(), 'cover'),
            'suspended, nothing to bill': lambda: (self.suspended_with_nothing_to_bill(), 'activate'),
        }

    def states(self):
        """``(name, subscription, the action that is accepted or None)`` for every state, each on its own day."""
        for name, subscription, action, _covered in self.allowed():
            yield name, subscription, action
        for name, build in self.accepted_states().items():
            self.today, self.linked = self.START, False
            yield (name, *build())
        for name, build in self.refused_states().items():
            self.today, self.linked = self.START, False
            yield name, build(), None

    def request(self, subscription, action, shown, expect):
        return self.call(
            self.activate_only, 'POST', f'{SUBSCRIPTIONS}/{subscription.id}/{action}', {'reason': 'cheque', **shown}, expect=expect,
        )

    def test_a_period_is_shown_exactly_when_an_action_accepts_it(self):
        wrong = period_json(billing_period(self.START - timedelta(days=400)))
        for name, subscription, accepted in self.states():
            with self.subTest(state=name):
                before = self.rows(subscription)
                shown = self.shown(subscription)
                self.assert_rows(subscription, before)
                self.assertEqual(shown is not None, accepted is not None)
                covered = shown or {'period_start': None, 'period_end': None}
                # Naming another period, or the shown one through the other action, is refused with the shown one.
                for action in ('activate', 'cover'):
                    for named in filter(None, (wrong, shown)):
                        if action == accepted and named == shown:
                            continue
                        details = self.request(subscription, action, named, 409)['details']
                        self.assertEqual({key: details[key] for key in covered}, covered)
                        self.assertEqual(details['reason'] == 'period_changed', action == accepted)
                self.assert_rows(subscription, before)
                if accepted:
                    answer = self.request(subscription, accepted, shown, 200)
                    self.assertEqual((answer['status'], answer['paid_until']), ('active', shown['period_end']))
                    self.env.invalidate_all()
                    settled = self.last_charge(subscription)
                    self.assertEqual((settled[0], period_json(settled[1])), ('manual', shown))

    def test_the_hourly_run_does_not_change_the_shown_period(self):
        refused = self.refused_states()
        for step, build in (
            ('settle_free', refused['founding, free first period due']),
            ('settle_free', refused['founding, free first period over']),
            ('settle_free', refused['active, free period due']),
            ('settle_free', refused['active, free period over']),
            ('suspend', lambda: self.activate_suspension_due()[0]),
            ('suspend', lambda: self.activate_active_suspension_due(True)[0]),
            ('end_unrenewed', refused['founding, end due']),
            ('end_unrenewed', refused['active, end due']),
            ('end_suspension', refused['suspended, end due']),
            ('period_mismatch', refused['active, paid-until day ends no period']),
            ('start_grace', self.founding),
            ('start_grace', lambda: self.cover(True)[0]),
            ('await_invoice', self.awaiting_invoice),
        ):
            self.today, self.linked = self.START, False
            subscription = build()
            with self.subTest(step=step, state=subscription.status):
                shown = self.shown(subscription)
                self.assertEqual(subscription._liwan_settle_timers(), [(subscription, step)])
                self.env.flush_all()
                self.assertEqual(self.shown(subscription), shown)


@tagged('post_install', '-at_install', 'liwan')
class TestAStaleRequestSettlesNothing(SettlePeriodCase):

    def test_a_cover_opened_on_the_last_day_and_confirmed_after_midnight_is_refused(self):
        for invoiced in (False, True):
            with self.subTest(invoiced=invoiced):
                self.today = self.START
                subscription, _action, second = self.cover_last_day(invoiced)
                self.assertEqual(self.shown(subscription), period_json(second))
                self.today = self.day(1)
                self.assert_changed(subscription, 'cover', second, billing_period(self.today))

    def test_an_activation_of_a_suspended_subscription_confirmed_after_midnight_is_refused(self):
        subscription, action, covered = self.activate_suspended()
        self.today = self.day(1)
        self.assert_changed(subscription, action, covered, billing_period(self.today))

    def test_a_retry_after_midnight_of_a_cover_done_on_the_last_day_covers_nothing_more(self):
        subscription, action, second = self.cover_last_day()
        self.settle(subscription, action, second)
        self.today = self.day(1)
        self.assert_changed(subscription, action, second, billing_period(subscription.founding_ends_on, 2))

    def test_a_cycle_changed_since_the_page_was_opened_is_refused_though_the_period_starts_the_same_day(self):
        subscription = self.founding()
        monthly = billing_period(self.today)
        self.assertEqual(self.shown(subscription), period_json(monthly))
        subscription._liwan_change_cycle('yearly', {self.crm.id: 1200.0, self.desk.id: 480.0}, 'annual deal')
        self.assert_changed(subscription, 'activate', monthly, billing_period(self.today, months=12))

    def test_a_first_billing_day_moved_since_the_page_was_opened_is_refused_with_the_new_period(self):
        subscription = self.make(founding_in=5)
        seen = billing_period(subscription.founding_ends_on)
        subscription._liwan_set_founding_end(self.day(2), 'sooner')
        self.today = seen[0]
        self.assert_changed(subscription, 'activate', seen, billing_period(subscription.founding_ends_on))


@tagged('post_install', '-at_install', 'liwan')
class TestTheStateRefusalsComeFirst(SettlePeriodCase):

    def test_a_state_that_does_not_allow_the_action_is_named_before_the_period(self):
        wrong = billing_period(self.START - timedelta(days=400))
        founding = self.make()
        self.assert_refused(founding, 'cover', wrong, 'not_active', None)
        self.assert_refused(founding, 'activate', wrong, 'founding_not_ended', None)
        self.today = founding.founding_ends_on
        self.assert_refused(founding, 'cover', wrong, 'not_active', billing_period(self.today))
        self.today = self.START
        active = self.active()
        self.assert_refused(active, 'cover', wrong, 'nothing_due', None)
        self.assert_refused(active, 'activate', wrong, 'not_activatable', None)
        self.today = active.renewal_date
        self.assert_refused(active, 'activate', wrong, 'not_activatable', billing_period(active.founding_ends_on, 1))

    def test_a_suspended_subscription_names_its_period_and_an_ended_one_none(self):
        suspended, _action, covered = self.activate_suspended()
        self.assert_refused(suspended, 'cover', covered, 'not_active', covered)
        self.today = self.START
        due, _action, covered = self.activate_suspension_due()
        self.assert_refused(due, 'cover', covered, 'not_active', covered)
        self.today = self.START
        ended = self.make(founding_in=0)
        invoiced = self.make(founding_in=0)
        self.bill(invoiced)
        for subscription in (ended, invoiced):
            subscription._liwan_end('left')
            self.assert_nothing_to_cover(subscription, billing_period(self.today))

    def assert_nothing_to_cover(self, subscription, period):
        """The detail shows no period and both actions, naming ``period``, are refused with none."""
        self.assertIsNone(self.shown(subscription))
        self.assert_refused(subscription, 'activate', period, 'not_activatable', None)
        self.assert_refused(subscription, 'cover', period, 'not_active', None)

    def test_an_end_that_is_due_and_not_performed_leaves_nothing_to_cover(self):
        founding = self.make()
        founding._liwan_stop_renewal('leaving')
        first = billing_period(founding.founding_ends_on)
        self.today = first[0]
        self.assert_nothing_to_cover(founding, first)
        self.assertEqual(founding.status, 'founding')
        self.today = self.START
        active = self.active()
        active._liwan_stop_renewal('leaving')
        second = billing_period(active.founding_ends_on, 1)
        self.today = second[0]
        self.assert_nothing_to_cover(active, second)
        self.assertEqual(active.status, 'active')
        self.today = self.START
        suspended, _action, _covered = self.activate_suspended()
        self.today = suspended.suspension_ends_on
        self.assertEqual(self.shown(suspended), period_json(billing_period(self.today)))
        self.today = self.day(1)
        self.assert_nothing_to_cover(suspended, billing_period(self.today))
        self.assertEqual(suspended.status, 'suspended')

    def test_a_charge_that_does_not_follow_the_coverage_stays_a_mismatch_and_writes_nothing(self):
        subscription, action, second = self.cover(invoiced=True)
        self.env.cr.execute(
            'UPDATE liwan_subscription_charge SET period_end = period_end + 1 WHERE subscription_id = %s AND settlement IS NULL',
            (subscription.id,),
        )
        self.env.invalidate_all()
        charged = (second[0], second[1] + timedelta(days=1))
        for named in (charged, second, billing_period(self.START)):
            self.assert_refused(subscription, action, named, 'period_mismatch', None)
        self.assertIsNone(self.shown(subscription))

    def test_a_paid_until_day_that_ends_no_period_shows_none_and_stays_a_mismatch(self):
        subscription = self.active()
        self.env.cr.execute('UPDATE liwan_subscription SET paid_until = paid_until - 3 WHERE id = %s', (subscription.id,))
        self.env.invalidate_all()
        self.today = self.day(1, subscription.paid_until)
        self.assertIsNone(self.shown(subscription))
        self.assert_refused(subscription, 'cover', billing_period(self.today), 'period_mismatch', None)


@tagged('post_install', '-at_install', 'liwan')
class TestAFirstBillingDayAtTheEndOfTheCalendar(SettlePeriodCase):
    LAST = date.max

    def assert_no_period(self, subscription):
        self.assertIsNone(self.shown(subscription))
        named = billing_period(self.today)
        self.assert_refused(subscription, 'activate', named, 'founding_not_ended', None)
        self.assert_refused(subscription, 'cover', named, 'not_active', None)

    def test_it_is_created_and_there_is_no_period_to_settle(self):
        for cycle in ('monthly', 'yearly'):
            with self.subTest(cycle=cycle):
                body = self.call(self.manager, 'POST', SUBSCRIPTIONS, {
                    'customer_id': self.new_party().id, 'lines': self.default_lines(), 'admin_name': 'Sara',
                    'admin_login': 'sara@rowad.example.sa', 'cycle': cycle, 'founding_ends_on': self.LAST.isoformat(),
                })
                self.assertEqual((body['founding_ends_on'], body['settle_period']), (self.LAST.isoformat(), None))
                self.assert_no_period(self.env['liwan.subscription'].browse(body['id']))

    def test_the_first_billing_day_moves_there(self):
        for cycle in ('monthly', 'yearly'):
            with self.subTest(cycle=cycle):
                subscription = self.make(cycle=cycle)
                body = self.call(self.manager, 'POST', f'{SUBSCRIPTIONS}/{subscription.id}/founding-end', {
                    'reason': 'free for good', 'founding_ends_on': self.LAST.isoformat(),
                })
                self.env.invalidate_all()
                self.assertEqual((body['founding_ends_on'], body['settle_period']), (self.LAST.isoformat(), None))
                self.assert_no_period(subscription)

    def test_nothing_is_billed_and_the_seller_is_not_alerted(self):
        subscription = self.make(founding_in=(self.LAST - self.today).days)
        before = self.rows(subscription)
        for ahead in (False, True):
            self.assertIsNone(subscription._liwan_due_charge(self.today, ahead))
            self.assertEqual(subscription._liwan_due_charges(self.today, ahead), [])
        self.assertIsNone(subscription._liwan_next_invoice_on())
        self.assertEqual(subscription._liwan_settle_timers(), [])
        self.assert_rows(subscription, before)


@tagged('post_install', '-at_install', 'liwan')
class TestThePeriodIsRequired(SettlePeriodCase):

    def settleable(self):
        founding = self.founding()
        active, _action, second = self.cover()
        return ((founding, 'activate', billing_period(founding.founding_ends_on)), (active, 'cover', second))

    def test_a_missing_or_malformed_day_is_422_on_its_key_and_writes_nothing(self):
        malformed = (
            None, '', 'soon', '2027-13-40', '2027-2-24', f'{self.today}T00:00:00', f'{self.today} 00:00', 20270224, True, [], {},
            '2026-W52-4', '2026W524', '2026-360', '20261231',
        )
        for subscription, action, period in self.settleable():
            before = self.rows(subscription)
            body = {'reason': 'cheque', **period_json(period)}
            for key in ('period_start', 'period_end'):
                missing = {name: value for name, value in body.items() if name != key}
                for bad in (missing, *({**body, key: value} for value in malformed)):
                    with self.subTest(action=action, body=bad):
                        answer = self.call(self.activate_only, 'POST', f'{SUBSCRIPTIONS}/{subscription.id}/{action}', bad, expect=422)
                        self.assertEqual((answer['code'], answer['field']), ('invalid', key))
                        if key in bad:
                            self.assertEqual(answer['message'], f'{key} must be YYYY-MM-DD')
            self.assert_rows(subscription, before)

    def test_the_body_takes_no_other_key(self):
        subscription, action, second = self.cover()
        answer = self.settle(subscription, action, second, expect=422, amount=700)
        self.assertEqual((answer['code'], answer['field']), ('invalid', 'amount'))

    def test_a_caller_of_the_method_that_does_not_name_both_days_fails(self):
        for subscription, mode, period in self.settleable():
            before = self.rows(subscription)
            for named in ((), period[:1]):
                with self.subTest(mode=mode, named=named), self.assertRaises(TypeError):
                    subscription._liwan_manual_settle('cheque', mode, *named)
            self.assert_rows(subscription, before)
