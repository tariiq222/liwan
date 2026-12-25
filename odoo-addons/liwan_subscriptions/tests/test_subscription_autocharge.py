# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The automatic charge of a renewal: one attempt per period whatever stops the run, and an outcome read from the attempt."""
from datetime import timedelta
from unittest.mock import patch

from psycopg2.errors import LockNotAvailable

from odoo import SUPERUSER_ID, Command, api, fields
from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import LiwanSubscriptionsCase
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_payments.models.payer_service import (
    OPEN_CHECKOUT,
    UNRESOLVED_CHARGE,
)
from odoo.addons.liwan_payments.models.payments_charge_service import (
    CRON_RESOLVE_AFTER,
)
from odoo.addons.liwan_payments.tests.test_saved_cards import (
    CommittedChargeCase,
    FakeGateway,
    SavedCardCase,
    payment_for,
)
from odoo.addons.liwan_subscriptions.models.subscription_charge import (
    AUTOCHARGE_REASONS,
)

AUTOCHARGE_LOGGER = 'odoo.addons.liwan_subscriptions.models.subscription_autocharge'
TRANSPORT = 'odoo.addons.payment.models.payment_provider.requests.request'


def stopping(env, model, method, before=True):
    """``method`` of ``model`` raises, before or after it did its work: what a run that died there leaves behind."""
    original = getattr(type(env[model]), method)

    def dying(records, *args, **kwargs):
        if not before:
            original(records, *args, **kwargs)
        raise ZeroDivisionError
    return patch.object(type(env[model]), method, dying)


class RiyalSubscriptionsCase(LiwanSubscriptionsCase):
    """The Subscriptions fixture on a company in riyals, set before the payments fixture posts its first invoice."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        sar = cls.env.ref('base.SAR')
        sar.active = True
        cls.company.currency_id = sar


class AutochargeCase(SavedCardCase, RiyalSubscriptionsCase):
    """An active subscription whose renewal has a real posted invoice, and a gateway that answers through a fake transport."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for key in ('subscriptions.enabled', 'payments.enabled'):
            set_probe_feature(cls, key=key, enabled=True)

    def setUp(self):
        super().setUp()
        # An attempt is stamped by the database clock, so the moment it is judged by follows the real one here.
        self.moment = fields.Datetime.now()
        self.card_count = 0

    def bill(self, subscription, invoice_id=None):
        """As the bridge does it: a posted invoice of the customer, reported for the charge that is next."""
        return super().bill(subscription, invoice_id or self.invoice_for(subscription.partner_id).id)

    def give_card(self, subscription):
        self.card_count += 1
        return self.save_card(partner=subscription.partner_id, token_id=f'token_autocharge_{self.card_count}')

    def renewal(self, card=True, ahead=0):
        """The charge row of a renewal invoiced ``ahead`` days before it is due (the day it is due by default)."""
        self.today = self.START
        subscription = self.active()
        if card:
            self.give_card(subscription)
        self.today = subscription.renewal_date - timedelta(days=ahead)
        charge = self.bill(subscription)
        self.assertEqual(charge.autocharge_state, 'due')
        return charge

    def tick(self, times=1):
        self.env.flush_all()
        for _run in range(times):
            self.env['liwan.subscription.charge']._liwan_run_autocharges()
            self.env.invalidate_all()

    def move_of(self, charge):
        return self.env['account.move'].browse(charge.invoice_id)

    def standing(self, charge):
        return charge.autocharge_state, charge.autocharge_reason

    def told(self, charge, kind):
        """The notices of ``kind`` about ``charge``, as their audiences."""
        return self.env['liwan.subscription.notice'].search([
            ('subscription_id', '=', charge.subscription_id.id), ('kind', '=', kind),
            ('reference_date', '=', charge.due_on), ('step', '=', charge.id),
        ]).mapped('audience')

    def seller_steps(self, charge, kind):
        """The steps of the seller's notices of ``kind``, whatever their day."""
        return self.env['liwan.subscription.notice'].search([
            ('subscription_id', '=', charge.subscription_id.id), ('kind', '=', kind), ('audience', '=', 'seller'),
        ]).mapped('step')

    def pay_by_bank(self, charge):
        self.env['account.payment.register'].with_context(
            active_model='account.move', active_ids=[charge.invoice_id],
        ).create({})._create_payments()
        self.env.invalidate_all()
        self.assertIn(self.move_of(charge).payment_state, ('in_payment', 'paid'))

    def receive_without_recording(self, attempt):
        """The money of ``attempt`` arrived and nothing recorded it on the invoice."""
        attempt.write({'state': 'done', 'last_state_change': fields.Datetime.now()})

    def alerts(self, charge):
        return charge.subscription_id.log_ids.filtered(lambda row: row.kind == 'alert').mapped('detail')

    def decline(self):
        self.gateway.on('POST', '/payments', lambda _path, body: (201, payment_for(body, 'failed', source={'response_code': '51'})))

    def accept(self):
        self.gateway.on('POST', '/payments', lambda _path, body: (201, payment_for(body)))

    def no_answer(self):
        self.gateway.on('POST', '/payments', self.timeout_on_post)

    def settle_by_payments_cron(self, attempt, status):
        """The payments cron asks about ``attempt`` and finds its payment in ``status``."""
        self.holds_payment_as(status)
        self.age(attempt, CRON_RESOLVE_AFTER + timedelta(minutes=1))
        self.unstamp(attempt)
        self.service._liwan_cron_resolve_card_charges()
        self.env.invalidate_all()

    def void(self, charge):
        """The invoice is cancelled and reported voided, as the bridge does."""
        move = self.move_of(charge)
        move.button_draft()
        move.button_cancel()
        self.assertEqual(charge.subscription_id._liwan_report_invoice_voided(move.id), 'applied')
        return move

    def assert_never_charged(self, charge, state, reason=False):
        self.tick(2)
        self.assertEqual(self.standing(charge), (state, reason))
        self.assertFalse(self.gateway.posts())
        self.assertEqual(self.told(charge, 'charge_failed') + self.told(charge, 'charge_unknown'), [])


