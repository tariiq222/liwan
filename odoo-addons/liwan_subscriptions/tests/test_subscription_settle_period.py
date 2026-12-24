# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A manual settlement names the period it means: only that period is settled, and any other request writes nothing."""
from datetime import timedelta

from odoo.tests import tagged

from .common import SUBSCRIPTIONS, SubscriptionEventsCase
from odoo.addons.liwan_subscriptions.models.periods import period_end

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

    def settle(self, subscription, action, period_start, expect=200, **extra):
        body = {'reason': 'cheque', 'period_start': period_start.isoformat(), **extra}
        answer = self.call(self.activate_only, 'POST', f'{SUBSCRIPTIONS}/{subscription.id}/{action}', body, expect=expect)
        self.env.invalidate_all()
        return answer

    def assert_refused(self, subscription, action, period_start, details):
        """The request is a 409 with exactly ``details`` and writes nothing."""
        before = self.rows(subscription)
        body = self.settle(subscription, action, period_start, expect=409)
        self.assertEqual((body['code'], body['details']), ('conflict', details))
        self.assert_rows(subscription, before)

    def changed(self, start, end):
        return {'reason': 'period_changed', 'period_start': start.isoformat(), 'period_end': end.isoformat()}

    def shown(self, subscription):
        """The period the detail shows, as days in ISO form."""
        return self.call(self.reader, 'GET', f'{SUBSCRIPTIONS}/{subscription.id}')['settle_period']

    def overdue(self, invoiced=False):
        """An active subscription on the first day of its second, unpaid period."""
        subscription = self.active()
        self.today = subscription.renewal_date
        if invoiced:
            self.bill(subscription)
        return subscription

    def suspended(self, invoiced=False):
        subscription = self.make(founding_in=0)
        if invoiced:
            self.bill(subscription)
        subscription._liwan_settle_timers()
        self.today = subscription.grace_ends_on + timedelta(days=1)
        subscription._liwan_settle_timers()
        self.assertEqual(subscription.status, 'suspended')
        return subscription

    def activatable(self):
        """``(name, subscription)`` for every state manual activation is allowed from, with and without an invoice."""
        self.today = self.START
        yield 'founding', self.make(founding_in=0)
        invoiced = self.make(founding_in=0)
        self.bill(invoiced)
        yield 'founding, invoiced', invoiced
        voided = self.make(founding_in=0)
        voided._liwan_report_invoice_voided(self.bill(voided).invoice_id)
        yield 'founding, invoice voided', voided
        yield 'suspended', self.suspended()
        self.today = self.START
        yield 'suspended, invoiced', self.suspended(invoiced=True)


@tagged('post_install', '-at_install', 'liwan')
class TestCoverNamesThePeriod(SettlePeriodCase):

    def test_a_cover_settles_the_named_period_and_the_repeated_request_never_settles_the_next_one(self):
        for invoiced in (False, True):
            with self.subTest(invoiced=invoiced):
                self.today = self.START
                subscription = self.overdue(invoiced)
                anchor, second = subscription.founding_ends_on, subscription.renewal_date
                answer = self.settle(subscription, 'cover', second)
                self.assertEqual((answer['status'], answer['paid_until']), ('active', period_end(anchor, 1, 1).isoformat()))
                charge = subscription.charge_ids.sorted('sequence')[-1]
                self.assertEqual(
                    (len(subscription.charge_ids), charge.settlement, charge.period_start, charge.period_end),
                    (2, 'manual', second, period_end(anchor, 1, 1)),
                )
                # While the coverage lasts nothing is due, whatever the request names.
                self.assert_refused(subscription, 'cover', second, {'reason': 'nothing_due'})
                # Once the third period is due, the old request is told which period that is.
                self.today = third = subscription.renewal_date
                self.assert_refused(subscription, 'cover', second, self.changed(third, period_end(anchor, 1, 2)))
                self.assertEqual(self.settle(subscription, 'cover', third)['paid_until'], period_end(anchor, 1, 2).isoformat())

    def test_a_retry_after_midnight_of_a_cover_on_the_last_day_of_the_period_covers_nothing_more(self):
        subscription = self.overdue()
        anchor, second = subscription.founding_ends_on, subscription.renewal_date
        self.today = period_end(anchor, 1, 1)
        self.settle(subscription, 'cover', second)
        self.assertEqual(subscription.paid_until, self.today)
        self.today += timedelta(days=1)
        self.assert_refused(subscription, 'cover', second, self.changed(self.today, period_end(anchor, 1, 2)))

    def test_a_past_and_a_future_period_are_refused_with_the_one_that_is_due(self):
        subscription = self.overdue()
        anchor, second = subscription.founding_ends_on, subscription.renewal_date
        due = self.changed(second, period_end(anchor, 1, 1))
        for named in (anchor, second - timedelta(days=1), second + timedelta(days=1), period_end(anchor, 1, 1) + timedelta(days=1)):
            with self.subTest(named=named):
                self.assert_refused(subscription, 'cover', named, due)

    def test_the_state_refusals_come_before_the_period(self):
        wrong = self.START - timedelta(days=400)
        self.assert_refused(self.make(), 'cover', wrong, {'reason': 'not_active'})
        self.assert_refused(self.active(), 'cover', wrong, {'reason': 'nothing_due'})

    def test_a_period_that_does_not_follow_the_coverage_stays_a_mismatch_and_writes_nothing(self):
        off_series = self.overdue(invoiced=True)
        self.env.cr.execute(
            'UPDATE liwan_subscription_charge SET period_end = period_end + 1 WHERE subscription_id = %s AND settlement IS NULL',
            (off_series.id,),
        )
        self.env.invalidate_all()
        for named in (off_series.renewal_date, self.START):
            self.assert_refused(off_series, 'cover', named, {'reason': 'period_mismatch'})
        self.today = self.START
        broken = self.active()
        self.env.cr.execute('UPDATE liwan_subscription SET paid_until = paid_until - 3 WHERE id = %s', (broken.id,))
        self.env.invalidate_all()
        self.today = broken.paid_until + timedelta(days=1)
        self.assertIsNone(self.shown(broken))
        self.assert_refused(broken, 'cover', self.today, {'reason': 'period_mismatch'})


