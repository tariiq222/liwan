# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Independent attack tests of the Subscriptions addon, written by a tester who did not write it: the idempotency of the
bridge reports, the guards, the revision, the period arithmetic and the boundaries of every clock."""
from datetime import date, timedelta

from dateutil.relativedelta import relativedelta

from odoo import Command
from odoo.tests import tagged

from .common import (
    ACTIVATE,
    END,
    MANAGE,
    READ,
    SUBSCRIPTIONS,
    LiwanSubscriptionsCase,
    billing_period,
    period_json,
)
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_subscriptions.models.periods import (
    next_period,
    period_end,
    period_index,
    period_start,
)
from odoo.addons.liwan_subscriptions.models.subscription import (
    LEGAL_EDGES,
    PROTECTED_FIELDS,
    STATUSES,
)


class IndependentCase(LiwanSubscriptionsCase):

    # ---- fixtures ----

    def snap(self, subscription):
        """Everything a refused or repeated call must leave untouched. The log counts without its ``alert`` rows: a report
        the system cannot place tells the seller and says so once in the log (``TestSellerNotices`` checks that)."""
        subscription.invalidate_recordset()
        subscription.charge_ids.invalidate_recordset()
        subscription.line_ids.invalidate_recordset()
        return (
            subscription.status, subscription.paid_until, subscription.founding_ends_on, subscription.renewal_stopped,
            subscription.anchor_date, subscription.grace_ends_on, subscription.suspension_ends_on, subscription.ended_on,
            subscription.revision, subscription.cycle, subscription.admin_name, subscription.admin_login,
            subscription.external_ref, subscription.delivery_state, tuple(subscription.log_ids.filtered(lambda row: row.kind != 'alert').ids),
            tuple(
                (c.id, c.invoice_id, c.settlement, c.settled_on, c.refunded_on, c.period_start, c.period_end, tuple(c.line_ids.ids))
                for c in subscription.charge_ids
            ),
            tuple((line.id, line.quantity, line.unit_price, line.free_until) for line in subscription.line_ids),
        )

    def rev(self, subscription):
        subscription.invalidate_recordset(['revision'])
        return subscription.revision

    def as_manager(self, subscription):
        return subscription.with_user(self.manage_only)

    def in_state(self, status):
        """A subscription in ``status``, with ``self.today`` left on a consistent day."""
        if status == 'founding':
            return self.make()
        if status == 'active':
            return self.active()
        subscription = self.make(founding_in=0)
        if status == 'ended':
            subscription._liwan_end('test')
            return subscription
        self.today = subscription.founding_ends_on
        subscription._liwan_settle_timers()
        self.today = subscription.grace_ends_on + timedelta(days=1)
        subscription._liwan_settle_timers()
        self.assertEqual(subscription.status, 'suspended')
        return subscription

    def make_on(self, anchor, cycle='monthly', **extra):
        """A founding subscription whose first billing day is ``anchor``; today is moved to just before it."""
        self.today = anchor - timedelta(days=20)
        return self.make(cycle=cycle, founding_in=20, **extra)

    def pay_on_due_day(self, subscription):
        """Move to the renewal day, invoice and pay; the paid-until day."""
        self.today = subscription.renewal_date
        self.assertEqual(self.pay(subscription), 'applied')
        return subscription.paid_until


@tagged('post_install', '-at_install', 'liwan')
class TestEndedAndProtectedWrites(IndependentCase):
    """(1) Every way out of ``ended`` and every direct write of a protected field."""

    def seller_calls(self, subscription):
        lines = [{'product_id': self.crm.id, 'quantity': 1}]
        due = {'sequence': 0, 'period_start': self.day(), 'period_end': self.day(30)}
        return {
            'founding_end': lambda: subscription._liwan_set_founding_end(self.day(90), 'r'),
            'end': lambda: subscription._liwan_end('r'),
            'stop': lambda: subscription._liwan_stop_renewal('r'),
            'resume': lambda: subscription._liwan_resume_renewal('r'),
            'activate': lambda: subscription._liwan_manual_settle('r', 'activate', *billing_period(self.day())),
            'cover': lambda: subscription._liwan_manual_settle('r', 'cover', *billing_period(self.day())),
            'edit': lambda: subscription._liwan_edit({'admin_name': 'Zed'}, 'r'),
            'lines': lambda: subscription._liwan_set_lines(lines, 'r', expected_revision=subscription.revision, expected_lines=subscription._liwan_reviewed_lines()),
            'cycle': lambda: subscription._liwan_change_cycle('yearly', {self.crm.id: 1, self.desk.id: 1}, 'r'),
            'created': lambda: subscription._liwan_report_invoice_created(due, 4242),
        }

    def test_no_seller_or_bridge_action_leaves_ended(self):
        subscription = self.in_state('ended')
        for name, call in self.seller_calls(subscription).items():
            before = self.snap(subscription)
            with self.subTest(action=name):
                self.refused(call, 409, 'conflict')
                self.assertEqual(self.snap(subscription), before)

    def test_unprotected_orm_writes_on_ended_are_refused(self):
        subscription = self.in_state('ended')
        values = (
            {'admin_name': 'Zed'}, {'admin_login': 'z@x.sa'}, {'external_ref': 'Z'}, {'user_id': self.reader.id}, {'cycle': 'yearly'},
            {'delivery_state': 'delivered'}, {'workspace_url': 'https://x.example.sa'},
        )
        before = self.snap(subscription)
        for vals in values:
            with self.subTest(vals=vals):
                self.refused(lambda vals=vals: self.as_manager(subscription).write(vals), 409, 'conflict', reason='ended')
        self.assertEqual(self.snap(subscription), before)

    def test_a_multi_record_write_with_one_ended_record_changes_none(self):
        ended, live = self.in_state('ended'), self.make()
        before = (self.snap(ended), self.snap(live))
        self.refused(lambda: (ended | live).write({'admin_name': 'Both'}), 409, 'conflict', reason='ended')
        self.assertEqual((self.snap(ended), self.snap(live)), before)

    def test_every_protected_field_is_refused_in_every_state_for_a_manage_user(self):
        other_company = self.env['res.company'].create({'name': 'Protected target company'})
        values = {
            'status': 'ended', 'paid_until': self.day(400), 'founding_ends_on': self.day(400), 'renewal_stopped': True,
            'anchor_date': self.day(5), 'grace_ends_on': self.day(5), 'suspension_ends_on': self.day(5), 'ended_on': self.day(5),
            'company_id': other_company.id, 'partner_id': self.new_party().id, 'currency_id': self.env.ref('base.USD').id,
        }
        self.assertEqual(set(values) - PROTECTED_FIELDS, set(), 'the test names exactly the protected set')
        for status in STATUSES:
            subscription = self.in_state(status)
            before = self.snap(subscription)
            for name, value in values.items():
                with self.subTest(status=status, field=name):
                    self.refused(lambda name=name, value=value: self.as_manager(subscription).write({name: value}), 403, 'forbidden')
                    self.refused(
                        lambda name=name, value=value: self.as_manager(subscription).write({'admin_name': 'Smuggled', name: value}),
                        403, 'forbidden',
                    )
            self.assertEqual(self.snap(subscription), before)

    def test_the_revision_cannot_be_written_by_anyone_not_even_the_gate(self):
        subscription = self.make()
        self.refused(lambda: subscription._liwan_write({'revision': 50}), 403, 'forbidden')
        self.refused(lambda: self.as_manager(subscription).write({'revision': 50}), 403, 'forbidden')
        self.assertEqual(self.rev(subscription), 1)

    def test_a_subscription_made_by_orm_create_starts_founding_whatever_it_asks(self):
        subscription = self.env['liwan.subscription'].with_user(self.manage_only).create({
            'company_id': self.company.id, 'partner_id': self.new_party().id, 'currency_id': self.company.currency_id.id,
            'admin_name': 'X', 'admin_login': 'x@x.sa', 'founding_ends_on': self.day(30),
            'status': 'active', 'revision': 77, 'paid_until': self.day(900), 'anchor_date': self.day(1),
            'grace_ends_on': self.day(3), 'suspension_ends_on': self.day(4), 'ended_on': self.day(5), 'renewal_stopped': True,
            'delivery_state': 'delivered',
        })
        self.assertEqual(
            (
                subscription.status, subscription.revision, subscription.paid_until, subscription.anchor_date,
                subscription.grace_ends_on, subscription.suspension_ends_on, subscription.ended_on,
                subscription.renewal_stopped, subscription.delivery_state,
            ),
            ('founding', 1, False, False, False, False, False, False, 'pending'),
        )

    def test_child_rows_cannot_be_moved_added_or_removed_through_the_parent(self):
        subscription = self.active()
        other = self.make()
        stolen = other.line_ids[:1]
        before = (self.snap(subscription), self.snap(other))
        attacks = (
            {'line_ids': [Command.clear()]},
            {'line_ids': [Command.delete(subscription.line_ids[0].id)]},
            {'line_ids': [Command.create({'product_id': self.crm.product_variant_id.id, 'quantity': 1})]},
            {'line_ids': [Command.link(stolen.id)]},
            {'charge_ids': [Command.clear()]},
            {'charge_ids': [Command.delete(subscription.charge_ids[0].id)]},
            {'charge_ids': [Command.update(subscription.charge_ids[0].id, {'settlement': 'manual'})]},
            {'log_ids': [Command.delete(subscription.log_ids[0].id)]},
            {'log_ids': [Command.clear()]},
        )
        for vals in attacks:
            with self.subTest(vals=vals):
                self.refused(lambda vals=vals: self.as_manager(subscription).write(vals), 403, 'forbidden')
        self.assertEqual((self.snap(subscription), self.snap(other)), before)

    def test_every_status_pair_that_is_not_one_of_the_seven_edges_raises_and_changes_nothing(self):
        for start in STATUSES:
            for to in (*STATUSES, 'bogus'):
                if (start, to) in LEGAL_EDGES:
                    continue
                subscription = self.in_state(start)
                before = self.snap(subscription)
                with self.subTest(pair=(start, to)):
                    self.refused(lambda: subscription._liwan_transition(to, 'seller', 'r'), 409, 'conflict', reason='illegal_transition')
                    self.assertEqual(self.snap(subscription), before)

    def test_the_timers_never_touch_an_ended_subscription_however_late(self):
        subscription = self.in_state('ended')
        before = self.snap(subscription)
        for days in (0, 1, 400):
            self.today = self.day(days)
            self.assertIsNone(subscription._liwan_timer_decision(self.today))
            self.assertEqual(subscription._liwan_settle_timers(), [])
        self.assertEqual(self.snap(subscription), before)

    def test_a_manage_user_cannot_delete_or_copy(self):
        subscription = self.make()
        self.refused(self.as_manager(subscription).unlink, 403, 'forbidden')
        self.refused(self.as_manager(subscription).copy, 403, 'forbidden')
        self.refused(lambda: self.as_manager(subscription).copy({'admin_name': 'Clone'}), 403, 'forbidden')

    def test_the_reference_is_an_identity_and_cannot_be_overwritten_by_orm(self):
        subscription = self.make()
        original = subscription.reference
        try:
            with self.env.cr.savepoint():
                self.as_manager(subscription).write({'reference': 'SUB-FAKE'})
        except Exception:  # noqa: BLE001 - any refusal is the correct outcome
            pass
        subscription.invalidate_recordset()
        self.assertEqual(subscription.reference, original)

    def test_an_edit_that_changes_nothing_on_an_ended_subscription_still_raises(self):
        subscription = self.in_state('ended')
        self.refused(lambda: subscription._liwan_edit({'admin_name': subscription.admin_name}, 'r'), 409, 'conflict')


@tagged('post_install', '-at_install', 'liwan')
class TestRevision(IndependentCase):
    """(2) The revision is monotonic and rises once per changing write."""

    def test_the_revision_after_every_step_of_a_whole_life(self):
        subscription = self.make()
        steps = []

        def step(label, action, expected):
            before = self.rev(subscription)
            action()
            steps.append((label, self.rev(subscription) - before, expected))

        step('founding end', lambda: subscription._liwan_set_founding_end(self.day(20), 'r'), 1)
        step('price only', lambda: subscription._liwan_set_lines(
            [{'product_id': self.crm.id, 'quantity': 5, 'unit_price': 99.0}, {'product_id': self.desk.id, 'quantity': 5}], 'r', expected_revision=subscription.revision, expected_lines=subscription._liwan_reviewed_lines()), 0)
        step('quantity', lambda: subscription._liwan_set_lines(
            [{'product_id': self.crm.id, 'quantity': 6}, {'product_id': self.desk.id, 'quantity': 5}], 'r', expected_revision=subscription.revision, expected_lines=subscription._liwan_reviewed_lines()), 1)
        step('quantity and free day and price at once', lambda: subscription._liwan_set_lines(
            [{'product_id': self.crm.id, 'quantity': 7, 'unit_price': 98.0, 'free_until': self.day(3)},
             {'product_id': self.desk.id, 'quantity': 4}], 'r', expected_revision=subscription.revision, expected_lines=subscription._liwan_reviewed_lines()), 1)
        step('same lines again', lambda: subscription._liwan_set_lines(
            [{'product_id': self.crm.id, 'quantity': 7, 'unit_price': 98.0, 'free_until': self.day(3)},
             {'product_id': self.desk.id, 'quantity': 4}], 'r', expected_revision=subscription.revision, expected_lines=subscription._liwan_reviewed_lines()), 0)
        step('line removed', lambda: subscription._liwan_set_lines([{'product_id': self.crm.id, 'quantity': 7}], 'r', expected_revision=subscription.revision, expected_lines=subscription._liwan_reviewed_lines()), 1)
        step('line added', lambda: subscription._liwan_set_lines(
            [{'product_id': self.crm.id, 'quantity': 7}, {'product_id': self.desk.id, 'quantity': 1}], 'r', expected_revision=subscription.revision, expected_lines=subscription._liwan_reviewed_lines()), 1)
        step('seller user', lambda: subscription._liwan_edit({'user_id': self.reader.id}, 'r'), 0)
        step('admin name', lambda: subscription._liwan_edit({'admin_name': 'New'}, 'r'), 1)
        step('admin name same', lambda: subscription._liwan_edit({'admin_name': 'New'}, 'r'), 0)
        step('name and login together', lambda: subscription._liwan_edit({'admin_name': 'N2', 'admin_login': 'n2@x.sa'}, 'r'), 1)
        step('external ref', lambda: subscription._liwan_edit({'external_ref': 'E1'}, 'r'), 1)
        step('cycle', lambda: subscription._liwan_change_cycle('quarterly', {self.crm.id: 250, self.desk.id: 100}, 'r'), 1)
        step('stop', lambda: subscription._liwan_stop_renewal('r'), 1)
        step('resume', lambda: subscription._liwan_resume_renewal('r'), 1)
        self.today = subscription.founding_ends_on
        step('grace starts', subscription._liwan_settle_timers, 0)
        step('invoice created', lambda: self.bill(subscription, 6001), 0)
        step('payment (status and coverage together)', lambda: subscription._liwan_report_invoice_paid(6001), 1)
        self.today = subscription.renewal_date
        step('next invoice created', lambda: self.bill(subscription, 6002), 0)
        step('grace starts again', subscription._liwan_settle_timers, 0)
        step('void clears grace', lambda: subscription._liwan_report_invoice_voided(6002), 0)
        step('invoice again', lambda: self.bill(subscription, 6003), 0)
        step('grace again', subscription._liwan_settle_timers, 0)
        self.today = subscription.grace_ends_on + timedelta(days=1)
        step('suspend', subscription._liwan_settle_timers, 1)
        step('reactivated by payment', lambda: subscription._liwan_report_invoice_paid(6003), 1)
        step('end', lambda: subscription._liwan_end('r'), 1)
        for label, got, expected in steps:
            with self.subTest(step=label):
                self.assertEqual(got, expected)
        revisions = [row.revision_after for row in subscription.log_ids.sorted('id') if row.revision_after]
        self.assertEqual(revisions, sorted(revisions))
        self.assertEqual(revisions[-1], self.rev(subscription))

    def test_an_orm_write_of_the_same_value_does_not_bump(self):
        subscription = self.make()
        self.as_manager(subscription).write({'admin_name': subscription.admin_name, 'cycle': subscription.cycle})
        self.assertEqual(self.rev(subscription), 1)

    def test_a_multi_record_write_bumps_only_the_records_that_changed(self):
        first, second, third = self.make(admin_name='Same'), self.make(admin_name='Other'), self.make(admin_name='Other')
        (first | second | third).write({'admin_name': 'Other'})
        self.assertEqual((self.rev(first), self.rev(second), self.rev(third)), (2, 1, 1))
        (first | second | third).write({'admin_name': 'Fresh', 'admin_login': 'fresh@x.sa'})
        self.assertEqual((self.rev(first), self.rev(second), self.rev(third)), (3, 2, 2))

    def test_the_status_change_of_one_record_does_not_bump_a_neighbour(self):
        first, second = self.make(), self.make()
        first._liwan_end('r')
        self.assertEqual((self.rev(first), self.rev(second)), (2, 1))

    def test_a_customer_field_bumps_the_subscriptions_of_that_customer_only_ended_ones_included(self):
        party = self.new_party()
        live, other = self.make(party=party), self.make()
        ended = self.make(party=self.new_party())
        ended._liwan_end('r')
        ended_rev = self.rev(ended)
        party.write({'comment': 'not in the snapshot', 'name': party.name})
        self.assertEqual(self.rev(live), 1)
        party.write({'name': 'Renamed customer'})
        self.assertEqual((self.rev(live), self.rev(other)), (2, 1))
        party.write({'email': 'new@example.sa', 'phone': '+966500000000'})
        self.assertEqual(self.rev(live), 3)
        party.write({'phone': '+966500000000'})
        self.assertEqual(self.rev(live), 3)
        ended.partner_id.write({'name': 'Renamed after the end'})
        self.assertEqual(self.rev(ended), ended_rev + 1)

    def test_a_partner_multi_write_bumps_each_customer_once(self):
        first_party, second_party = self.new_party(), self.new_party()
        first, second = self.make(party=first_party), self.make(party=second_party)
        (first_party | second_party).write({'street': 'King Fahd Road'})
        self.assertEqual((self.rev(first), self.rev(second)), (2, 2))

    def test_a_product_code_change_bumps_the_subscriptions_that_use_it(self):
        user, bystander = self.make(), self.make(lines=[{'product_id': self.desk.id, 'quantity': 1}])
        self.crm.write({'default_code': 'APP-CRM-2'})
        self.assertEqual((self.rev(user), self.rev(bystander)), (2, 1))
        self.crm.write({'default_code': 'APP-CRM-2'})
        self.assertEqual(self.rev(user), 2)
        self.crm.write({'default_code': 'APP-CRM'})
        self.assertEqual(self.rev(user), 3)

    def test_clearing_the_code_of_a_used_product_is_refused_whatever_the_spelling(self):
        subscription = self.make()
        for blank in (False, '', None):
            with self.subTest(blank=blank):
                self.refused(lambda blank=blank: self.crm.write({'default_code': blank}), 422, 'invalid', field='default_code')
                self.refused(lambda blank=blank: self.crm.product_variant_id.write({'default_code': blank}), 422, 'invalid')
        self.assertEqual((self.crm.default_code, self.rev(subscription)), ('APP-CRM', 1))

    def test_a_blank_looking_code_is_not_a_code(self):
        self.make()
        self.refused(lambda: self.crm.write({'default_code': '   '}), 422, 'invalid', field='default_code')

    def test_the_log_remembers_the_revision_each_row_produced(self):
        subscription = self.make()
        subscription._liwan_set_founding_end(self.day(20), 'r')
        subscription._liwan_edit({'admin_name': 'Later'}, 'r')
        rows = subscription.log_ids.sorted('id')
        self.assertEqual(rows.mapped('revision_after'), [1, 2, 3])


@tagged('post_install', '-at_install', 'liwan')
class TestBridgeIdempotency(IndependentCase):
    """(3) The reports the billing bridge sends, repeated, out of order, with unknown or empty ids."""

    def founding_due(self, invoice_id=None):
        subscription = self.make(founding_in=0)
        return subscription, self.bill(subscription, invoice_id)

    def test_an_empty_invoice_id_never_matches_a_charge_that_has_no_invoice(self):
        """``invoice_id`` None, 0 or False must answer ``unknown``: a charge whose invoice was voided (or a manual one)
        has no invoice, and ``search([('invoice_id', '=', False)])`` finds it. Each case starts from a fresh voided charge."""
        Subscription = self.env['liwan.subscription']
        for empty in (False, None, 0):
            for report in ('paid', 'voided', 'refunded'):
                with self.subTest(report=report, empty=empty):
                    subscription, voided = self.founding_due()
                    Subscription._liwan_report_invoice_voided(voided.invoice_id)
                    before = self.snap(subscription)
                    answer = getattr(Subscription, f'_liwan_report_invoice_{report}')(empty)
                    self.assertEqual(answer, 'unknown')
                    self.assertEqual(self.snap(subscription), before)

    def test_a_refund_of_an_unpaid_invoice_does_not_end_the_subscription(self):
        subscription, _charge = self.founding_due(7010)
        before = self.snap(subscription)
        answer = subscription._liwan_report_invoice_refunded(7010)
        self.assertNotEqual(answer, 'applied')
        self.assertEqual(self.snap(subscription), before)

    def test_paid_twice_is_applied_then_already_and_moves_once(self):
        subscription, _charge = self.founding_due(7020)
        self.assertEqual(subscription._liwan_report_invoice_paid(7020), 'applied')
        after = self.snap(subscription)
        self.assertEqual(subscription._liwan_report_invoice_paid(7020), 'already')
        self.assertEqual(subscription._liwan_report_invoice_paid(7020), 'already')
        self.assertEqual(self.snap(subscription), after)

    def test_created_twice_and_voided_twice_change_nothing_the_second_time(self):
        subscription = self.make(founding_in=0)
        due = subscription._liwan_due_charge(self.today, ahead=True)
        charge = subscription._liwan_report_invoice_created(due, 7030)
        after = self.snap(subscription)
        self.assertEqual(subscription._liwan_report_invoice_created(due, 7030), charge)
        self.assertEqual(self.snap(subscription), after)
        self.assertEqual(subscription._liwan_report_invoice_voided(7030), 'applied')
        after = self.snap(subscription)
        self.assertEqual(subscription._liwan_report_invoice_voided(7030), 'already')
        self.assertEqual(self.snap(subscription), after)

    def test_refunded_twice_is_applied_then_already(self):
        subscription, _charge = self.founding_due(7040)
        subscription._liwan_report_invoice_paid(7040)
        self.assertEqual(subscription._liwan_report_invoice_refunded(7040), 'applied')
        after = self.snap(subscription)
        self.assertEqual(subscription._liwan_report_invoice_refunded(7040), 'already')
        self.assertEqual(self.snap(subscription), after)
        self.assertEqual(subscription.status, 'ended')

    def test_pay_before_created_is_unknown_and_a_later_created_is_still_payable(self):
        subscription = self.make(founding_in=0)
        self.assertEqual(subscription._liwan_report_invoice_paid(7050), 'unknown')
        self.assertEqual(subscription.status, 'founding')
        self.bill(subscription, 7050)
        self.assertEqual(subscription._liwan_report_invoice_paid(7050), 'applied')

    def test_pay_after_void_never_moves_the_coverage_and_tells_the_seller(self):
        subscription, _charge = self.founding_due(7060)
        subscription._liwan_report_invoice_voided(7060)
        before = self.snap(subscription)
        self.assertEqual(subscription._liwan_report_invoice_paid(7060), 'unknown')
        self.assertEqual(self.snap(subscription), before)
        self.assertTrue(self.env['liwan.subscription.notice'].search([
            ('subscription_id', '=', subscription.id), ('kind', '=', 'unknown_payment'),
        ]))

    def test_a_voided_charge_is_reused_by_the_next_invoice_not_duplicated(self):
        subscription, charge = self.founding_due(7070)
        subscription._liwan_report_invoice_voided(7070)
        again = self.bill(subscription, 7071)
        self.assertEqual((again, len(subscription.charge_ids)), (charge, 1))
        self.assertEqual(subscription._liwan_report_invoice_paid(7070), 'unknown')
        self.assertEqual(subscription.status, 'founding')
        self.assertEqual(subscription._liwan_report_invoice_paid(7071), 'applied')
        self.assertEqual(subscription._liwan_report_invoice_voided(7070), 'already')

    def test_void_after_paid_changes_nothing_and_after_a_refund_too(self):
        subscription, _charge = self.founding_due(7080)
        subscription._liwan_report_invoice_paid(7080)
        before = self.snap(subscription)
        self.assertEqual(subscription._liwan_report_invoice_voided(7080), 'settled')
        self.assertEqual(self.snap(subscription), before)
        subscription._liwan_report_invoice_refunded(7080)
        self.assertEqual(subscription._liwan_report_invoice_voided(7080), 'settled')
        self.assertEqual(subscription._liwan_report_invoice_paid(7080), 'already')
        self.assertEqual(subscription.status, 'ended')

    def test_a_payment_after_the_refund_never_settles_again(self):
        subscription, _charge = self.founding_due(7090)
        subscription._liwan_report_invoice_paid(7090)
        subscription._liwan_report_invoice_refunded(7090)
        paid_until = subscription.paid_until
        self.assertEqual(subscription._liwan_report_invoice_paid(7090), 'already')
        self.assertEqual(subscription.paid_until, paid_until)

    def test_a_payment_on_an_ended_subscription_moves_nothing_and_is_refundable_once(self):
        subscription, _charge = self.founding_due(7100)
        subscription._liwan_end('gone')
        before = (subscription.status, subscription.paid_until, subscription.anchor_date, self.rev(subscription))
        self.assertEqual(subscription._liwan_report_invoice_paid(7100), 'ended_payment')
        self.assertEqual((subscription.status, subscription.paid_until, subscription.anchor_date, self.rev(subscription)), before)
        self.assertEqual(subscription._liwan_report_invoice_refunded(7100), 'applied')
        self.assertEqual(subscription._liwan_report_invoice_refunded(7100), 'already')
        self.assertEqual(subscription.status, 'ended')
        self.assertEqual(self.rev(subscription), before[3])

    def test_a_voided_invoice_on_an_ended_subscription_is_answered_without_a_raise(self):
        subscription, _charge = self.founding_due(7110)
        subscription._liwan_end('gone')
        self.assertEqual(subscription._liwan_report_invoice_voided(7110), 'applied')
        self.assertEqual(subscription._liwan_report_invoice_voided(7110), 'already')
        self.assertEqual(subscription.status, 'ended')

    def test_the_same_invoice_number_on_two_subscriptions_is_refused(self):
        first, second = self.make(founding_in=0), self.make(founding_in=0)
        self.bill(first, 7120)
        due = second._liwan_due_charge(self.today, ahead=True)
        self.refused(lambda: second._liwan_report_invoice_created(due, 7120), 409, 'conflict', reason='invoice_taken')
        self.assertFalse(second.charge_ids)

    def test_a_second_invoice_for_a_charge_that_has_one_is_refused(self):
        subscription = self.make(founding_in=0)
        due = subscription._liwan_due_charge(self.today, ahead=True)
        subscription._liwan_report_invoice_created(due, 7130)
        self.refused(lambda: subscription._liwan_report_invoice_created(due, 7131), 409, 'conflict')
        self.assertEqual(subscription.charge_ids.invoice_id, 7130)

    def test_bad_invoice_numbers_are_422(self):
        subscription = self.make(founding_in=0)
        due = subscription._liwan_due_charge(self.today, ahead=True)
        for bad in (0, -5, True, False, None, '7', 1.5):
            with self.subTest(bad=bad):
                self.refused(lambda bad=bad: subscription._liwan_report_invoice_created(due, bad), 422, 'invalid')
        self.assertFalse(subscription.charge_ids)

    def test_an_invoice_created_from_a_stale_description_must_not_freeze_other_prices(self):
        """The bridge invoices what ``_liwan_due_charge`` described; a price edit between the read and the report must be
        a stale charge, or the charge lines must equal the described lines."""
        subscription = self.active()
        self.today = subscription.renewal_date
        due = subscription._liwan_due_charge(self.today, ahead=True)
        described = sorted((item['product'].id, item['quantity'], item['unit_price']) for item in due['lines'])
        subscription._liwan_set_lines(
            [{'product_id': self.crm.id, 'quantity': 5, 'unit_price': 500.0}, {'product_id': self.desk.id, 'quantity': 9}], 'raise',
         expected_revision=subscription.revision, expected_lines=subscription._liwan_reviewed_lines(),
        )
        try:
            charge = subscription._liwan_report_invoice_created(due, 7140)
        except Exception:  # noqa: BLE001 - a stale refusal is the right outcome
            return
        frozen = sorted((line.product_id.id, line.quantity, line.unit_price) for line in charge.line_ids)
        self.assertEqual(frozen, described)

    def test_an_invoice_in_advance_then_paid_early_keeps_the_calendar(self):
        subscription = self.active()
        first_end = subscription.paid_until
        self.today = first_end - timedelta(days=10)
        charge = self.bill(subscription, 7150)
        self.assertEqual(charge.period_start, first_end + timedelta(days=1))
        self.assertEqual(subscription._liwan_report_invoice_paid(7150), 'applied')
        self.assertEqual(subscription.paid_until, period_end(subscription.founding_ends_on, 1, 1))
        self.assertFalse(subscription.anchor_date)

    def test_a_manual_cover_then_the_invoice_paid_moves_the_coverage_once(self):
        subscription = self.active()
        self.today = subscription.renewal_date
        charge = self.bill(subscription, 7160)
        self.today += timedelta(days=1)
        subscription._liwan_manual_settle('cash received', 'cover', charge.period_start, charge.period_end)
        covered = subscription.paid_until
        self.assertEqual(subscription._liwan_report_invoice_paid(7160), 'applied')
        self.assertEqual((subscription.paid_until, charge.settlement), (covered, 'paid'))
        self.assertEqual(subscription._liwan_report_invoice_paid(7160), 'already')


@tagged('post_install', '-at_install', 'liwan')
class TestPeriodArithmetic(IndependentCase):
    """(4) Month ends, leap years, the three cycles and the re-anchor, through real payments."""

    def paid_untils(self, anchor, cycle, count):
        subscription = self.make_on(anchor, cycle)
        out = []
        for _ in range(count):
            out.append(self.pay_on_due_day(subscription))
        return subscription, out

    def test_monthly_on_the_31st_of_a_normal_year(self):
        subscription, paid = self.paid_untils(date(2027, 1, 31), 'monthly', 5)
        self.assertEqual(paid, [date(2027, 2, 27), date(2027, 3, 30), date(2027, 4, 29), date(2027, 5, 30), date(2027, 6, 29)])
        self.assertEqual(subscription.covered_until, date(2027, 6, 29))
        self.assertEqual(subscription.renewal_date, date(2027, 6, 30))
        self.assertFalse(subscription.anchor_date)

    def test_monthly_on_the_31st_across_a_leap_february(self):
        _, paid = self.paid_untils(date(2028, 1, 31), 'monthly', 3)
        self.assertEqual(paid, [date(2028, 2, 28), date(2028, 3, 30), date(2028, 4, 29)])

    def test_monthly_on_the_29th_30th_and_31st_never_gap_or_overlap(self):
        for anchor in (date(2027, 1, 29), date(2027, 1, 30), date(2027, 8, 31)):
            with self.subTest(anchor=anchor):
                subscription = self.make_on(anchor)
                starts, ends = [], []
                for _ in range(14):
                    self.today = subscription.renewal_date
                    charge = self.bill(subscription)
                    starts.append(charge.period_start)
                    subscription._liwan_report_invoice_paid(charge.invoice_id)
                    ends.append(subscription.paid_until)
                self.assertEqual(starts[0], anchor)
                for index in range(1, 14):
                    self.assertEqual(starts[index], ends[index - 1] + timedelta(days=1))
                    self.assertEqual(starts[index], anchor + relativedelta(months=index))

    def test_quarterly_from_the_30th_of_november(self):
        subscription, paid = self.paid_untils(date(2026, 11, 30), 'quarterly', 4)
        self.assertEqual(paid, [date(2027, 2, 27), date(2027, 5, 29), date(2027, 8, 29), date(2027, 11, 29)])
        self.assertEqual(subscription.renewal_date, date(2027, 11, 30))

    def test_yearly_from_a_leap_day(self):
        _, paid = self.paid_untils(date(2028, 2, 29), 'yearly', 4)
        self.assertEqual(paid, [date(2029, 2, 27), date(2030, 2, 27), date(2031, 2, 27), date(2032, 2, 28)])

    def test_the_dates_before_and_after_the_first_payment(self):
        subscription = self.make_on(date(2027, 3, 15), 'quarterly')
        self.assertEqual((subscription.covered_until, subscription.renewal_date), (False, date(2027, 3, 15)))
        self.pay_on_due_day(subscription)
        self.assertEqual((subscription.covered_until, subscription.renewal_date), (date(2027, 6, 14), date(2027, 6, 15)))
        subscription._liwan_stop_renewal('r')
        self.assertEqual((subscription.covered_until, subscription.renewal_date), (date(2027, 6, 14), False))
        subscription._liwan_resume_renewal('r')
        subscription._liwan_end('r')
        self.assertEqual((subscription.covered_until, subscription.renewal_date), (date(2027, 6, 14), False))

    def test_the_pure_series_is_contiguous_for_every_anchor_of_a_leap_year(self):
        day = date(2028, 1, 1)
        while day.year == 2028:
            for months in (1, 3, 12):
                for index in range(0, 30):
                    start, end = period_start(day, months, index), period_end(day, months, index)
                    self.assertEqual(end + timedelta(days=1), period_start(day, months, index + 1), (day, months, index))
                    self.assertGreaterEqual(end, start)
                    self.assertEqual(period_index(day, months, start), index, (day, months, index))
                    self.assertEqual(next_period(day, months, end), (end + timedelta(days=1), period_end(day, months, index + 1)))
                self.assertEqual(next_period(day, months, None), (day, period_end(day, months, 0)))
            day += timedelta(days=1)

    def test_a_paid_until_that_ends_no_period_is_not_a_period(self):
        self.assertIsNone(next_period(date(2027, 1, 10), 1, date(2027, 2, 10)))
        self.assertIsNone(next_period(date(2027, 1, 10), 3, date(2027, 2, 9)))

    def test_a_late_payment_after_the_period_re_anchors_on_the_payment_day(self):
        subscription = self.make_on(date(2027, 3, 31))
        self.today = date(2027, 6, 30)
        charge = self.bill(subscription)
        self.assertEqual(subscription._liwan_report_invoice_paid(charge.invoice_id), 'applied')
        self.assertEqual(subscription.anchor_date, date(2027, 6, 30))
        self.assertEqual(subscription.paid_until, date(2027, 7, 29))
        self.assertEqual((subscription.covered_until, subscription.renewal_date), (date(2027, 7, 29), date(2027, 7, 30)))
        self.today = subscription.renewal_date
        second = self.bill(subscription)
        self.assertEqual((second.period_start, second.period_end), (date(2027, 7, 30), date(2027, 8, 29)))
        subscription._liwan_report_invoice_paid(second.invoice_id)
        self.assertEqual(subscription.paid_until, date(2027, 8, 29))

    def test_a_payment_inside_the_period_does_not_re_anchor(self):
        subscription = self.make_on(date(2027, 3, 10))
        self.today = date(2027, 3, 25)
        self.assertEqual(self.pay(subscription), 'applied')
        self.assertEqual((subscription.paid_until, subscription.anchor_date), (date(2027, 4, 9), False))

    def test_the_last_day_of_the_period_is_still_inside_it(self):
        subscription = self.make_on(date(2027, 3, 10))
        self.today = date(2027, 4, 9)
        self.assertEqual(self.pay(subscription), 'applied')
        self.assertFalse(subscription.anchor_date)
        other = self.make_on(date(2027, 3, 10))
        self.today = date(2027, 4, 10)
        self.assertEqual(self.pay(other), 'applied')
        self.assertEqual(other.anchor_date, date(2027, 4, 10))

    def test_the_late_payment_of_an_active_subscription_re_anchors_too(self):
        subscription = self.active()
        self.today = subscription.renewal_date + timedelta(days=45)
        self.settings.grace_days = 90
        self.assertEqual(self.pay(subscription), 'applied')
        self.assertEqual(subscription.anchor_date, self.today)
        self.assertEqual(subscription.paid_until, period_end(self.today, 1, 0))
        self.assertFalse(subscription._liwan_is_overdue(self.today))
        self.assertIsNone(subscription._liwan_timer_decision(self.today))


@tagged('post_install', '-at_install', 'liwan')
class TestTimerBoundaries(IndependentCase):
    """(5) The exact boundary days of every clock, and repeated ticks."""

    def test_a_one_day_grace_suspends_on_the_second_day(self):
        self.settings.grace_days = 1
        subscription = self.make(founding_in=0)
        subscription._liwan_settle_timers()
        self.assertEqual(subscription.grace_ends_on, self.today)
        self.assertIsNone(subscription._liwan_timer_decision(self.today))
        self.today = self.day(1)
        subscription._liwan_settle_timers()
        self.assertEqual(subscription.status, 'suspended')

    def test_a_one_day_suspension_ends_the_next_day(self):
        self.settings.suspension_days = 1
        subscription = self.in_state('suspended')
        self.assertEqual(subscription.suspension_ends_on, self.today)
        self.assertIsNone(subscription._liwan_timer_decision(self.today))
        self.today = self.day(1)
        subscription._liwan_settle_timers()
        self.assertEqual((subscription.status, subscription.ended_on), ('ended', self.today))

    def test_the_whole_life_by_daily_ticks_happens_on_the_exact_days(self):
        self.patch(type(self.env['ir.cron']), '_commit_progress', lambda cron, *args, **kwargs: float('inf'))
        subscription = self.make(founding_in=3)
        founding_end = subscription.founding_ends_on
        seen = {}
        for offset in range(0, 60):
            self.today = self.START + timedelta(days=offset)
            for _ in range(3):
                self.env['liwan.subscription']._liwan_run_timers()
            subscription.invalidate_recordset()
            seen.setdefault((subscription.status, bool(subscription.grace_ends_on)), self.today)
        grace_ends = founding_end + timedelta(days=6)
        suspended_on = grace_ends + timedelta(days=1)
        self.assertEqual(seen['founding', True], founding_end)
        self.assertEqual(seen['suspended', False], suspended_on)
        self.assertEqual(seen['ended', False], suspended_on + timedelta(days=30))
        self.assertEqual(subscription.log_ids.filtered(lambda row: row.kind == 'grace').mapped('new_date'), [grace_ends])
        self.assertEqual(len(subscription.log_ids.filtered(lambda row: row.kind == 'status')), 2)

    def test_the_run_never_double_sends_a_notice_over_many_ticks(self):
        self.patch(type(self.env['ir.cron']), '_commit_progress', lambda cron, *args, **kwargs: float('inf'))
        subscription = self.make(founding_in=3)
        for offset in range(0, 60):
            self.today = self.START + timedelta(days=offset)
            for _ in range(3):
                self.env['liwan.subscription']._liwan_run_timers()
        keys = self.env['liwan.subscription.notice'].search([('subscription_id', '=', subscription.id)]).mapped(
            lambda notice: (notice.kind, notice.reference_date, notice.step, notice.audience),
        )
        self.assertEqual(len(keys), len(set(keys)))
        customer_mails = [mail for mail in self.mails if mail['res_id'] == subscription.id]
        customer_notices = self.env['liwan.subscription.notice'].search([
            ('subscription_id', '=', subscription.id), ('audience', '=', 'customer'),
        ])
        self.assertEqual(len(customer_mails), len(customer_notices))

    def test_a_payment_on_the_last_grace_day_keeps_the_subscription_active(self):
        subscription = self.make(founding_in=0)
        charge = self.bill(subscription, 8101)
        subscription._liwan_settle_timers()
        self.today = subscription.grace_ends_on
        self.assertIsNone(subscription._liwan_timer_decision(self.today))
        self.assertEqual(subscription._liwan_report_invoice_paid(8101), 'applied')
        self.assertEqual((subscription.status, subscription.grace_ends_on), ('active', False))
        self.assertTrue(charge.settled_on)

    def test_a_payment_judged_before_the_timer_even_on_the_day_the_suspension_ended(self):
        subscription = self.make(founding_in=0)
        self.bill(subscription, 8110)
        subscription._liwan_settle_timers()
        self.today = subscription.grace_ends_on + timedelta(days=1)
        subscription._liwan_settle_timers()
        self.today = subscription.suspension_ends_on + timedelta(days=1)
        self.assertEqual(subscription._liwan_timer_decision(self.today), 'end_suspension')
        self.assertEqual(subscription._liwan_report_invoice_paid(8110), 'applied')
        self.assertEqual(subscription.status, 'active')
        self.assertIsNone(subscription._liwan_timer_decision(self.today))

    def test_a_payment_after_the_suspension_ended_is_a_payment_on_an_ended_subscription(self):
        subscription = self.make(founding_in=0)
        self.bill(subscription, 8120)
        subscription._liwan_settle_timers()
        self.today = subscription.grace_ends_on + timedelta(days=1)
        subscription._liwan_settle_timers()
        self.today = subscription.suspension_ends_on + timedelta(days=1)
        subscription._liwan_settle_timers()
        self.assertEqual(subscription.status, 'ended')
        self.assertEqual(subscription._liwan_report_invoice_paid(8120), 'ended_payment')
        self.assertEqual(subscription.status, 'ended')

    def test_a_stopped_renewal_is_never_suspended_however_overdue(self):
        subscription = self.active()
        subscription._liwan_stop_renewal('leaving')
        self.today = subscription.paid_until
        subscription._liwan_settle_timers()
        self.assertEqual((subscription.status, subscription.grace_ends_on), ('active', False))
        self.today += timedelta(days=1)
        subscription._liwan_settle_timers()
        self.assertEqual(subscription.status, 'ended')
        self.assertEqual(subscription.ended_on, self.today)

    def test_stopping_is_refused_on_the_first_overdue_day_and_allowed_the_day_before(self):
        subscription = self.make()
        self.today = subscription.founding_ends_on - timedelta(days=1)
        subscription._liwan_stop_renewal('r')
        other = self.make()
        self.today = other.founding_ends_on
        self.refused(lambda: other._liwan_stop_renewal('r'), 409, 'conflict', reason='overdue')

    def test_a_stopped_founding_subscription_ends_on_its_first_billing_day(self):
        subscription = self.make()
        self.today = subscription.founding_ends_on - timedelta(days=1)
        subscription._liwan_stop_renewal('r')
        subscription._liwan_settle_timers()
        self.assertEqual(subscription.status, 'founding')
        self.today = subscription.founding_ends_on
        subscription._liwan_settle_timers()
        self.assertEqual(subscription.status, 'ended')

    def test_resuming_on_the_day_the_stopped_coverage_ran_out_is_too_late(self):
        subscription = self.active()
        subscription._liwan_stop_renewal('r')
        self.today = subscription.paid_until + timedelta(days=1)
        self.refused(lambda: subscription._liwan_resume_renewal('r'), 409, 'conflict', reason='not_billing')
        subscription._liwan_settle_timers()
        self.assertEqual(subscription.status, 'ended')

    def test_a_changed_grace_setting_never_moves_a_date_already_stored(self):
        subscription = self.make(founding_in=0)
        subscription._liwan_settle_timers()
        stored = subscription.grace_ends_on
        self.settings.grace_days = 1
        subscription._liwan_settle_timers()
        self.assertEqual(subscription.grace_ends_on, stored)
        self.today = stored
        self.assertIsNone(subscription._liwan_timer_decision(self.today))

    def test_the_grace_clock_of_the_second_period_starts_on_its_own_renewal_date(self):
        subscription = self.active()
        self.today = subscription.renewal_date
        renewal = self.today
        subscription._liwan_settle_timers()
        self.assertEqual(subscription.grace_ends_on, renewal + timedelta(days=6))
        self.today = renewal + timedelta(days=7)
        subscription._liwan_settle_timers()
        self.assertEqual(subscription.status, 'suspended')

    def test_a_cron_that_sleeps_for_months_still_walks_one_hop_per_tick(self):
        subscription = self.make(founding_in=0)
        self.today = self.day(500)
        hops = []
        for _ in range(6):
            hops.extend(decision for _, decision in subscription._liwan_settle_timers())
        self.assertEqual(hops, ['start_grace', 'suspend'])
        self.assertEqual(subscription.status, 'suspended')
        self.today += timedelta(days=30)
        self.assertEqual([decision for _, decision in subscription._liwan_settle_timers()], ['end_suspension'])
        self.assertEqual(subscription.status, 'ended')

    def test_the_never_invoiced_customer_is_never_suspended_when_an_invoicing_link_exists(self):
        """With a bridge linked and no invoice ever reported the grace clock never starts and the seller is alerted."""
        self.patch(type(self.env['liwan.subscription']), '_liwan_invoicing_linked', lambda record: True)
        subscription = self.make(founding_in=0)
        for offset in range(0, 40):
            self.today = self.day(offset, base=self.START)
            subscription._liwan_settle_timers()
        self.assertEqual((subscription.status, subscription.grace_ends_on), ('founding', False))


@tagged('post_install', '-at_install', 'liwan')
class TestRefundBoundaries(IndependentCase):
    """(6) ``_liwan_refund_allowed`` on every side of the first billing day."""

    def test_the_boundary_days(self):
        subscription = self.make(founding_in=10)
        founding_end = subscription.founding_ends_on
        for offset, expected in ((-11, True), (-1, True), (0, False), (1, False), (400, False)):
            self.today = founding_end + timedelta(days=offset)
            with self.subTest(offset=offset):
                self.assertEqual(subscription._liwan_refund_allowed()['allowed'], expected)
        self.today = founding_end - timedelta(days=1)
        self.assertEqual(subscription._liwan_refund_allowed(), {'allowed': True, 'reason': 'within_founding'})
        self.today = founding_end
        self.assertEqual(subscription._liwan_refund_allowed(), {'allowed': False, 'reason': 'after_founding'})

    def test_an_early_payment_stays_refundable_until_the_day_before_billing_starts(self):
        subscription = self.make(founding_in=10)
        self.today = self.day(5)
        self.assertEqual(self.pay(subscription), 'applied')
        self.assertTrue(subscription._liwan_refund_allowed()['allowed'])
        self.today = subscription.founding_ends_on
        self.assertFalse(subscription._liwan_refund_allowed()['allowed'])

    def test_the_refund_window_does_not_move_with_a_re_anchor(self):
        subscription = self.make(founding_in=0)
        self.today = self.day(40)
        self.settings.grace_days = 90
        self.assertEqual(self.pay(subscription), 'applied')
        self.assertTrue(subscription.anchor_date)
        self.assertEqual(subscription._liwan_refund_allowed(), {'allowed': False, 'reason': 'after_founding'})

    def test_a_payment_that_arrives_after_the_end_is_refundable_whenever_it_arrives(self):
        subscription = self.make(founding_in=0)
        self.bill(subscription, 8201)
        subscription._liwan_end('gone')
        self.today = self.day(100)
        self.assertEqual(subscription._liwan_refund_allowed()['allowed'], False)
        self.assertEqual(subscription._liwan_report_invoice_paid(8201), 'ended_payment')
        self.assertEqual(subscription._liwan_refund_allowed(), {'allowed': True, 'reason': 'payment_on_ended'})
        subscription._liwan_report_invoice_refunded(8201)
        self.assertEqual(subscription._liwan_refund_allowed(), {'allowed': False, 'reason': 'after_founding'})

    def test_a_period_paid_in_the_normal_way_is_not_a_payment_on_an_ended_subscription_when_ended_the_same_day(self):
        """The payment settled on the very day the subscription was ended by the seller, but BEFORE it ended: it was a
        delivered period, so the reason ``payment_on_ended`` (a refund outside the founding window) must not apply."""
        subscription = self.active()
        self.assertEqual(subscription._liwan_refund_allowed()['allowed'], False)
        subscription._liwan_end('same day')
        self.assertEqual(subscription._liwan_refund_allowed(), {'allowed': False, 'reason': 'after_founding'})


@tagged('post_install', '-at_install', 'liwan')
class TestMoneyEdgeCases(IndependentCase):
    """(8) Zero totals, the free-until rule, price edits around an invoice."""

    def test_a_subscription_of_free_lines_settles_by_the_timer_without_an_invoice(self):
        free = self.make(founding_in=0, lines=[{'product_id': self.crm.id, 'quantity': 3, 'unit_price': 0.0}])
        self.assertEqual(free._liwan_due_charges(), [])
        self.assertEqual(free._liwan_due_charge(self.today)['amount'], 0)
        free._liwan_settle_timers()
        charge = free.charge_ids
        self.assertEqual((free.status, charge.settlement, charge.invoice_id, charge.sequence), ('active', 'free', 0, 0))
        self.assertEqual(free.paid_until, period_end(free.founding_ends_on, 1, 0))
        self.assertEqual(free._liwan_settle_timers(), [])
        self.assertEqual(len(free.charge_ids), 1)

    def test_free_until_is_free_exactly_when_it_reaches_the_period_end(self):
        subscription = self.make_on(date(2027, 3, 10))
        end = period_end(date(2027, 3, 10), 1, 0)
        for free_until, billed in ((end, False), (end - timedelta(days=1), True), (end + timedelta(days=40), False), (date(2027, 3, 9), True)):
            with self.subTest(free_until=free_until):
                subscription._liwan_set_lines([
                    {'product_id': self.crm.id, 'quantity': 1, 'unit_price': 10.0, 'free_until': free_until},
                    {'product_id': self.desk.id, 'quantity': 1, 'unit_price': 5.0},
                ], 'r', expected_revision=subscription.revision, expected_lines=subscription._liwan_reviewed_lines())
                self.today = date(2027, 3, 10)
                due = subscription._liwan_due_charge(self.today)
                self.assertEqual(due['amount'], 15.0 if billed else 5.0)

    def test_a_free_period_is_followed_by_a_billed_one_and_the_first_free_one_still_moves_the_calendar(self):
        first_end = period_end(date(2027, 3, 10), 1, 0)
        subscription = self.make_on(date(2027, 3, 10), lines=[{'product_id': self.crm.id, 'quantity': 1, 'unit_price': 100.0, 'free_until': first_end}])
        self.today = date(2027, 3, 10)
        subscription._liwan_settle_timers()
        self.assertEqual((subscription.status, subscription.paid_until), ('active', first_end))
        self.today = subscription.renewal_date
        due = subscription._liwan_due_charge(self.today)
        self.assertEqual((due['amount'], due['sequence'], due['period_start']), (100.0, 1, self.today))

    def test_a_price_edit_while_an_invoice_is_open_never_changes_that_invoice_and_bills_the_next(self):
        subscription = self.active()
        self.today = subscription.renewal_date
        charge = self.bill(subscription, 8301)
        frozen = sorted((line.product_id.id, line.quantity, line.unit_price) for line in charge.line_ids)
        subscription._liwan_set_lines(
            [{'product_id': self.crm.id, 'quantity': 1, 'unit_price': 1.0}, {'product_id': self.desk.id, 'quantity': 1, 'unit_price': 1.0}], 'cut',
         expected_revision=subscription.revision, expected_lines=subscription._liwan_reviewed_lines(),
        )
        self.assertEqual(sorted((line.product_id.id, line.quantity, line.unit_price) for line in charge.line_ids), frozen)
        self.assertIsNone(subscription._liwan_due_charge(self.today))
        self.assertEqual(subscription._liwan_report_invoice_paid(8301), 'applied')
        self.today = subscription.renewal_date
        self.assertEqual(subscription._liwan_due_charge(self.today)['amount'], 2.0)

    def test_a_price_edit_in_founding_after_an_invoice_is_refused(self):
        subscription = self.make(founding_in=0)
        self.bill(subscription, 8310)
        self.refused(
            lambda: subscription._liwan_set_lines([{'product_id': self.crm.id, 'quantity': 1, 'unit_price': 1.0}], 'r', expected_revision=subscription.revision, expected_lines=subscription._liwan_reviewed_lines()),
            409, 'conflict', reason='charge_invoiced',
        )

    def test_a_founding_subscription_can_be_corrected_after_its_only_invoice_was_voided(self):
        """The invoice was voided, so the charge has no invoice: the seller must be able to fix the lines (the next
        invoice rebuilds the charge from them)."""
        subscription = self.make(founding_in=0)
        self.bill(subscription, 8320)
        subscription._liwan_report_invoice_voided(8320)
        subscription._liwan_set_lines([{'product_id': self.crm.id, 'quantity': 1, 'unit_price': 10.0}], 'fix after void', expected_revision=subscription.revision, expected_lines=subscription._liwan_reviewed_lines())
        charge = self.bill(subscription, 8321)
        self.assertEqual(sorted(charge.line_ids.mapped('unit_price')), [10.0])

    def test_the_founding_end_can_move_after_the_only_invoice_was_voided(self):
        subscription = self.make(founding_in=0)
        self.bill(subscription, 8330)
        subscription._liwan_report_invoice_voided(8330)
        subscription._liwan_set_founding_end(self.day(10), 'extend after void')
        self.assertEqual(subscription.founding_ends_on, self.day(10))

    def test_a_re_issued_invoice_after_a_void_takes_the_current_prices(self):
        subscription = self.active()
        self.today = subscription.renewal_date
        self.bill(subscription, 8340)
        subscription._liwan_report_invoice_voided(8340)
        subscription._liwan_set_lines(
            [{'product_id': self.crm.id, 'quantity': 2, 'unit_price': 50.0}, {'product_id': self.desk.id, 'quantity': 1, 'unit_price': 1.0}], 'r',
         expected_revision=subscription.revision, expected_lines=subscription._liwan_reviewed_lines(),
        )
        charge = self.bill(subscription, 8341)
        self.assertEqual(sorted(charge.line_ids.mapped(lambda line: line.quantity * line.unit_price)), [1.0, 100.0])
        self.assertEqual(len(subscription.charge_ids), 2)

    def test_the_cycle_change_is_refused_once_a_charge_row_exists(self):
        subscription = self.make(founding_in=0)
        self.bill(subscription, 8350)
        self.refused(
            lambda: subscription._liwan_change_cycle('yearly', {self.crm.id: 1, self.desk.id: 1}, 'r'), 409, 'conflict', reason='charge_invoiced',
        )

    def test_a_cycle_change_needs_the_price_of_every_line_and_no_other(self):
        subscription = self.make()
        self.refused(lambda: subscription._liwan_change_cycle('yearly', {self.crm.id: 1}, 'r'), 422, 'invalid', field='prices')
        extra = self.product('Extra', 'APP-EXTRA', 1.0)
        self.refused(
            lambda: subscription._liwan_change_cycle('yearly', {self.crm.id: 1, self.desk.id: 1, extra.id: 1}, 'r'), 422, 'invalid', field='prices',
        )
        self.assertEqual(subscription.cycle, 'monthly')


@tagged('post_install', '-at_install', 'liwan')
class TestRouteAuthorization(IndependentCase):
    """(7) Every route against every capability set, other companies, the closed feature, bad bodies and envelopes."""

    def setUp(self):
        super().setUp()
        self.subscription = self.make(external_ref='AUTH-1')
        self.base = f'{SUBSCRIPTIONS}/{self.subscription.id}'

    def routes(self, base=None, subscription_id=None):
        base = base or self.base
        return (
            ('GET', SUBSCRIPTIONS, None, READ),
            ('GET', base, None, READ),
            ('GET', f'{base}/log', None, READ),
            ('GET', f'{SUBSCRIPTIONS}/settings', None, READ),
            ('POST', SUBSCRIPTIONS, {'customer_id': self.new_party().id, 'lines': [{'product_id': self.crm.id, 'quantity': 1}], 'admin_name': 'A', 'admin_login': 'a@x.sa'}, MANAGE),
            ('PATCH', base, {'reason': 'r', 'admin_name': 'N', 'expected_revision': self.subscription.revision}, MANAGE),
            ('PUT', f'{base}/lines', {**self.lines_review(self.subscription), 'reason': 'r', 'lines': [{'product_id': self.crm.id, 'quantity': 2}]}, MANAGE),
            ('POST', f'{base}/cycle', {'reason': 'r', 'cycle': 'yearly', 'prices': [{'product_id': self.crm.id, 'unit_price': 1}, {'product_id': self.desk.id, 'unit_price': 1}]}, MANAGE),
            ('POST', f'{base}/founding-end', {'reason': 'r', 'founding_ends_on': self.day(40).isoformat()}, MANAGE),
            ('POST', f'{base}/renewal/stop', {'reason': 'r'}, MANAGE),
            ('POST', f'{base}/renewal/resume', {'reason': 'r'}, MANAGE),
            ('POST', f'{base}/activate', {'reason': 'r', **period_json(billing_period(self.day()))}, ACTIVATE),
            ('POST', f'{base}/cover', {'reason': 'r', **period_json(billing_period(self.day()))}, ACTIVATE),
            ('POST', f'{base}/end', {'reason': 'r'}, END),
        )

    def test_the_whole_matrix_of_routes_by_capability(self):
        users = {
            'outsider': (self.outsider, set()), 'reader': (self.reader, {READ}), 'manage': (self.manage_only, {READ, MANAGE}),
            'activate': (self.activate_only, {READ, ACTIVATE}), 'end': (self.end_only, {READ, END}),
        }
        for method, path, payload, needed in self.routes():
            for name, (user, held) in users.items():
                if needed in held:
                    continue
                with self.subTest(route=f'{method} {path}', user=name):
                    before = self.snap(self.subscription)
                    self.assertEqual(self.call(user, method, path, payload, expect=403)['code'], 'forbidden')
                    self.assertEqual(self.snap(self.subscription), before)

    def test_the_settings_write_needs_its_own_capability_even_for_the_other_sensitive_ones(self):
        path = f'{SUBSCRIPTIONS}/settings'
        for user in (self.outsider, self.reader, self.manage_only, self.activate_only, self.end_only):
            self.assertEqual(self.call(user, 'PUT', path, {'revision': 1, 'grace_days': 3}, expect=403)['code'], 'forbidden')
        self.assertEqual(self.settings.grace_days, 7)

    def test_another_companys_subscription_is_404_on_every_route_and_changes_nothing(self):
        other_company = self.env['res.company'].create({'name': 'Hidden subscriptions company'})
        hidden = self.env['liwan.subscription'].create({
            'company_id': other_company.id, 'partner_id': self.new_party().id, 'currency_id': other_company.currency_id.id,
            'admin_name': 'X', 'admin_login': 'x@x.sa', 'cycle': 'monthly', 'founding_ends_on': self.day(10),
        })
        before = self.snap(hidden)
        for method, path, payload, needed in self.routes(base=f'{SUBSCRIPTIONS}/{hidden.id}'):
            if not path.startswith(f'{SUBSCRIPTIONS}/{hidden.id}'):
                continue
            with self.subTest(route=f'{method} {path}'):
                self.assertEqual(self.call(self.manager, method, path, payload, expect=404)['code'], 'not_found')
        self.assertEqual(self.snap(hidden), before)

    def test_a_customer_of_another_company_cannot_be_subscribed(self):
        other_company = self.env['res.company'].create({'name': 'Hidden customer company'})
        stranger = self.env['res.partner'].create({'name': 'Stranger', 'is_company': True, 'company_id': other_company.id})
        body = self.call(self.manager, 'POST', SUBSCRIPTIONS, {
            'customer_id': stranger.id, 'lines': [{'product_id': self.crm.id, 'quantity': 1}], 'admin_name': 'A', 'admin_login': 'a@x.sa',
        }, expect=422)
        self.assertEqual((body['code'], body['field']), ('invalid', 'customer_id'))

    def test_a_closed_feature_refuses_every_route_and_changes_nothing(self):
        set_probe_feature(self, key='subscriptions.enabled', enabled=False)
        before = self.snap(self.subscription)
        for method, path, payload, needed in self.routes():
            with self.subTest(route=f'{method} {path}'):
                self.assertEqual(self.api_as(self.manager, method, path, payload).status_code, 403)
        self.assertEqual(self.snap(self.subscription), before)

    def test_mass_assignment_of_state_through_a_body_is_422_on_that_key(self):
        for key, value in (('status', 'active'), ('paid_until', '2030-01-01'), ('revision', 99), ('company_id', 1), ('grace_ends_on', '2030-01-01'), ('currency_id', 1)):
            with self.subTest(key=key):
                body = self.call(self.manager, 'POST', SUBSCRIPTIONS, {
                    'customer_id': self.new_party().id, 'lines': [{'product_id': self.crm.id, 'quantity': 1}],
                    'admin_name': 'A', 'admin_login': 'a@x.sa', key: value,
                }, expect=422)
                self.assertEqual((body['code'], body['field']), ('invalid', key))
                body = self.call(self.manager, 'PATCH', self.base, {'reason': 'r', 'admin_name': 'B', 'expected_revision': self.subscription.revision, key: value}, expect=422)
                self.assertEqual((body['code'], body['field']), ('invalid', key))
        self.assertEqual((self.subscription.status, self.rev(self.subscription)), ('founding', 1))

    def test_the_sensitive_actions_demand_a_real_reason(self):
        self.today = self.subscription.founding_ends_on
        settle = period_json(billing_period(self.today))
        for path, extra in (('activate', settle), ('cover', settle), ('end', {}), ('renewal/stop', {})):
            for reason in ('', '   ', 'x' * 501, None, 5):
                with self.subTest(path=path, reason=reason):
                    body = self.call(self.manager, 'POST', f'{self.base}/{path}', {'reason': reason, **extra}, expect=422)
                    self.assertEqual((body['code'], body['field']), ('invalid', 'reason'))
        self.assertEqual(self.subscription.status, 'founding')

    def test_the_activation_of_a_founding_subscription_one_day_early_is_refused_and_on_the_day_allowed(self):
        self.today = self.subscription.founding_ends_on - timedelta(days=1)
        payload = {'reason': 'cash', **period_json(billing_period(self.subscription.founding_ends_on))}
        body = self.call(self.activate_only, 'POST', f'{self.base}/activate', payload, expect=409)
        self.assertEqual(body['details']['reason'], 'founding_not_ended')
        self.today = self.subscription.founding_ends_on
        body = self.call(self.activate_only, 'POST', f'{self.base}/activate', payload)
        self.assertEqual((body['status'], body['charges'][0]['settlement']), ('active', 'manual'))

    def test_lists_are_envelopes_even_when_empty_or_paged_past_the_end(self):
        log = self.call(self.reader, 'GET', f'{self.base}/log?offset=500')
        self.assertEqual((set(log), log['items'], log['total']), ({'items', 'total'}, [], 1))
        listing = self.call(self.reader, 'GET', f'{SUBSCRIPTIONS}?status=ended')
        self.assertEqual((set(listing), listing['items'], listing['total']), ({'items', 'total'}, [], 0))
        huge = self.call(self.reader, 'GET', f'{SUBSCRIPTIONS}?limit=999999999')
        self.assertLessEqual(len(huge['items']), 1000)
        self.assertEqual(self.call(self.reader, 'GET', f'{SUBSCRIPTIONS}?q=%25')['total'] >= 0, True)

    def test_a_non_numeric_or_negative_id_is_not_found_not_a_server_error(self):
        for tail in ('abc', '0', '-3'):
            response = self.api_as(self.reader, 'GET', f'{SUBSCRIPTIONS}/{tail}')
            self.assertIn(response.status_code, (404, 422), (tail, response.status_code))

    def test_a_seller_assigned_by_id_must_be_an_internal_user(self):
        portal_like = self.env['res.users'].search([('share', '=', True)], limit=1)
        if portal_like:
            body = self.call(self.manager, 'PATCH', self.base, {'reason': 'r', 'user_id': portal_like.id}, expect=422)
            self.assertEqual(body['field'], 'user_id')

    def test_ending_by_route_is_idempotent_in_effect_the_second_call_is_409(self):
        self.call(self.end_only, 'POST', f'{self.base}/end', {'reason': 'r'})
        body = self.call(self.end_only, 'POST', f'{self.base}/end', {'reason': 'again'}, expect=409)
        self.assertEqual(body['details']['reason'], 'ended')
        self.assertEqual(self.rev(self.subscription), 2)