@tagged('post_install', '-at_install', 'liwan')
class TestRenewalIsCharged(AutochargeCase):

    def test_a_renewal_is_charged_once_and_recorded_paid(self):
        charge = self.renewal()
        self.tick()
        attempt = self.attempts(self.move_of(charge))
        self.assertEqual((self.standing(charge), charge.autocharge_tx_id), (('paid', False), attempt))
        self.assertEqual(self.move_of(charge).payment_state, 'paid')
        logged = len(charge.subscription_id.log_ids)
        self.tick(2)
        self.assertEqual((len(self.gateway.posts()), len(self.attempts(self.move_of(charge)))), (1, 1))
        self.assertEqual((charge.autocharge_state, len(charge.subscription_id.log_ids)), ('paid', logged))
        self.assertEqual(self.alerts(charge), [])

    def test_the_queueing_wakes_the_cron_and_only_for_a_renewal(self):
        woken = []
        self.patch(type(self.env['ir.cron']), '_trigger', lambda record, at=None: woken.append(record.id))
        cron = self.env.ref('liwan_subscriptions.ir_cron_liwan_subscriptions_autocharge')
        self.assertEqual((cron.user_id.id, cron.active), (SUPERUSER_ID, True))
        subscription = self.active()
        self.assertEqual((woken.count(cron.id), subscription.charge_ids.autocharge_state), (0, False))
        self.today = subscription.renewal_date
        self.bill(subscription)
        self.assertEqual(woken.count(cron.id), 1)

    def test_an_invoice_sent_early_is_charged_on_the_day_it_is_due(self):
        charge = self.renewal(ahead=3)
        self.tick()
        self.assertEqual((charge.autocharge_state, self.gateway.posts()), ('due', []))
        self.today = charge.due_on
        self.tick()
        self.assertEqual((charge.autocharge_state, len(self.gateway.posts())), ('paid', 1))

    def test_a_hosted_checkout_that_may_still_be_paid_delays_the_charge_until_it_expires(self):
        charge = self.renewal()
        hosted = self.moyasar_transaction(invoice_ids=[Command.set([charge.invoice_id])])
        self.tick(2)
        self.assertEqual((self.standing(charge), self.gateway.posts()), (('due', False), []))
        self.age(hosted, OPEN_CHECKOUT + timedelta(hours=3))
        self.tick()
        self.assertEqual((charge.autocharge_state, len(self.gateway.posts())), ('paid', 1))

    def test_a_payment_on_its_way_delays_the_charge(self):
        charge = self.renewal()
        self.moyasar_transaction(invoice_ids=[Command.set([charge.invoice_id])]).state = 'pending'
        self.tick()
        self.assertEqual((self.standing(charge), self.gateway.posts()), (('due', False), []))

    def test_the_card_can_be_read_by_a_reader_and_the_export_names_the_attempt_by_its_id(self):
        charge = self.renewal()
        self.tick()
        row = charge.with_user(self.reader).read(['autocharge_state', 'autocharge_tx_id'])[0]
        self.assertEqual((row['autocharge_state'], row['autocharge_tx_id'][0]), ('paid', charge.autocharge_tx_id.id))
        dataset = next(
            item for item in self.env['liwan.tenant.export.hooks']._liwan_export_datasets()
            if item['key'] == 'subscription_charges'
        )
        rows = dataset['rows'](charge.id - 1, 1)[0]
        self.assertEqual(rows[0][dataset['header'].index('autocharge_tx_id')], charge.autocharge_tx_id.id)