@tagged('post_install', '-at_install', 'liwan')
class TestActivateNamesThePeriod(SettlePeriodCase):

    def test_from_every_state_another_period_is_refused_and_the_named_one_is_settled_once(self):
        for name, subscription in self.activatable():
            with self.subTest(state=name):
                start = subscription.founding_ends_on
                due = self.changed(start, period_end(start, 1, 0))
                for named in (start - timedelta(days=1), start + timedelta(days=1), period_end(start, 1, 0) + timedelta(days=1)):
                    self.assert_refused(subscription, 'activate', named, due)
                self.assertEqual(self.settle(subscription, 'activate', start)['status'], 'active')
                self.assertEqual((len(subscription.charge_ids), subscription.charge_ids.settlement), (1, 'manual'))
                self.assert_refused(subscription, 'activate', start, {'reason': 'not_activatable'})

    def test_a_first_billing_day_moved_since_the_page_was_opened_is_refused_with_the_new_period(self):
        subscription = self.make(founding_in=5)
        seen = subscription.founding_ends_on
        subscription._liwan_set_founding_end(self.day(2), 'sooner')
        self.today = seen
        start = subscription.founding_ends_on
        self.assert_refused(subscription, 'activate', seen, self.changed(start, period_end(start, 1, 0)))

    def test_the_state_refusals_come_before_the_period(self):
        wrong = self.START - timedelta(days=400)
        self.assert_refused(self.make(), 'activate', wrong, {'reason': 'founding_not_ended'})
        self.assert_refused(self.active(), 'activate', wrong, {'reason': 'not_activatable'})


@tagged('post_install', '-at_install', 'liwan')
class TestThePeriodIsRequired(SettlePeriodCase):

    def test_a_missing_or_malformed_period_is_422_on_its_key_and_writes_nothing(self):
        founding = self.make(founding_in=0)
        active = self.overdue()
        malformed = (None, '', 'soon', '2027-13-40', '2027-2-24', f'{self.today}T00:00:00', 20270224, True, [], {})
        bodies = [{'reason': 'cheque'}, *({'reason': 'cheque', 'period_start': value} for value in malformed)]
        for subscription, action in ((founding, 'activate'), (active, 'cover')):
            before = self.rows(subscription)
            for body in bodies:
                with self.subTest(action=action, body=body):
                    answer = self.call(self.activate_only, 'POST', f'{SUBSCRIPTIONS}/{subscription.id}/{action}', body, expect=422)
                    self.assertEqual((answer['code'], answer['field']), ('invalid', 'period_start'))
            self.assert_rows(subscription, before)

    def test_the_body_takes_no_other_key(self):
        subscription = self.overdue()
        answer = self.settle(subscription, 'cover', self.today, expect=422, period_end=self.today.isoformat())
        self.assertEqual((answer['code'], answer['field']), ('invalid', 'period_end'))

    def test_a_caller_of_the_method_that_names_no_period_fails(self):
        founding = self.make(founding_in=0)
        active = self.overdue()
        for subscription, mode in ((founding, 'activate'), (active, 'cover')):
            before = self.rows(subscription)
            with self.subTest(mode=mode), self.assertRaises(TypeError):
                subscription._liwan_manual_settle('cheque', mode)
            self.assert_rows(subscription, before)


@tagged('post_install', '-at_install', 'liwan')
class TestTheDetailShowsThePeriod(SettlePeriodCase):

    def test_the_period_of_the_detail_is_the_one_the_action_settles(self):
        cases = [(name, subscription, 'activate', self.today) for name, subscription in self.activatable()]
        for invoiced in (False, True):
            self.today = self.START
            cases.append((f'active, invoiced {invoiced}', self.overdue(invoiced), 'cover', self.today))
        for name, subscription, action, today in cases:
            with self.subTest(state=name):
                self.today = today
                before = self.rows(subscription)
                shown = self.shown(subscription)
                self.assert_rows(subscription, before)
                wrong = self.settle(subscription, action, self.START - timedelta(days=400), expect=409)
                self.assertEqual(wrong['details'], {'reason': 'period_changed', **shown})
                body = {'reason': 'cheque', 'period_start': shown['period_start']}
                self.call(self.activate_only, 'POST', f'{SUBSCRIPTIONS}/{subscription.id}/{action}', body)

    def test_the_period_moves_with_the_coverage_and_an_invoice_in_advance_keeps_it(self):
        subscription = self.make()
        start = subscription.founding_ends_on
        first = {'period_start': start.isoformat(), 'period_end': period_end(start, 1, 0).isoformat()}
        self.assertEqual(self.shown(subscription), first)
        charge = self.bill(subscription)
        self.assertEqual(self.shown(subscription), first)
        self.today = start
        subscription._liwan_report_invoice_paid(charge.invoice_id)
        second = {'period_start': subscription.renewal_date.isoformat(), 'period_end': period_end(start, 1, 1).isoformat()}
        self.assertEqual(self.shown(subscription), second)

    def test_the_list_does_not_carry_the_period(self):
        self.make()
        for item in self.call(self.reader, 'GET', SUBSCRIPTIONS)['items']:
            self.assertNotIn('settle_period', item)
