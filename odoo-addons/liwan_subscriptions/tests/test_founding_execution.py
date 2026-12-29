# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Native source authority, financial exclusion, direct-write and key/company regressions."""
from datetime import timedelta

from odoo.exceptions import AccessError
from odoo.tests import tagged

from .common import SubscriptionEventsCase
from .test_founding_execution_wire import binding
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_integrations_sa.models.constants import INTEGRATION_USER
from odoo.addons.liwan_integrations_sa.models.ir_http import (
    AUTH_CONTEXT,
    OK,
    IntegrationAuth,
)
from odoo.addons.liwan_subscriptions.models import gate

SCOPE = 'subscriptions.founding.execute'
MODEL = 'liwan.subscription.founding.execution'
RECEIPT = '66666666-6666-4666-8666-666666666666'


class FoundingExecutionCase(SubscriptionEventsCase):

    def setUp(self):
        super().setUp()
        self.machine = self.env.ref(INTEGRATION_USER)
        self.key, self.key_value = self.env['liwan.integration.key'].with_company(self.company)._liwan_create_key({
            'name': 'Founding execution', 'kind': 'secret', 'scopes': [SCOPE],
        })

    def bound(self, subscription):
        return {**binding(), 'subscription_id': subscription.id, 'source_revision': subscription.revision}

    def machine_record(self, subscription):
        return subscription.with_user(self.machine).with_context(**{
            'allowed_company_ids': [self.company.id], AUTH_CONTEXT: IntegrationAuth(
                OK, key_id=self.key.id, company_id=self.company.id, scope=SCOPE,
            ),
        })

    def execute(self, subscription, action, bound=None, grant=None, **extra):
        body = {'action': action, 'binding': bound or self.bound(subscription), **extra}
        if action != 'issue':
            body['grant'] = grant
        return self.machine_record(subscription)._liwan_founding_execution(body)

    def issue(self, subscription):
        bound = self.bound(subscription)
        answer = self.execute(subscription, 'issue', bound)
        self.assertTrue(answer['ok'], answer)
        return bound, answer['grant']


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestFoundingExecution(FoundingExecutionCase):

    def early_execution(self, subscription, stage):
        bound, grant = self.issue(subscription)
        for action in {'issued': (), 'consumed': ('consume',), 'publishing': ('consume', 'publish')}[stage]:
            self.assertTrue(self.execute(subscription, action, bound, grant)['ok'])
        self.assertEqual(subscription._liwan_founding_execution_record().state, stage)
        return bound, grant

    def confirm_execution(self, subscription, stage, bound, grant):
        for action in {'issued': ('consume', 'publish'), 'consumed': ('publish',), 'publishing': ()}[stage]:
            self.assertTrue(self.execute(subscription, action, bound, grant)['ok'])
        self.assertTrue(self.execute(subscription, 'deliver', bound, grant, workspace_url='https://acme.example.sa')['ok'])
        self.assertTrue(self.execute(subscription, 'confirm', bound, grant)['ok'])

    def test_early_execution_records_payment_without_awarding_coverage_until_confirmed(self):
        for active in (False, True):
            for stage in ('issued', 'consumed', 'publishing'):
                with self.subTest(active=active, stage=stage):
                    subscription = self.active(founding_in=0) if active else self.make(founding_in=0)
                    if active:
                        self.today = subscription.renewal_date
                    # Invoice exists before the authority: an in-flight payment can still arrive under the hold.
                    charge = self.bill(subscription)
                    covered, status = subscription.paid_until, subscription.status
                    activations = subscription.log_ids.filtered(lambda row: row.to_status == 'active')
                    bound, grant = self.early_execution(subscription, stage)
                    self.assertEqual(subscription._liwan_report_invoice_paid(charge.invoice_id), 'applied')
                    settled_on = charge.settled_on
                    self.assertEqual((charge.settlement, charge.coverage_pending), ('paid', True))
                    self.assertEqual((subscription.paid_until, subscription.status), (covered, status))
                    self.assertEqual(subscription.delivery_state, 'pending')
                    self.assertEqual(subscription.log_ids.filtered(lambda row: row.to_status == 'active'), activations)
                    self.assertIsNone(subscription._liwan_due_charge(ahead=True))
                    self.assertEqual(subscription._liwan_report_invoice_paid(charge.invoice_id), 'already')
                    subscription._liwan_run_row_timers()
                    self.assertEqual((subscription.paid_until, subscription.status), (covered, status))
                    self.confirm_execution(subscription, stage, bound, grant)
                    self.assertEqual(subscription.paid_until, covered, 'confirmation does not read financial records')
                    for _run in range(2):
                        subscription._liwan_run_row_timers()
                    self.assertEqual((subscription.status, subscription.paid_until), ('active', charge.period_end))
                    self.assertFalse(charge.coverage_pending)
                    self.assertEqual(charge.settled_on, settled_on)
                    self.assertEqual(len(subscription.log_ids.filtered(lambda row: row.kind == 'payment' and row.trigger == 'invoice_paid' and row.charge_id == charge)), 1)
                    self.assertEqual(subscription._liwan_report_invoice_paid(charge.invoice_id), 'already')
                    self.assertGreater(subscription._liwan_due_charge(ahead=True)['period_start'], charge.period_end)

    def test_early_execution_holds_free_timer_activation_until_confirmed(self):
        for stage in ('issued', 'consumed', 'publishing'):
            with self.subTest(stage=stage):
                subscription = self.make(founding_in=0, lines=[{'product_id': self.crm.id, 'quantity': 1, 'unit_price': 0}])
                bound, grant = self.early_execution(subscription, stage)
                for _run in range(2):
                    subscription._liwan_run_row_timers()
                self.assertEqual(subscription.status, 'founding')
                self.assertFalse(subscription.paid_until or subscription.charge_ids)
                self.confirm_execution(subscription, stage, bound, grant)
                for _run in range(2):
                    subscription._liwan_run_row_timers()
                self.assertEqual((subscription.status, len(subscription.charge_ids), subscription.charge_ids.settlement), ('active', 1, 'free'))
                self.assertEqual(subscription.paid_until, subscription.charge_ids.period_end)
                self.assertEqual(len(subscription.log_ids.filtered(lambda row: row.to_status == 'active')), 1)

    def test_delivered_active_workspaces_keep_ordinary_and_confirmed_renewal_eligibility(self):
        for managed in (False, True):
            with self.subTest(managed=managed):
                subscription = self.active(founding_in=0)
                if managed:
                    bound, grant = self.early_execution(subscription, 'issued')
                    self.confirm_execution(subscription, 'issued', bound, grant)
                else:
                    subscription._liwan_apply_delivery('delivered', self.moment, workspace_url='https://acme.example.sa')
                self.assertEqual((subscription.status, subscription.delivery_state), ('active', 'delivered'))
                self.assertFalse(subscription._liwan_founding_service_held())
                covered = subscription.paid_until
                self.today = subscription.renewal_date
                self.assertEqual(subscription._liwan_due_charge()['period_start'], covered + timedelta(days=1))
                charge = self.bill(subscription)
                self.assertEqual(subscription._liwan_report_invoice_paid(charge.invoice_id), 'applied')
                self.assertFalse(charge.coverage_pending)
                self.assertEqual((subscription.status, subscription.paid_until), ('active', charge.period_end))
                self.assertGreater(subscription.paid_until, covered)
                self.assertEqual(subscription._liwan_report_invoice_paid(charge.invoice_id), 'already')

    def provisional_charge(self):
        subscription = self.make(founding_in=0)
        charge = self.bill(subscription)
        subscription._liwan_apply_delivery('failed', self.moment)
        bound, grant = self.issue(subscription)
        for action in ('consume', 'publish'):
            self.execute(subscription, action, bound, grant)
        self.execute(subscription, 'deliver', bound, grant, workspace_url='https://acme.example.sa')
        return subscription, charge, bound, grant

    def test_confirmed_held_payment_is_covered_once_by_authorized_timer_before_rebilling(self):
        subscription, charge, bound, grant = self.provisional_charge()
        self.assertEqual(subscription._liwan_report_invoice_paid(charge.invoice_id), 'applied')
        settled_on, original_end = charge.settled_on, charge.period_end
        self.assertFalse(subscription.paid_until)
        self.assertIsNone(subscription._liwan_due_charge(ahead=True))
        self.moment += timedelta(hours=71)
        self.execute(subscription, 'confirm', bound, grant)
        self.assertFalse(subscription.paid_until)
        self.assertIsNone(subscription._liwan_due_charge(ahead=True))
        with self.assertRaises(AccessError):
            charge.with_user(self.machine).read(['settlement'])
        cron_user = self.env.ref('liwan_subscriptions.ir_cron_liwan_subscriptions_timers').user_id
        # Coverage may catch up after the old cutoff: confirmation itself was accepted before it.
        self.moment += timedelta(hours=2)
        for _run in range(2):
            subscription.with_user(cron_user)._liwan_run_row_timers()
        self.assertEqual(subscription.status, 'active')
        self.assertEqual(subscription.paid_until, original_end)
        self.assertEqual(charge.settled_on, settled_on)
        self.assertEqual(subscription._liwan_report_invoice_paid(charge.invoice_id), 'already')
        self.assertEqual(len(subscription.log_ids.filtered(lambda row: row.kind == 'payment' and row.trigger == 'invoice_paid')), 1)
        next_due = subscription._liwan_due_charge(ahead=True)
        self.assertGreater(next_due['period_start'], original_end)

    def test_trusted_billing_reconciles_manual_and_free_held_coverage_before_next_invoice(self):
        for settlement in ('manual', 'free'):
            subscription, charge, bound, grant = self.provisional_charge()
            subscription._liwan_settle_charge(charge, settlement, 'system')
            settled_on, original_end = charge.settled_on, charge.period_end
            self.execute(subscription, 'confirm', bound, grant)
            due = subscription.with_user(self.manager)._liwan_due_charges(ahead=True)
            self.assertEqual(subscription.status, 'active')
            self.assertEqual(subscription.paid_until, original_end)
            self.assertEqual(charge.settled_on, settled_on)
            self.assertEqual(len(due), 1)
            self.assertGreater(due[0]['period_start'], original_end)

    def test_unconfirmed_expired_or_refunded_held_settlement_never_awards_coverage(self):
        for outcome in ('expired', 'closed', 'refunded'):
            subscription, charge, bound, grant = self.provisional_charge()
            subscription._liwan_report_invoice_paid(charge.invoice_id)
            if outcome == 'refunded':
                subscription._liwan_report_invoice_refunded(charge.invoice_id)
            elif outcome == 'closed':
                self.execute(subscription, 'abort', bound, grant)
                self.execute(subscription, 'close', bound, grant, closure={
                    'host_closed': True, 'route_disabled': True, 'receipt_id': RECEIPT,
                })
            else:
                self.moment += timedelta(hours=72)
                self.assertEqual(self.execute(subscription, 'confirm', bound, grant), {'ok': False, 'reason': 'expired'})
            for _run in range(2):
                subscription._liwan_run_row_timers()
            self.assertFalse(subscription.paid_until)
            self.assertEqual(subscription.status, 'founding')
            self.assertEqual(subscription._liwan_due_charges(ahead=True), [])
            self.moment = self.MOMENT

    def test_issue_is_durable_replay_and_every_identity_member_is_immutable(self):
        subscription = self.make()
        bound, grant = self.issue(subscription)
        first = self.execute(subscription, 'issue', bound)
        self.assertEqual(first, {'ok': True, 'binding': bound, 'grant': grant, 'state': 'issued'})
        self.assertEqual(self.execute(subscription, 'issue', bound), first)
        for key, value in {
            'attempt_id': '77777777-7777-4777-8777-777777777777', 'host': 'other.example.sa',
            'fence': 2, 'payload_digest': 'c' * 64, 'source_revision': subscription.revision + 1,
        }.items():
            self.assertEqual(self.execute(subscription, 'issue', {**bound, key: value}), {'ok': False, 'reason': 'conflict'})
        self.assertEqual(self.env[MODEL].search_count([('subscription_id', '=', subscription.id)]), 1)
        self.assertEqual(subscription.revision, bound['source_revision'])

    def test_delivery_is_provisional_and_confirmed_lost_ack_replay_has_no_second_revision(self):
        subscription = self.make()
        subscription._liwan_apply_delivery('failed', self.moment)
        started = subscription.delivery_failed_at
        bound, grant = self.issue(subscription)
        self.assertEqual(self.execute(subscription, 'confirm', bound, grant), {'ok': False, 'reason': 'conflict'})
        for action, expected in (('consume', 'consumed'), ('consume', 'consumed'), ('publish', 'publishing')):
            self.assertEqual(self.execute(subscription, action, bound, grant)['state'], expected)
        before = subscription.revision, subscription.log_ids.ids, self.events(subscription)
        answer = self.execute(subscription, 'deliver', bound, grant, workspace_url='https://acme.example.sa')
        self.assertEqual(answer['state'], 'delivered')
        self.assertEqual(subscription.delivery_state, 'failed')
        self.assertEqual(subscription.delivery_failed_at, started)
        self.assertFalse(subscription._liwan_founding_financial_permission()['allowed'])
        self.assertEqual((subscription.revision, subscription.log_ids.ids, self.events(subscription)), before)
        self.refused(lambda: subscription.with_user(self.manager).write({'delivery_state': 'delivered'}), 409, 'conflict', reason='founding_execution_required')
        self.refused(lambda: subscription.with_user(self.manager)._liwan_end('unconfirmed'), 409, 'conflict', reason='founding_execution_held')
        self.moment = started + timedelta(hours=72) - timedelta(seconds=1)
        confirmed = self.execute(subscription, 'confirm', bound, grant)
        self.assertEqual(confirmed['state'], 'confirmed')
        self.assertEqual(subscription.delivery_state, 'delivered')
        self.assertEqual(subscription.workspace_url, 'https://acme.example.sa')
        self.assertFalse(subscription.delivery_failed_at)
        self.assertTrue(subscription._liwan_founding_financial_permission()['allowed'])
        subscription._liwan_end('ordinary later lifecycle')
        before = subscription.revision, subscription.log_ids.ids, self.events(subscription)
        self.moment += timedelta(days=4)
        self.assertEqual(self.execute(subscription, 'status', bound, grant), confirmed)
        self.assertEqual(self.execute(subscription, 'confirm', bound, grant), confirmed)
        self.assertEqual(self.execute(subscription, 'deliver', bound, grant, workspace_url='https://acme.example.sa'), {'ok': False, 'reason': 'terminal'})
        self.assertEqual(self.execute(subscription, 'abort', bound, grant), {'ok': False, 'reason': 'terminal'})
        self.assertEqual((subscription.revision, subscription.log_ids.ids, self.events(subscription)), before)

    def test_provisional_time_gap_preserves_clock_and_can_close_but_cannot_confirm_late(self):
        subscription = self.make(founding_in=0)
        charge = self.bill(subscription)
        subscription._liwan_apply_delivery('failed', self.moment)
        started = subscription.delivery_failed_at
        bound, grant = self.issue(subscription)
        for action in ('consume', 'publish'):
            self.assertTrue(self.execute(subscription, action, bound, grant)['ok'])
        self.moment = started + timedelta(hours=72) - timedelta(seconds=1)
        self.execute(subscription, 'deliver', bound, grant, workspace_url='https://acme.example.sa')
        self.assertEqual(subscription._liwan_report_invoice_paid(charge.invoice_id), 'applied')
        self.assertEqual(subscription.status, 'founding')
        self.assertFalse(subscription.paid_until)
        self.assertEqual(charge.settlement, 'paid')
        self.assertEqual(subscription.delivery_failed_at, started)
        self.moment = started + timedelta(hours=72)
        before = subscription.revision
        self.assertEqual(self.execute(subscription, 'confirm', bound, grant), {'ok': False, 'reason': 'expired'})
        self.assertEqual(self.execute(subscription, 'status', bound, grant), {'ok': False, 'reason': 'expired'})
        self.assertEqual(subscription.revision, before)
        self.assertFalse(subscription.workspace_url)
        self.assertEqual(self.execute(subscription, 'abort', bound, grant)['state'], 'closing')
        self.assertFalse(subscription._liwan_founding_financial_permission()['allowed'])
        self.assertEqual(self.execute(subscription, 'close', bound, grant, closure={
            'host_closed': True, 'route_disabled': True, 'receipt_id': RECEIPT,
        })['state'], 'closed')

    def test_persisted_defaults_and_context_cannot_inject_confirmed_authority(self):
        defaults = self.env['ir.default']
        defaults.set(MODEL, 'state', 'confirmed')
        defaults.set(MODEL, 'closed_receipt_id', RECEIPT)
        defaults.set(MODEL, 'generation', 999)
        defaults.set('liwan.subscription', 'delivery_state', 'delivered')
        subscription = self.make()
        self.assertEqual(subscription.delivery_state, 'pending')
        bound = self.bound(subscription)
        answer = self.machine_record(subscription).with_context(
            default_state='confirmed', default_closed_receipt_id=RECEIPT,
        )._liwan_founding_execution({'action': 'issue', 'binding': bound})
        self.assertEqual(answer['state'], 'issued')
        self.assertEqual(answer['grant']['generation'], 1)
        execution = self.env[MODEL].search([('subscription_id', '=', subscription.id)])
        self.assertFalse(execution.closed_receipt_id)
        self.refused(lambda: execution.with_user(self.manager).write({'state': 'confirmed'}), 403, 'forbidden')
        self.assertFalse(subscription._liwan_founding_financial_permission()['allowed'])

    def test_original_deadline_survives_retries_and_implicit_null_deadline_cannot_bypass_later_failure(self):
        for failed_before_issue in (True, False):
            subscription = self.make()
            if failed_before_issue:
                subscription._liwan_apply_delivery('failed', self.moment)
            bound, grant = self.issue(subscription)
            self.assertEqual(grant['deadline_at'], '2027-01-13T09:00:00Z' if failed_before_issue else None)
            if not failed_before_issue:
                subscription._liwan_apply_delivery('failed', self.moment)
            started = subscription.delivery_failed_at
            self.moment = started + timedelta(hours=71)
            subscription._liwan_apply_delivery('pending', self.moment)
            self.assertEqual(self.execute(subscription, 'consume', bound, grant)['state'], 'consumed')
            self.moment = started + timedelta(hours=72)
            self.assertEqual(self.execute(subscription, 'publish', bound, grant), {'ok': False, 'reason': 'expired'})
            self.assertEqual(self.execute(subscription, 'status', bound, grant), {'ok': False, 'reason': 'expired'})
            self.assertEqual(self.execute(subscription, 'issue', bound)['state'], 'consumed')
            self.assertEqual(subscription.delivery_failed_at, started)
            self.assertFalse(subscription._liwan_founding_financial_permission()['allowed'])
            self.moment = self.MOMENT

    def test_abort_and_exact_closed_receipt_exclude_all_late_activation_and_release_only_after_proof(self):
        subscription = self.make()
        bound, grant = self.issue(subscription)
        self.assertEqual(self.execute(subscription, 'abort', bound, grant)['state'], 'closing')
        self.assertEqual(self.execute(subscription, 'consume', bound, grant), {'ok': False, 'reason': 'terminal'})
        self.assertFalse(subscription._liwan_refund_allowed()['allowed'])
        self.refused(lambda: subscription.with_user(self.manager)._liwan_end('cancel setup'), 409, 'conflict', reason='founding_execution_held')
        closure = {'host_closed': True, 'route_disabled': True, 'receipt_id': RECEIPT}
        closed = self.execute(subscription, 'close', bound, grant, closure=closure)
        self.assertEqual(closed['state'], 'closed')
        self.assertEqual(self.execute(subscription, 'close', bound, grant, closure=closure), closed)
        self.assertEqual(self.execute(subscription, 'close', bound, grant, closure={**closure, 'receipt_id': '88888888-8888-4888-8888-888888888888'}), {'ok': False, 'reason': 'conflict'})
        self.assertEqual(self.execute(subscription, 'status', bound, grant), closed)
        self.assertEqual(self.execute(subscription, 'deliver', bound, grant, workspace_url='https://acme.example.sa'), {'ok': False, 'reason': 'terminal'})
        subscription.with_user(self.manager)._liwan_end('cancel setup')
        self.assertEqual(subscription.status, 'ended')

    def test_abort_first_attempt_starts_source_clock_even_when_generic_failure_arrives_after_closure(self):
        subscription = self.make()
        bound, grant = self.issue(subscription)
        self.assertIsNone(grant['deadline_at'])
        self.execute(subscription, 'consume', bound, grant)
        self.moment += timedelta(minutes=5)
        started = self.moment
        self.assertEqual(self.execute(subscription, 'abort', bound, grant)['state'], 'closing')
        self.assertEqual(subscription.delivery_state, 'failed')
        self.assertEqual(subscription.delivery_failed_at, started)
        self.assertFalse(subscription._liwan_founding_financial_permission()['allowed'])
        self.execute(subscription, 'close', bound, grant, closure={
            'host_closed': True, 'route_disabled': True, 'receipt_id': RECEIPT,
        })
        self.moment += timedelta(minutes=1)
        self.assertEqual(subscription._liwan_apply_delivery('failed', self.moment), {
            'applied': False, 'reason': 'founding_execution_required',
        })
        self.assertEqual(self.execute(subscription, 'abort', bound, grant)['state'], 'closed')
        self.assertEqual(subscription.delivery_failed_at, started)
        self.moment = started + timedelta(hours=72)
        for _run in range(2):
            subscription._liwan_run_row_timers()
        self.assertFalse(subscription.refund_due_at)
        notices = self.env['liwan.subscription.notice'].search([
            ('subscription_id', '=', subscription.id), ('audience', '=', 'team'), ('kind', '=', 'delivery_unpaid'),
        ])
        self.assertEqual(len(notices), 1)
        self.assertEqual(self.execute(subscription, 'deliver', bound, grant, workspace_url='https://acme.example.sa'), {
            'ok': False, 'reason': 'terminal',
        })

    def test_abort_retry_and_feature_closure_keep_original_clock_and_paid_due_is_not_disbursement_permission(self):
        subscription = self.active()
        subscription._liwan_apply_delivery('failed', self.moment)
        started = subscription.delivery_failed_at
        bound, grant = self.issue(subscription)
        self.moment = started + timedelta(hours=71)
        subscription._liwan_apply_delivery('pending', self.moment)
        self.execute(subscription, 'abort', bound, grant)
        self.assertEqual(subscription.delivery_failed_at, started)
        set_probe_feature(self, key='subscriptions.enabled', enabled=False)
        self.moment = started + timedelta(hours=72)
        subscription._liwan_run_timers()
        self.assertEqual(subscription.delivery_failed_at, started)
        self.assertFalse(subscription.refund_due_at)
        set_probe_feature(self, key='subscriptions.enabled', enabled=True)
        for _run in range(2):
            subscription._liwan_run_row_timers()
        self.assertEqual(subscription.refund_due_at, started + timedelta(hours=72))
        notices = self.env['liwan.subscription.notice'].search([
            ('subscription_id', '=', subscription.id), ('audience', '=', 'team'), ('kind', '=', 'refund_due'),
        ])
        self.assertEqual(len(notices), 1)
        self.assertFalse(subscription._liwan_refund_allowed()['allowed'])
        self.assertFalse(subscription._liwan_founding_financial_permission()['allowed'])

    def test_confirmation_keeps_report_watermark_so_exact_stale_failure_cannot_regress_success(self):
        subscription = self.make()
        reported = self.moment + timedelta(days=1)
        subscription._liwan_apply_delivery('failed', reported)
        bound, grant = self.issue(subscription)
        for action in ('consume', 'publish'):
            self.execute(subscription, action, bound, grant)
        self.execute(subscription, 'deliver', bound, grant, workspace_url='https://acme.example.sa')
        self.execute(subscription, 'confirm', bound, grant)
        before = subscription.revision, subscription.log_ids.ids, self.events(subscription)
        self.assertEqual(subscription._liwan_apply_delivery('failed', reported), {'applied': False})
        self.assertEqual(subscription.delivery_state, 'delivered')
        self.assertFalse(subscription.delivery_failed_at)
        self.assertEqual((subscription.revision, subscription.log_ids.ids, self.events(subscription)), before)

    def test_direct_write_and_generic_reports_cannot_deliver_managed_or_overdue_workspace(self):
        subscription = self.make()
        bound, grant = self.issue(subscription)
        self.refused(lambda: subscription.with_user(self.manager).write({'delivery_state': 'delivered'}), 409, 'conflict', reason='founding_execution_required')
        self.assertEqual(subscription._liwan_apply_delivery('delivered', self.moment), {'applied': False, 'reason': 'founding_execution_required'})
        self.execute(subscription, 'abort', bound, grant)
        self.assertEqual(subscription._liwan_apply_delivery('pending', self.moment + timedelta(seconds=1)), {'applied': False, 'reason': 'founding_execution_required'})
        ordinary = self.make()
        ordinary._liwan_apply_delivery('failed', self.moment)
        self.moment += timedelta(hours=72)
        self.refused(lambda: ordinary.with_user(self.manager).write({'delivery_state': 'delivered'}), 409, 'conflict', reason='delivery_deadline_reached')
        self.assertEqual(ordinary.delivery_state, 'failed')

    def test_staff_cannot_forge_authority_or_modify_immutable_child_even_with_action_gate(self):
        subscription = self.make()
        bound, grant = self.issue(subscription)
        row = self.env[MODEL].search([('subscription_id', '=', subscription.id)])
        for user in (self.manager, self.reader, self.outsider):
            with self.assertRaises(AccessError):
                subscription.with_user(user)._liwan_founding_execution({'action': 'issue', 'binding': bound})
        with self.assertRaises(AccessError):
            row.with_user(self.reader).read(['host'])
        self.refused(lambda: row.with_user(self.manager).write({'state': 'closed'}), 403, 'forbidden')
        with gate.opened(MODEL, row.ids):
            self.refused(lambda: row.write({'host': 'other.example.sa'}), 403, 'forbidden')
        with self.assertRaises(AccessError):
            subscription.with_user(self.machine).with_context(**{AUTH_CONTEXT: {'outcome': OK, 'scope': SCOPE}})._liwan_founding_execution({'action': 'status', 'binding': bound, 'grant': grant})

    def test_due_timer_and_settlement_notices_continue_once_while_execution_is_held(self):
        subscription = self.active()
        subscription._liwan_apply_delivery('failed', self.moment)
        started = subscription.delivery_failed_at
        bound, grant = self.issue(subscription)
        subscription._liwan_stop_renewal('stop after current coverage')
        self.today = subscription.paid_until + timedelta(days=1)
        self.moment = started + timedelta(hours=72)
        for _run in range(2):
            subscription._liwan_run_row_timers()
        self.assertEqual(subscription.status, 'active')
        self.assertEqual(subscription.delivery_failed_at, started)
        self.assertEqual(subscription.refund_due_at, started + timedelta(hours=72))
        self.assertEqual(len(subscription.log_ids.filtered(lambda row: row.kind == 'refund_due' and row.trigger == 'timer')), 1)
        notices = self.env['liwan.subscription.notice'].search([
            ('subscription_id', '=', subscription.id), ('audience', '=', 'team'), ('kind', '=', 'refund_due'),
        ])
        self.assertEqual(len(notices), 1)
        self.assertFalse(subscription._liwan_refund_allowed()['allowed'])
        self.assertEqual(self.execute(subscription, 'consume', bound, grant), {'ok': False, 'reason': 'terminal'})
        self.execute(subscription, 'abort', bound, grant)
        self.execute(subscription, 'close', bound, grant, closure={
            'host_closed': True, 'route_disabled': True, 'receipt_id': RECEIPT,
        })
        self.assertTrue(subscription._liwan_refund_allowed()['allowed'])
        subscription._liwan_end('closure proved')
        self.assertEqual(subscription.status, 'ended')
        self.assertEqual(subscription.delivery_state, 'failed')
        self.assertEqual(subscription._liwan_apply_delivery('delivered', self.moment + timedelta(seconds=1)), {
            'applied': False, 'reason': 'founding_execution_required',
        })

    def test_missing_authority_future_or_invalid_failure_and_new_expired_issue_fail_closed(self):
        subscription = self.make()
        bound = self.bound(subscription)
        grant = {'execution_id': '55555555-5555-4555-8555-555555555555', 'generation': 1, 'deadline_at': None}
        self.assertEqual(self.execute(subscription, 'consume', bound, grant), {'ok': False, 'reason': 'refused'})
        subscription._liwan_apply_delivery('failed', self.moment)
        started = subscription.delivery_failed_at
        self.moment = started + timedelta(hours=72)
        self.assertEqual(self.execute(subscription, 'issue', self.bound(subscription)), {'ok': False, 'reason': 'expired'})
        self.moment = started - timedelta(seconds=1)
        self.assertEqual(self.execute(subscription, 'issue', self.bound(subscription)), {'ok': False, 'reason': 'refused'})
        self.assertFalse(self.env[MODEL].search([('subscription_id', '=', subscription.id)]))

    def test_payment_and_already_executed_refund_facts_survive_held_terminal_outcome(self):
        subscription = self.make(founding_in=0)
        charge = self.bill(subscription)
        bound, grant = self.issue(subscription)
        self.execute(subscription, 'abort', bound, grant)
        self.assertEqual(subscription._liwan_report_invoice_paid(charge.invoice_id), 'applied')
        self.assertEqual(charge.settlement, 'paid')
        self.assertEqual(subscription.status, 'founding')
        self.assertEqual(subscription._liwan_report_invoice_refunded(charge.invoice_id), 'applied')
        self.assertTrue(charge.refunded_on)
        self.assertEqual(subscription.status, 'founding')
        self.assertEqual(self.execute(subscription, 'status', bound, grant)['state'], 'closing')

    def test_already_executed_refund_closes_first_attempt_with_source_failure_clock(self):
        subscription = self.active()
        charge = subscription.charge_ids.filtered(lambda row: row.settlement == 'paid')
        bound, grant = self.issue(subscription)
        self.assertIsNone(grant['deadline_at'])
        self.moment += timedelta(minutes=5)
        started = self.moment
        self.assertEqual(subscription._liwan_report_invoice_refunded(charge.invoice_id), 'applied')
        self.assertTrue(charge.refunded_on)
        self.assertEqual(subscription.status, 'active')
        self.assertEqual(subscription.delivery_state, 'failed')
        self.assertEqual(subscription.delivery_failed_at, started)
        self.assertEqual(self.execute(subscription, 'status', bound, grant)['state'], 'closing')
        self.assertFalse(subscription._liwan_founding_financial_permission()['allowed'])
        self.assertEqual(subscription._liwan_report_invoice_refunded(charge.invoice_id), 'already')
        self.assertEqual(subscription.delivery_failed_at, started)


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestFoundingExecutionRoutes(FoundingExecutionCase):

    def request_execution(self, subscription, value=None, body=None):
        return self.url_open(f'/api/v1/integration/subscriptions/{subscription.id}/founding-execution', method='POST', headers={
            'Content-Type': 'application/json', **({'Authorization': f'Bearer {value}'} if value else {}),
        }, json=body or {'action': 'issue', 'binding': self.bound(subscription)})

    def test_route_scope_company_disabled_bound_and_browser_all_share_masked_refusal(self):
        subscription = self.make()
        no_key = self.request_execution(subscription)
        self.assertEqual(no_key.status_code, 404)
        for scope in ('subscriptions.read', 'subscriptions.delivery.write', 'subscriptions.usage.write'):
            _key, value = self.env['liwan.integration.key'].with_company(self.company)._liwan_create_key({'name': 'Wrong execution scope', 'kind': 'secret', 'scopes': [scope]})
            self.assertEqual(self.request_execution(subscription, value).content, no_key.content)
        other = self.env['res.company'].create({'name': 'Other execution company'})
        _foreign, foreign = self.env['liwan.integration.key'].with_company(other)._liwan_create_key({'name': 'Foreign execution', 'kind': 'secret', 'scopes': [SCOPE]})
        self.assertEqual(self.request_execution(subscription, foreign).content, no_key.content)
        self.authenticate(self.manager.login, f'{self.manager.login}_pass_123')
        self.assertEqual(self.request_execution(subscription).content, no_key.content)
        self.key.active = False
        self.assertEqual(self.request_execution(subscription, self.key_value).content, no_key.content)
        self.key.active = True
        self.env.cr.execute("UPDATE liwan_integration_key SET bound_model='liwan.subscription',bound_res_id=%s WHERE id=%s", (subscription.id, self.key.id))
        self.key.invalidate_recordset()
        self.assertEqual(self.request_execution(subscription, self.key_value).content, no_key.content)
        self.env.cr.execute('UPDATE liwan_integration_key SET bound_model=NULL,bound_res_id=NULL WHERE id=%s', (self.key.id,))
        self.key.invalidate_recordset()
        set_probe_feature(self, key='subscriptions.enabled', enabled=False)
        self.assertEqual(self.request_execution(subscription, self.key_value).content, no_key.content)

    def test_exact_wire_no_store_no_session_and_invalid_body_has_no_submitted_pii(self):
        subscription = self.make()
        response = self.request_execution(subscription, self.key_value)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(set(response.json()), {'ok', 'binding', 'grant', 'state'})
        self.assertEqual(response.headers['Cache-Control'], 'no-store')
        self.assertNotIn('Set-Cookie', response.headers)
        bad = self.request_execution(subscription, self.key_value, {'action': 'issue', 'binding': {**self.bound(subscription), 'admin_login': 'secret.person@example.sa'}})
        self.assertEqual(bad.status_code, 422, bad.text)
        self.assertNotIn('secret.person', bad.text)