@tagged('post_install', '-at_install', 'liwan')
class TestRenewalIsNotCharged(AutochargeCase):

    def test_the_first_invoice_of_a_founding_subscription_is_never_queued(self):
        subscription = self.make(founding_in=0)
        self.give_card(subscription)
        charge = self.bill(subscription)
        self.assert_never_charged(charge, False)

    def test_a_customer_without_a_card_keeps_the_ordinary_pay_link_in_silence(self):
        charge = self.renewal(card=False)
        self.assert_never_charged(charge, 'skipped', 'no_card')
        self.assertEqual((self.alerts(charge), self.move_of(charge).payment_state), ([], 'not_paid'))

    def test_a_subscription_that_stopped_renewing_was_suspended_or_ended_is_skipped(self):
        def suspend(subscription):
            subscription._liwan_transition('suspended', 'timer', 'grace_over', {'suspension_ends_on': self.day(30)})

        for label, change in (
            ('stopped', lambda subscription: subscription._liwan_write({'renewal_stopped': True})),
            ('suspended', suspend),
            ('ended', lambda subscription: subscription._liwan_end('over')),
        ):
            with self.subTest(label):
                charge = self.renewal()
                change(charge.subscription_id)
                self.assert_never_charged(charge, 'skipped')

    def test_a_period_covered_by_hand_is_skipped(self):
        charge = self.renewal()
        charge.subscription_id._liwan_manual_settle('cheque', 'cover', charge.period_start, charge.period_end)
        self.assert_never_charged(charge, 'skipped')

    def test_an_invoice_paid_another_way_is_skipped(self):
        charge = self.renewal()
        self.pay_by_bank(charge)
        self.assert_never_charged(charge, 'skipped', 'already_paid')

    def test_a_cancelled_or_credited_invoice_is_skipped(self):
        def cancel(move):
            move.button_draft()
            move.button_cancel()

        for label, change in (
            ('cancelled', cancel),
            ('credited', lambda move: move._reverse_moves([{'date': move.date}], cancel=True)),
        ):
            with self.subTest(label):
                charge = self.renewal()
                change(self.move_of(charge))
                self.assert_never_charged(charge, 'skipped', 'not_payable')

    def test_a_credit_note_that_is_not_reconciled_yet_holds_the_charge(self):
        charge = self.renewal()
        move = self.move_of(charge)
        note = move._reverse_moves([{'date': move.date}])
        note.action_post()
        note.line_ids.remove_move_reconcile()  # Stock settles a new credit note with its invoice; a person may undo it.
        self.assertTrue(note.amount_residual and move.amount_residual)
        self.assert_never_charged(charge, 'due')
        (move | note).line_ids.filtered(lambda line: line.account_id.account_type == 'asset_receivable').reconcile()
        self.assert_never_charged(charge, 'skipped', 'not_payable')

    def test_an_invoice_of_another_customer_or_that_does_not_exist_is_never_sent(self):
        self.today = self.START
        subscription = self.active()
        self.give_card(subscription)
        self.today = subscription.renewal_date
        charge = self.bill(subscription, self.invoice.id)
        self.assert_never_charged(charge, 'skipped', 'not_payable')
        subscription._liwan_report_invoice_voided(self.invoice.id)
        charge = self.bill(subscription, 987654321)
        self.assertEqual(charge.autocharge_state, 'due')
        self.assert_never_charged(charge, 'skipped', 'not_payable')

    def test_every_refusal_of_the_service_has_its_place(self):
        charge = self.renewal()
        answers = {
            'busy': ('due', False), 'in_progress': ('due', False), 'no_card': ('skipped', 'no_card'),
            'not_supported': ('skipped', 'not_supported'), 'not_payable': ('skipped', 'not_payable'),
            'already_paid': ('skipped', 'already_paid'), 'token_other_owner': ('skipped', 'token_other_owner'),
        }
        for reason, expected in answers.items():
            with self.subTest(reason):
                charge._liwan_autocharge_write('due')
                answer = {'state': 'refused', 'reason': reason, 'transaction_id': None}
                with patch.object(type(self.service), '_liwan_charge_invoice', lambda *_args, answer=answer: answer):
                    self.tick()
                self.assertEqual(self.standing(charge), expected)
        self.assertEqual(self.alerts(charge), [])

    def test_every_reason_an_attempt_can_end_with_can_be_stored(self):
        ends = set(dict(self.env['payment.transaction']._fields['liwan_charge_reason'].selection)) - {'paid_after_ended'}
        self.assertLessEqual(ends, set(AUTOCHARGE_REASONS))

    def test_a_closed_gate_holds_the_charge_and_not_the_record_of_an_outcome(self):
        waiting = self.renewal()
        self.outward = False
        self.tick()
        self.assertEqual((waiting.autocharge_state, self.gateway.posts()), ('due', []))
        self.outward = True
        set_probe_feature(self, key='payments.enabled', enabled=False)
        self.tick()
        self.assertEqual((waiting.autocharge_state, self.gateway.posts()), ('due', []))
        set_probe_feature(self, key='payments.enabled', enabled=True)
        self.no_answer()
        self.tick()
        self.assertEqual(waiting.autocharge_state, 'pending')
        self.outward = False
        set_probe_feature(self, key='payments.enabled', enabled=False)
        self.settle_by_payments_cron(waiting.autocharge_tx_id, 'paid')
        self.tick()
        self.assertEqual((waiting.autocharge_state, len(self.gateway.posts())), ('paid', 1))

    def test_nothing_runs_while_the_application_is_closed(self):
        charge = self.renewal()
        set_probe_feature(self, key='subscriptions.enabled', enabled=False)
        self.assert_never_charged(charge, 'due')


@tagged('post_install', '-at_install', 'liwan')
class TestAutochargeOutcomes(AutochargeCase):

    def test_a_decline_leaves_the_invoice_open_and_tells_the_seller_once(self):
        charge = self.renewal()
        subscription = charge.subscription_id
        before = (subscription.status, subscription.grace_ends_on, subscription.paid_until, subscription.revision)
        self.mails.clear()
        self.decline()
        self.tick(3)
        self.assertEqual(self.standing(charge), ('failed', 'declined'))
        self.assertEqual((len(self.gateway.posts()), self.move_of(charge).payment_state), (1, 'not_paid'))
        self.assertEqual((self.told(charge, 'charge_failed'), self.mails), (['seller'], []))
        self.assertEqual(self.alerts(charge), [f'automatic charge of invoice {charge.invoice_id}: declined'])
        self.assertEqual(
            (subscription.status, subscription.grace_ends_on, subscription.paid_until, subscription.revision), before,
        )

    def test_authentication_waits_for_the_void_then_fails_and_a_late_capture_is_paid(self):
        charge = self.renewal()
        self.demand_authentication()
        self.holds_payment_as('initiated')
        self.tick(2)
        attempt = charge.autocharge_tx_id
        self.assertEqual((self.standing(charge), attempt.state), (('pending', False), 'draft'))
        self.assertEqual(self.told(charge, 'charge_failed'), [], 'the answer said failed while the attempt was still open')
        self.settle_by_payments_cron(attempt, 'voided')
        self.tick(2)
        self.assertEqual(self.standing(charge), ('failed', 'authentication_required'))
        self.assertEqual(self.told(charge, 'charge_failed'), ['seller'])
        self.settle_by_payments_cron(attempt, 'paid')
        self.tick(2)
        self.assertEqual((self.standing(charge), len(self.gateway.posts())), (('paid', False), 1))
        self.assertEqual((self.told(charge, 'charge_unknown'), self.seller_steps(charge, 'double_payment')), ([], []))

    def test_no_answer_is_pending_until_the_payments_cron_settles_it(self):
        for status, expected in (('paid', ('paid', False)), ('failed', ('failed', 'declined'))):
            with self.subTest(status):
                self.gateway.sent.clear()
                self.no_answer()
                charge = self.renewal()
                self.tick(2)
                self.assertEqual(self.standing(charge), ('pending', False))
                self.settle_by_payments_cron(charge.autocharge_tx_id, status)
                self.tick()
                self.assertEqual((self.standing(charge), len(self.gateway.posts())), (expected, 1))

    def test_an_outcome_that_does_not_come_for_a_day_is_told_to_the_team_once(self):
        self.no_answer()
        charge = self.renewal()
        self.tick()
        self.assertEqual(self.told(charge, 'charge_unknown'), [])
        self.manage_only.partner_id.email = 'manage.only@example.sa'
        self.mails.clear()
        self.moment += UNRESOLVED_CHARGE + timedelta(minutes=5)
        self.tick(3)
        self.assertEqual((charge.autocharge_state, self.told(charge, 'charge_unknown')), ('pending', ['team']))
        self.assertEqual(self.alerts(charge), [f'automatic charge of invoice {charge.invoice_id}: unreachable'])
        self.assertEqual(len(self.mails), 1)
        self.assertIn('is being checked', self.mails[0]['body'])

    def test_a_payment_received_and_not_recorded_is_told_to_the_team(self):
        self.no_answer()
        charge = self.renewal()
        self.tick()
        self.receive_without_recording(charge.autocharge_tx_id)
        self.tick()
        self.assertEqual((charge.autocharge_state, self.told(charge, 'charge_unknown')), ('pending', []))
        self.moment += timedelta(hours=2)
        self.tick(2)
        self.assertEqual((charge.autocharge_state, self.told(charge, 'charge_unknown')), ('pending', ['team']))
        self.assertEqual(self.alerts(charge), [f'automatic charge of invoice {charge.invoice_id}: not_recorded'])

    def test_every_distinct_outcome_is_logged_once_and_the_team_is_told_once(self):
        self.no_answer()
        charge = self.renewal()
        self.tick()
        self.moment += UNRESOLVED_CHARGE + timedelta(minutes=5)
        self.tick(2)
        self.receive_without_recording(charge.autocharge_tx_id)
        self.tick(2)
        prefix = f'automatic charge of invoice {charge.invoice_id}'
        self.assertEqual(self.alerts(charge), [f'{prefix}: unreachable', f'{prefix}: not_recorded'])
        self.assertEqual((charge.autocharge_state, self.told(charge, 'charge_unknown')), ('pending', ['team']))

    def test_money_that_arrives_after_the_row_was_given_up_and_is_not_recorded_is_told_to_the_team(self):
        charge = self.renewal()
        self.demand_authentication()
        self.holds_payment_as('voided')
        self.tick()
        self.assertEqual(self.standing(charge), ('failed', 'authentication_required'))
        self.receive_without_recording(charge.autocharge_tx_id)
        self.tick()
        self.assertEqual(self.told(charge, 'charge_unknown'), [], 'it may still be recorded')
        self.moment += timedelta(hours=2)
        self.tick(3)
        self.assertEqual(self.standing(charge), ('failed', 'authentication_required'))
        self.assertEqual(self.told(charge, 'charge_unknown'), ['team'])
        self.assertEqual(len([detail for detail in self.alerts(charge) if detail.endswith('not_recorded')]), 1)

    def test_a_failure_after_the_period_was_settled_is_logged_and_does_not_say_the_invoice_is_open(self):
        self.no_answer()
        charge = self.renewal()
        self.tick()
        charge.subscription_id._liwan_manual_settle('cheque', 'cover', charge.period_start, charge.period_end)
        self.settle_by_payments_cron(charge.autocharge_tx_id, 'failed')
        self.tick(2)
        self.assertEqual((self.standing(charge), self.told(charge, 'charge_failed')), (('failed', 'declined'), []))
        self.assertEqual(self.alerts(charge), [f'automatic charge of invoice {charge.invoice_id}: declined'])

    def test_an_attempt_ended_by_a_key_change_is_unknown_and_never_charged_again(self):
        self.no_answer()
        charge = self.renewal()
        self.tick()
        attempt = charge.autocharge_tx_id
        attempt._liwan_charge_fail('key_replaced', 'replaced')
        self.accept()
        self.tick(3)
        self.assertEqual((self.standing(charge), len(self.gateway.posts())), (('unknown', 'key_replaced'), 1))
        self.assertEqual((self.told(charge, 'charge_unknown'), self.told(charge, 'charge_failed')), (['team'], []))
        self.assertEqual(len(self.alerts(charge)), 1)
        attempt._liwan_moyasar_settle_charge(payment_for(self.gateway.last_post))
        attempt._post_process()
        self.tick()
        self.assertEqual((charge.autocharge_state, len(self.gateway.posts())), ('paid', 1))


@tagged('post_install', '-at_install', 'liwan')
class TestMoneyInTheWrongPlace(AutochargeCase):
    """A row that ends paid while its money does not settle it tells the seller, with the events of the billing reports."""

    def pending(self):
        self.no_answer()
        charge = self.renewal()
        self.tick()
        self.assertEqual(charge.autocharge_state, 'pending')
        return charge

    def replace_invoice(self, charge):
        """The invoice is credited in full, reported voided as the bridge does, and made again; the first one."""
        first = self.move_of(charge)
        first._reverse_moves([{'date': first.date}], cancel=True)
        self.assertEqual(first.payment_state, 'reversed')
        self.assertEqual(charge.subscription_id._liwan_report_invoice_voided(first.id), 'applied')
        self.bill(charge.subscription_id)
        return first

    def capture(self, charge):
        self.settle_by_payments_cron(charge.autocharge_tx_id, 'paid')
        self.tick(2)
        self.assertEqual((charge.autocharge_state, len(self.gateway.posts())), ('paid', 1))
        self.assertEqual(self.told(charge, 'charge_unknown'), [])

    def test_an_invoice_paid_by_bank_and_then_captured_is_a_double_payment(self):
        charge = self.pending()
        self.pay_by_bank(charge)
        self.capture(charge)
        self.assertEqual((self.seller_steps(charge, 'double_payment'), self.seller_steps(charge, 'unknown_payment')), ([charge.id], []))
        self.assertEqual(self.alerts(charge), [f'automatic charge of invoice {charge.invoice_id}: double_payment'])

    def test_a_period_covered_by_hand_and_then_captured_is_a_double_payment(self):
        charge = self.pending()
        charge.subscription_id._liwan_manual_settle('cheque', 'cover', charge.period_start, charge.period_end)
        self.capture(charge)
        self.assertEqual(self.seller_steps(charge, 'double_payment'), [charge.id])

    def test_a_capture_on_an_invoice_replaced_while_it_was_pending_is_an_unknown_payment(self):
        charge = self.pending()
        replaced = self.replace_invoice(charge)
        self.capture(charge)
        self.assertEqual((self.seller_steps(charge, 'unknown_payment'), self.seller_steps(charge, 'double_payment')), ([replaced.id], []))
        self.assertEqual((self.move_of(charge).payment_state, charge.settlement), ('not_paid', False))

    def test_a_late_capture_after_a_failure_with_an_unpaid_replacement_is_an_unknown_payment(self):
        charge = self.renewal()
        self.demand_authentication()
        self.holds_payment_as('voided')
        self.tick()
        self.assertEqual(self.standing(charge), ('failed', 'authentication_required'))
        replaced = self.replace_invoice(charge)
        self.capture(charge)
        self.assertEqual(self.seller_steps(charge, 'unknown_payment'), [replaced.id])
        self.assertEqual((self.move_of(charge).payment_state, charge.settlement), ('not_paid', False))

    def test_what_a_billing_report_told_the_day_before_is_not_told_again(self):
        charge = self.pending()
        replaced = self.replace_invoice(charge)
        self.assertEqual(charge.subscription_id._liwan_report_invoice_paid(replaced.id), 'unknown')
        self.today += timedelta(days=1)
        self.capture(charge)
        self.assertEqual((self.seller_steps(charge, 'unknown_payment'), len(self.alerts(charge))), ([replaced.id], 1))

    def delete_and_replace_invoice(self, charge):
        """The invoice is reset, reported voided, deleted, and made again; the id of the deleted one."""
        first = self.void(charge)
        first_id = first.id
        first.with_context(force_delete=True).unlink()
        self.bill(charge.subscription_id)
        self.assertNotIn(charge.invoice_id, (0, first_id))
        self.env.invalidate_all()
        self.assertFalse(charge.autocharge_tx_id.invoice_ids)
        return first_id

    def test_a_capture_on_an_invoice_deleted_and_replaced_is_an_unknown_payment(self):
        def given_up():
            charge = self.renewal()
            self.demand_authentication()
            self.holds_payment_as('voided')
            self.tick()
            self.assertEqual(self.standing(charge), ('failed', 'authentication_required'))
            return charge

        for label, start in (('pending', self.pending), ('failed', given_up)):
            with self.subTest(label):
                self.gateway.sent.clear()
                charge = start()
                deleted_id = self.delete_and_replace_invoice(charge)
                self.capture(charge)
                self.assertEqual(self.seller_steps(charge, 'unknown_payment'), [deleted_id])
                self.assertEqual(self.seller_steps(charge, 'double_payment'), [])
                self.assertEqual((self.move_of(charge).payment_state, charge.settlement), ('not_paid', False))

    def test_what_was_told_of_a_deleted_invoice_the_day_before_is_not_told_again(self):
        charge = self.pending()
        deleted_id = self.delete_and_replace_invoice(charge)
        self.assertEqual(charge.subscription_id._liwan_report_invoice_paid(deleted_id), 'unknown')
        self.today += timedelta(days=1)
        self.capture(charge)
        self.assertEqual((self.seller_steps(charge, 'unknown_payment'), len(self.alerts(charge))), ([deleted_id], 1))

    def test_a_capture_on_an_invoice_deleted_after_a_cover_by_hand_is_a_double_payment(self):
        """A settled row keeps its invoice when that is voided, so no ``void`` entry names it."""
        charge = self.pending()
        charge.subscription_id._liwan_manual_settle('cheque', 'cover', charge.period_start, charge.period_end)
        move = self.move_of(charge)
        move.button_draft()
        self.assertEqual(charge.subscription_id._liwan_report_invoice_voided(move.id), 'settled')
        move.with_context(force_delete=True).unlink()
        self.capture(charge)
        self.assertEqual((self.seller_steps(charge, 'double_payment'), self.seller_steps(charge, 'unknown_payment')), ([charge.id], []))

    def test_a_payment_deleted_before_the_run_reads_the_attempt_ends_paid_and_is_told_to_the_team(self):
        charge = self.pending()
        attempt = charge.autocharge_tx_id
        self.settle_by_payments_cron(attempt, 'paid')
        payment = attempt.payment_id
        payment.action_draft()
        payment.with_context(force_delete=True).unlink()
        self.env.invalidate_all()
        self.assertEqual((attempt.state, attempt.is_post_processed, len(attempt.payment_id)), ('done', True, 0))
        self.tick(3)
        self.assertEqual((self.standing(charge), len(self.gateway.posts())), (('paid', False), 1))
        self.assertEqual((self.told(charge, 'charge_unknown'), self.seller_steps(charge, 'double_payment')), (['team'], []))
        self.assertEqual(self.alerts(charge), [f'automatic charge of invoice {charge.invoice_id}: payment_missing'])


@tagged('post_install', '-at_install', 'liwan')
class TestAutochargeRecovery(AutochargeCase):
    """A run that dies anywhere, and an invoice that is voided and made again: one attempt for the period."""

    def dies(self, model, method, before=True):
        with stopping(self.env, model, method, before), self.assertLogs(AUTOCHARGE_LOGGER, 'ERROR'):
            self.tick()

    def test_a_run_that_dies_after_the_claim_is_taken_up_and_charges_once(self):
        charge = self.renewal()
        self.dies('liwan.payments.service', '_liwan_charge_invoice')
        self.assertEqual((charge.autocharge_state, self.gateway.posts()), ('requested', []))
        self.tick(2)
        self.assertEqual((charge.autocharge_state, len(self.gateway.posts())), ('paid', 1))
        self.assertEqual(len(self.attempts(self.move_of(charge))), 1)

    def test_a_claimed_row_is_judged_again_before_the_next_run_charges_it(self):
        for label, change, expected in (
            ('ended', lambda charge: charge.subscription_id._liwan_end('over'), ('skipped', False)),
            ('stopped', lambda charge: charge.subscription_id._liwan_write({'renewal_stopped': True}), ('skipped', False)),
            ('paid', self.pay_by_bank, ('skipped', 'already_paid')),
            (
                'payments closed',
                lambda _charge: set_probe_feature(self, key='payments.enabled', enabled=False), ('requested', False),
            ),
        ):
            with self.subTest(label):
                charge = self.renewal()
                self.dies('liwan.payments.service', '_liwan_charge_invoice')
                self.assertEqual((self.standing(charge), len(self.attempts(self.move_of(charge)))), (('requested', False), 0))
                change(charge)
                self.assert_never_charged(charge, *expected)

    def test_a_run_that_dies_before_it_records_the_answer_reads_the_attempt_the_next_time(self):
        for route, expected in ((self.accept, ('paid', False)), (self.decline, ('failed', 'declined'))):
            with self.subTest(expected[0]):
                self.gateway.sent.clear()
                route()
                charge = self.renewal()
                self.dies('liwan.subscription.charge', '_liwan_autocharge_record')
                self.assertEqual(charge.autocharge_state, 'requested')
                self.tick(2)
                self.assertEqual((self.standing(charge), len(self.gateway.posts())), (expected, 1))

    def test_a_run_that_dies_while_it_records_writes_the_state_the_log_and_the_notice_together(self):
        self.decline()
        charge = self.renewal()
        self.dies('liwan.subscription', '_liwan_alert', before=False)
        self.assertEqual((charge.autocharge_state, self.told(charge, 'charge_failed'), self.alerts(charge)), ('requested', [], []))
        self.tick()
        self.assertEqual((self.standing(charge), self.told(charge, 'charge_failed')), (('failed', 'declined'), ['seller']))

    def test_a_voided_invoice_that_was_not_asked_for_leaves_its_replacement_to_be_charged(self):
        charge = self.renewal()
        first = self.void(charge)
        self.assertEqual(charge.autocharge_state, False)
        self.bill(charge.subscription_id)
        self.assertEqual(charge.autocharge_state, 'due')
        self.tick()
        self.assertEqual((charge.autocharge_state, len(self.gateway.posts()), self.attempts(first).ids), ('paid', 1, []))

    def test_a_voided_invoice_that_was_claimed_and_not_charged_lets_its_replacement_queue(self):
        for reissue_first in (False, True):
            with self.subTest(reissue_first=reissue_first):
                self.gateway.sent.clear()
                charge = self.renewal()
                self.dies('liwan.payments.service', '_liwan_charge_invoice')
                self.void(charge)
                self.assertEqual(charge.autocharge_state, 'requested')
                if not reissue_first:
                    self.tick()
                    self.assertEqual(charge.autocharge_state, False)
                self.bill(charge.subscription_id)
                self.tick(2)
                self.assertEqual((charge.autocharge_state, len(self.gateway.posts())), ('paid', 1))

    def test_the_replacement_of_an_invoice_with_an_attempt_is_never_charged(self):
        self.no_answer()
        pending = self.renewal()
        self.tick()
        pending.subscription_id._liwan_report_invoice_voided(pending.invoice_id)
        self.bill(pending.subscription_id)
        self.accept()
        self.tick()
        self.assertEqual((pending.autocharge_state, len(self.gateway.posts())), ('pending', 1))
        self.decline()
        failed = self.renewal()
        self.tick()
        self.void(failed)
        self.bill(failed.subscription_id)
        self.accept()
        self.tick()
        self.assertEqual((self.standing(failed), len(self.gateway.posts())), (('failed', 'declined'), 2))

    def test_the_replacement_of_an_invoice_whose_attempt_is_unknown_is_never_charged(self):
        self.no_answer()
        charge = self.renewal()
        self.tick()
        charge.autocharge_tx_id._liwan_charge_fail('key_replaced', 'replaced')
        self.tick()
        self.assertEqual(self.standing(charge), ('unknown', 'key_replaced'))
        self.void(charge)
        self.bill(charge.subscription_id)
        self.accept()
        self.tick(3)
        self.assertEqual((self.standing(charge), len(self.gateway.posts())), (('unknown', 'key_replaced'), 1))
        self.assertFalse(self.attempts(self.move_of(charge)))

    def test_a_pending_row_whose_attempt_is_gone_is_left_to_a_person(self):
        self.no_answer()
        charge = self.renewal()
        self.tick()
        self.assertEqual(charge.autocharge_state, 'pending')
        charge.autocharge_tx_id.unlink()
        self.env.invalidate_all()
        self.accept()
        self.tick(3)
        self.assertEqual((self.standing(charge), len(self.gateway.posts())), (('unknown', 'invoice_missing'), 1))
        self.assertEqual(self.told(charge, 'charge_unknown'), ['team'])
        self.assertEqual(self.alerts(charge), [f'automatic charge of invoice {charge.invoice_id}: invoice_missing'])

    def test_an_attempt_somebody_else_made_on_an_earlier_invoice_counts_for_the_period(self):
        charge = self.renewal()
        self.decline()
        first = self.move_of(charge)
        self.service._liwan_charge_invoice(first)
        self.env.invalidate_all()
        self.void(charge)
        self.bill(charge.subscription_id)
        self.accept()
        self.tick()
        self.assertEqual((self.standing(charge), charge.autocharge_tx_id), (('failed', 'declined'), self.attempts(first)))
        self.assertEqual(len(self.gateway.posts()), 1)

    def test_a_skipped_renewal_is_queued_again_by_its_replacement(self):
        charge = self.renewal(card=False)
        self.tick()
        self.assertEqual(self.standing(charge), ('skipped', 'no_card'))
        self.void(charge)
        self.give_card(charge.subscription_id)
        self.bill(charge.subscription_id)
        self.tick()
        self.assertEqual((charge.autocharge_state, len(self.gateway.posts())), ('paid', 1))

    def test_a_claimed_row_whose_earlier_invoice_is_gone_is_left_to_a_person(self):
        charge = self.renewal()
        self.dies('liwan.payments.service', '_liwan_charge_invoice')
        self.void(charge).with_context(force_delete=True).unlink()
        self.bill(charge.subscription_id)
        self.tick(2)
        self.assertEqual((self.standing(charge), self.gateway.posts()), (('unknown', 'invoice_missing'), []))
        self.assertEqual((self.told(charge, 'charge_unknown'), len(self.alerts(charge))), (['team'], 1))

    def test_an_answer_about_an_invoice_replaced_meanwhile_does_not_skip_the_new_one(self):
        charge = self.renewal()
        original = type(self.service)._liwan_charge_invoice

        def replaced_meanwhile(service, invoice, token=None):
            self.void(charge)
            self.bill(charge.subscription_id)
            self.env.flush_all()
            return original(service, invoice, token)
        with patch.object(type(self.service), '_liwan_charge_invoice', replaced_meanwhile):
            self.tick()
        self.assertEqual((charge.autocharge_state, self.gateway.posts()), ('requested', []))
        self.tick()
        self.assertEqual((charge.autocharge_state, len(self.gateway.posts())), ('paid', 1))

    def test_a_row_that_fails_costs_only_its_own_turn(self):
        broken, other = self.renewal(), self.renewal()
        original = type(self.service)._liwan_charge_invoice

        def charge_invoice(service, invoice, token=None):
            if invoice.id == broken.invoice_id:
                raise ZeroDivisionError
            return original(service, invoice, token)
        with patch.object(type(self.service), '_liwan_charge_invoice', charge_invoice), self.assertLogs(AUTOCHARGE_LOGGER, 'ERROR'):
            self.tick()
        self.assertEqual((broken.autocharge_state, other.autocharge_state), ('requested', 'paid'))
        self.tick()
        self.assertEqual((broken.autocharge_state, len(self.gateway.posts())), ('paid', 2))

    def test_rows_that_wait_are_counted_as_processed(self):
        charges = [self.renewal(), self.renewal()]
        self.outward = False
        progress = []

        def commit_progress(_cron, processed=0, remaining=None):
            progress.append((processed, remaining))
            return float('inf')
        self.patch(type(self.env['ir.cron']), '_commit_progress', commit_progress)
        self.tick()
        self.assertEqual(progress, [(0, len(charges)), (1, None), (1, None)])
        self.assertEqual([charge.autocharge_state for charge in charges], ['due', 'due'])


@tagged('post_install', '-at_install', 'liwan')
class TestAutochargeRunners(CommittedChargeCase):
    """Real cursors: what one runner commits is all another sees, and nothing is locked while the gateway is asked."""

    def setUp(self):
        super().setUp()
        case = self
        self.today = fields.Date.today()
        self.patch(type(self.env['liwan.subscription']), '_liwan_today', lambda model, company=None: case.today)
        service = type(self.env['liwan.entitlement.service'])
        self.patch(service, '_liwan_feature_write', lambda model, key: True)
        self.patch(service, '_liwan_may_act_outward', lambda model: True)
        self.gateway = FakeGateway()
        self.enterContext(patch(TRANSPORT, side_effect=self.gateway))
        self.world = self.committed_world()
        self.addCleanup(self.discard, self.world)
        self.commit_renewal()

    def commit_renewal(self):
        """Commit an active subscription of the world's customer whose renewal is billed by the world's invoice."""
        with self.registry.cursor() as cursor:
            env = api.Environment(cursor, SUPERUSER_ID, self.world.context)
            subscription = env['liwan.subscription'].create({
                'partner_id': self.world.partner_id, 'admin_name': 'Sara', 'admin_login': 'sara@rowad.example.sa',
                'currency_id': env.ref('base.SAR').id, 'founding_ends_on': self.today,
            })
            free = subscription._liwan_new_charge(subscription._liwan_due_charge(self.today))
            subscription._liwan_settle_charge(free, 'free', 'system')
            self.today = subscription.renewal_date
            charge = subscription._liwan_report_invoice_created(subscription._liwan_due_charge(self.today), self.world.move_id)
            self.subscription_id, self.charge_id = subscription.id, charge.id
            self.assertEqual(charge.autocharge_state, 'due')

    def discard(self, world):
        with self.registry.cursor() as cursor:
            for table in ('notice', 'log', 'charge'):
                cursor.execute(f'DELETE FROM liwan_subscription_{table} WHERE subscription_id = %s', [self.subscription_id])
            cursor.execute('DELETE FROM liwan_subscription WHERE id = %s', [self.subscription_id])
            env = api.Environment(cursor, SUPERUSER_ID, world.context)
            cron = env.ref('liwan_subscriptions.ir_cron_liwan_subscriptions_autocharge')
            env['ir.cron.trigger'].search([('cron_id', '=', cron.id)]).unlink()
        super().discard(world)

    def run_cron(self):
        with self.registry.cursor() as cursor:
            api.Environment(cursor, SUPERUSER_ID, self.world.context)['liwan.subscription.charge']._liwan_run_autocharges()

    def stored(self):
        with self.registry.cursor() as cursor:
            charge = api.Environment(cursor, SUPERUSER_ID, self.world.context)['liwan.subscription.charge'].browse(self.charge_id)
            return charge.autocharge_state, charge.autocharge_reason

    def test_a_second_runner_inside_the_request_sends_nothing_and_finds_nothing_locked(self):
        seen = []

        def post(_path, body):
            if not seen:
                seen.append(self.stored())
                with self.registry.cursor() as cursor:
                    for table, row_id in (
                        ('liwan_subscription', self.subscription_id), ('liwan_subscription_charge', self.charge_id),
                        ('account_move', self.world.move_id),
                    ):
                        try:
                            cursor.execute(f'SELECT id FROM {table} WHERE id = %s FOR UPDATE NOWAIT', [row_id])
                        except LockNotAvailable:
                            seen.append(table)
                            cursor.rollback()
                    cursor.rollback()
                self.run_cron()
                seen.append(self.stored())
            return 201, payment_for(body, 'failed', source={'response_code': '51'})
        self.gateway.on('POST', '/payments', post)
        self.run_cron()
        self.assertEqual(
            seen, [('requested', False)] * 2,
            'claimed and committed before the request, with no row locked, and left alone by the second runner',
        )
        self.assertEqual((self.stored(), len(self.gateway.posts())), (('failed', 'declined'), 1))
        self.run_cron()
        self.assertEqual((len(self.gateway.posts()), self.attempts(self.world)), (1, [('error', 'declined')]))

    def dies(self, method):
        with stopping(self.env, 'liwan.payments.service', method), self.assertLogs(AUTOCHARGE_LOGGER, 'ERROR'):
            self.run_cron()

    def resolve_later(self):
        """The payments cron, ten minutes later."""
        with self.registry.cursor() as cursor:
            cursor.execute(
                "UPDATE payment_transaction SET create_date = create_date - interval '10 minutes' WHERE partner_id = %s",
                [self.world.partner_id],
            )
        with self.registry.cursor() as cursor:
            api.Environment(cursor, SUPERUSER_ID, self.world.context)['liwan.payments.service']._liwan_cron_resolve_card_charges()

    def test_a_run_that_dies_after_the_attempt_was_made_never_makes_another(self):
        self.gateway.on('POST', '/payments', lambda _path, body: (201, payment_for(body, 'failed')))
        self.dies('_liwan_charge_send')
        self.assertEqual((self.stored(), self.attempts(self.world)), (('requested', False), [('draft', False)]))
        self.run_cron()
        self.assertEqual((self.stored(), self.gateway.posts()), (('pending', False), []))
        self.gateway.on('GET', '/payments/', lambda _path, _body: (404, {}))
        self.resolve_later()
        self.run_cron()
        self.assertEqual((self.stored(), len(self.gateway.posts())), (('failed', 'declined'), 1))
        self.assertEqual(self.attempts(self.world), [('error', 'declined')])

    def test_a_run_that_dies_after_the_request_was_sent_never_sends_another(self):
        self.gateway.on('POST', '/payments', lambda _path, body: (201, payment_for(body, 'failed')))
        self.dies('_liwan_charge_finish')
        self.assertEqual((self.stored(), len(self.gateway.posts())), (('requested', False), 1))
        self.run_cron()
        self.assertEqual(self.stored(), ('pending', False))
        self.gateway.on('GET', '/payments/', lambda _path, _body: (200, payment_for(self.gateway.last_post, 'failed')))
        self.resolve_later()
        self.run_cron()
        self.assertEqual((self.stored(), len(self.gateway.posts())), (('failed', 'declined'), 1))
        self.assertEqual(self.attempts(self.world), [('error', 'declined')])

    def test_a_runner_that_listed_the_row_before_another_finished_it_charges_nothing(self):
        self.gateway.on('POST', '/payments', lambda _path, body: (201, payment_for(body, 'failed')))
        with self.registry.cursor() as cursor:
            env = api.Environment(cursor, SUPERUSER_ID, self.world.context)
            stale = env['liwan.subscription.charge'].browse(self.charge_id)
            self.assertEqual(stale.autocharge_state, 'due')
            self.run_cron()
            stale._liwan_autocharge_run_row()
            cursor.rollback()
        self.assertEqual((self.stored(), len(self.gateway.posts())), (('failed', 'declined'), 1))

    def test_a_subscription_held_by_another_transaction_leaves_the_row_for_the_next_run(self):
        self.gateway.on('POST', '/payments', lambda _path, body: (201, payment_for(body, 'failed')))
        with self.registry.cursor() as holder:
            api.Environment(holder, SUPERUSER_ID, self.world.context)['liwan.subscription'].browse(self.subscription_id)._liwan_lock()
            self.run_cron()
            self.assertEqual((self.stored(), self.gateway.posts()), (('due', False), []))
            holder.rollback()
        self.run_cron()
        self.assertEqual((self.stored(), len(self.gateway.posts())), (('failed', 'declined'), 1))

    def failures_told(self):
        """How many notices of a failed charge were sent, and every alert of the log."""
        with self.registry.cursor() as cursor:
            env = api.Environment(cursor, SUPERUSER_ID, self.world.context)
            of_subscription = ('subscription_id', '=', self.subscription_id)
            return (
                env['liwan.subscription.notice'].search_count([of_subscription, ('kind', '=', 'charge_failed')]),
                env['liwan.subscription.log'].search([of_subscription, ('kind', '=', 'alert')]).mapped('detail'),
            )

    def test_a_failure_met_while_the_subscription_is_held_is_recorded_and_told_once_by_the_next_run(self):
        with self.registry.cursor() as holder:
            def hold_then_decline(_path, body):
                env = api.Environment(holder, SUPERUSER_ID, self.world.context)
                env['liwan.subscription'].browse(self.subscription_id)._liwan_lock()
                return 201, payment_for(body, 'failed')
            self.gateway.on('POST', '/payments', hold_then_decline)
            self.run_cron()
            self.assertEqual((self.stored(), self.attempts(self.world)), (('requested', False), [('error', 'declined')]))
            self.assertEqual(self.failures_told(), (0, []))
            holder.rollback()
        for _run in range(2):
            self.run_cron()
            self.assertEqual((self.stored(), len(self.gateway.posts())), (('failed', 'declined'), 1))
            self.assertEqual(
                self.failures_told(), (1, [f'automatic charge of invoice {self.world.move_id}: declined']),
            )

    def test_a_change_committed_between_the_reading_and_the_claim_costs_the_row_one_turn(self):
        """The claim is refused by the database when the subscription changed after the step began reading."""
        self.gateway.on('POST', '/payments', lambda _path, body: (201, payment_for(body, 'failed')))
        model = type(self.env['liwan.subscription.charge'])
        original = model._liwan_autocharge_waits

        def ended_meanwhile(charge, invoice):
            with self.registry.cursor() as cursor:
                env = api.Environment(cursor, SUPERUSER_ID, self.world.context)
                env['liwan.subscription'].browse(self.subscription_id)._liwan_write({'renewal_stopped': True})
            return original(charge, invoice)
        with patch.object(model, '_liwan_autocharge_waits', ended_meanwhile), mute_logger('odoo.sql_db'), \
                self.assertLogs(AUTOCHARGE_LOGGER, 'ERROR'):
            self.run_cron()
        self.assertEqual((self.stored(), self.gateway.posts()), (('due', False), []))
        self.run_cron()
        self.assertEqual((self.stored(), self.gateway.posts()), (('skipped', False), []))
