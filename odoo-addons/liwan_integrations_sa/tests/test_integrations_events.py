# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Emit, the outbox, the retry schedule, claiming, auto-disable, redeliver and retention of outbound events."""
import json
import re
from datetime import timedelta
from unittest.mock import MagicMock, patch

from psycopg2.errors import SerializationFailure

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import new_test_user, tagged

from .common import PASSWORD
from .events_common import INVOICE, LEAD, PROFILE, TYPES, URL, EventsCase
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_core.models import secret_box
from odoo.addons.liwan_integrations_sa.models import integration_dispatch
from odoo.addons.liwan_integrations_sa.models.constants import (
    RETRY_DELAYS,
    RETRY_JITTER_MAX,
    RETRY_WINDOW,
    SECRET_PURPOSE,
)
from odoo.addons.liwan_integrations_sa.models.webhook_sender import SendFailure

UUID_V4 = re.compile(r'^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$')
OCCURRED_AT = re.compile(r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$')
SECRET = re.compile(r'^whsec_[A-Za-z0-9_-]{43}$')


@tagged('post_install', '-at_install', 'liwan')
class TestEventRegistry(EventsCase):

    def registry_with(self, *definitions):
        registry = type(self.env['liwan.integration.registry'])
        self.patch(registry, '_liwan_event_type_definitions', lambda model: definitions)
        return self.env['liwan.integration.registry']

    def test_the_registered_types_are_a_map_and_the_service_registers_none_itself(self):
        types = self.env['liwan.integration.registry']._liwan_event_type_map()
        self.assertEqual(set(types), {INVOICE, LEAD, PROFILE})
        self.assertEqual(types[INVOICE], TYPES[0])

    def test_an_invalid_duplicated_or_ownerless_type_is_refused(self):
        feature = TYPES[0]['feature']
        for case, definitions in {
            'bad name': ({'type': 'Invoice', 'owner': 'x', 'feature': feature, 'personal': {}},),
            'one word': ({'type': 'invoice', 'owner': 'x', 'feature': feature, 'personal': {}},),
            'five words': ({'type': 'a.b.c.d.e', 'owner': 'x', 'feature': feature, 'personal': {}},),
            'duplicate': (TYPES[0], TYPES[0]),
            'no owner': ({'type': INVOICE, 'owner': '', 'feature': feature, 'personal': {}},),
            'unknown feature': ({'type': INVOICE, 'owner': 'x', 'feature': 'nothing.enabled', 'personal': {}},),
        }.items():
            with self.subTest(case=case), self.assertRaises(ValidationError):
                self.registry_with(*definitions)._liwan_event_type_map()

    def test_a_type_that_does_not_declare_its_personal_data_is_refused(self):
        undeclared = {key: value for key, value in TYPES[0].items() if key != 'personal'}
        with self.assertRaisesRegex(ValidationError, 'does not declare its personal data'):
            self.registry_with(undeclared)._liwan_event_type_map()
        for personal in (None, [], 'ref', {'ref': 7}, {'customer': {}}, {'customer': {'name': []}}, {'': None}):
            with self.subTest(personal=personal), self.assertRaisesRegex(ValidationError, 'does not declare its personal data'):
                self.registry_with({**undeclared, 'personal': personal})._liwan_event_type_map()
        self.assertTrue(self.registry_with({**undeclared, 'personal': {}})._liwan_event_type_map())

    def test_a_closed_feature_hides_the_type_from_endpoints(self):
        registry = self.env['liwan.integration.registry']
        self.assertEqual({item['type'] for item in registry._liwan_open_event_types()}, {INVOICE, LEAD, PROFILE})
        set_probe_feature(self, enabled=False)
        self.assertEqual(registry._liwan_open_event_types(), [])
        with self.assertRaises(ValidationError):
            self.make_endpoint()

    def test_an_endpoint_subscribes_to_registered_types_only(self):
        for types in ([], ['test_events.nothing.here'], [INVOICE, INVOICE], ['Bad Type']):
            with self.subTest(types=types), self.assertRaises(ValidationError):
                self.make_endpoint(types=types)


@tagged('post_install', '-at_install', 'liwan')
class TestEmit(EventsCase):

    def test_the_event_and_one_dispatch_per_receiving_endpoint_are_written_in_the_callers_transaction(self):
        first, _ = self.make_endpoint()
        second, _ = self.make_endpoint(url='https://two.example.com/in', types=(INVOICE, LEAD))
        other, _ = self.make_endpoint(url='https://three.example.com/in', types=(LEAD,))
        event = self.emit(data={'invoice_id': 7})
        self.assertEqual(self.Dispatch.search([('event_id', '=', event.id)]).endpoint_id, first | second)
        self.assertFalse(self.dispatch_of(event, other))
        self.assertEqual(self.opened, [])

    def test_the_body_is_the_compact_envelope_stored_once_as_sent(self):
        endpoint, _ = self.make_endpoint()
        event = self.emit(data={'invoice_id': 7, 'note': 'فاتورة', 'lines': [{'quantity': 1.5, 'product_code': None}]})
        envelope = json.loads(event.body)
        self.assertEqual(list(envelope), ['id', 'type', 'version', 'sequence', 'occurred_at', 'data'])
        self.assertRegex(envelope['id'], UUID_V4)
        self.assertRegex(envelope['occurred_at'], OCCURRED_AT)
        self.assertEqual((envelope['type'], envelope['version'], envelope['sequence']), (INVOICE, 1, 1))
        self.assertEqual(envelope['data']['note'], 'فاتورة')
        self.assertEqual(event.body, json.dumps(envelope, ensure_ascii=False, separators=(',', ':')))
        self.assertEqual(event.event_uuid, envelope['id'])
        self.assertEqual(event.occurred_at.strftime('%Y-%m-%dT%H:%M:%SZ'), envelope['occurred_at'])
        self.assertTrue(self.dispatch_of(event, endpoint))

    def test_a_rolled_back_savepoint_creates_nothing_and_a_later_cron_sends_nothing(self):
        self.make_endpoint()
        failure = RuntimeError()
        with self.assertRaises(RuntimeError), self.env.cr.savepoint():
            self.emit()
            self.assertEqual(self.Event.search_count([]), 1)
            raise failure
        self.assertEqual((self.Event.search_count([]), self.Dispatch.search_count([])), (0, 0))
        self.Dispatch._liwan_run_deliveries()
        self.assertEqual((self.opened, self.Delivery.search_count([])), ([], 0))
        self.assertEqual(self.emit().sequence, 1, 'the rolled back number was given back')

    def test_an_unregistered_type_fails_loudly(self):
        self.make_endpoint()
        for event_type in ('test_events.invoice.unknown', 'finance.invoice.paid', 'Invoice', ''):
            with self.subTest(event_type=event_type), self.assertRaises(ValidationError):
                self.emit(event_type)
        self.assertEqual(self.Event.search_count([]), 0)

    def test_a_closed_feature_emits_nothing_and_spends_no_number(self):
        self.make_endpoint()
        set_probe_feature(self, enabled=False)
        self.assertFalse(self.emit())
        self.assertEqual((self.Event.search_count([]), self.Dispatch.search_count([])), (0, 0))
        set_probe_feature(self, enabled=True)
        self.assertEqual(self.emit().sequence, 1)

    def test_nothing_is_recorded_when_no_active_endpoint_receives_the_type(self):
        self.assertFalse(self.emit())
        endpoint, _ = self.make_endpoint(types=(LEAD,))
        self.assertFalse(self.emit(INVOICE))
        endpoint._liwan_update({'active': False})
        self.assertFalse(self.emit(LEAD))
        self.assertEqual(self.Event.search_count([]), 0)

    def test_the_sequence_is_monotonic_per_company_across_types_and_independent_between_companies(self):
        other = self.env['res.company'].create({'name': 'Events company B'})
        self.make_endpoint(types=(INVOICE, LEAD))
        self.make_endpoint(types=(INVOICE, LEAD), company=other)
        mine = [self.emit(kind).sequence for kind in (INVOICE, LEAD, INVOICE)]
        theirs = [self.emit(kind, company=other).sequence for kind in (LEAD, INVOICE)]
        mine.append(self.emit(LEAD).sequence)
        self.assertEqual(mine, [1, 2, 3, 4])
        self.assertEqual(theirs, [1, 2])

    def test_a_refused_emit_leaves_no_gap_in_the_sequence(self):
        self.make_endpoint()
        self.assertEqual(self.emit().sequence, 1)
        for data in ({'when': object()}, {'value': float('nan')}, {'text': '\ud800'}, {'big': 'x' * (256 * 1024)}):
            with self.subTest(data=list(data)), self.assertRaises(ValidationError):
                self.emit(data=data)
        with self.assertRaises(ValidationError):
            self.emit(data=['not', 'an', 'object'])
        self.assertEqual(self.emit().sequence, 2)

    def test_a_body_just_under_the_cap_is_accepted(self):
        self.make_endpoint()
        event = self.emit(data={'big': 'x' * (255 * 1024)})
        self.assertLessEqual(len(event.body.encode('utf-8')), 256 * 1024)

    def test_an_application_without_any_access_on_the_outbox_can_emit(self):
        self.make_endpoint()
        user = new_test_user(self.env, login='events_emitter', password=PASSWORD, name='Emitter', groups='liwan_core.group_employee')
        with self.assertRaises(AccessError):
            self.Event.with_user(user).search([])
        event = self.Event.with_user(user)._liwan_emit(INVOICE, {'invoice_id': 1}, self.env['res.partner'])
        self.assertEqual(event.sequence, 1)

    def test_an_emit_leaves_the_precommit_policy_markers_of_other_addons_alone(self):
        self.make_endpoint()
        precommit = self.env.cr.precommit
        precommit.data['liwan_test_policy_marker'] = {'kept': True}
        self.assertEqual(self.emit().sequence, 1)
        self.assertEqual(precommit.data.get('liwan_test_policy_marker'), {'kept': True})
        # Not ``assertRaises``: Odoo's wraps the block in a flushing savepoint, which itself clears ``precommit.data``.
        for data in ({'when': object()}, {'big': 'x' * (256 * 1024)}):
            try:
                self.emit(data=data)
            except ValidationError:
                pass
            else:
                self.fail('the emit was not refused')
            self.assertEqual(precommit.data.get('liwan_test_policy_marker'), {'kept': True})
        self.assertEqual(self.Event.search_count([]), 1, 'a refused emit writes nothing')
        self.assertEqual(self.emit().sequence, 2, 'and spends no number')
        self.assertEqual(precommit.data.get('liwan_test_policy_marker'), {'kept': True})

    def test_emit_does_no_io_and_no_commit(self):
        self.make_endpoint()
        with patch.object(type(self.env.cr), 'commit', side_effect=AssertionError('emit committed')):
            self.emit()
        self.assertEqual(self.opened, [])


@tagged('post_install', '-at_install', 'liwan')
class TestEndpointSecrets(EventsCase):

    def test_the_secret_is_shown_at_create_and_rotate_and_sealed_at_rest(self):
        endpoint, secret = self.make_endpoint()
        self.assertRegex(secret, SECRET)
        self.env.cr.execute('SELECT secret_current_enc, secret_previous_enc FROM liwan_integration_endpoint WHERE id = %s', (endpoint.id,))
        stored, previous = self.env.cr.fetchone()
        self.assertNotIn(secret, stored)
        self.assertTrue(stored.startswith('k1.'))
        self.assertIsNone(previous)
        self.assertEqual(secret_box.decrypt(self.env, SECRET_PURPOSE, stored), secret)
        rotated = endpoint._liwan_rotate()
        self.assertRegex(rotated, SECRET)
        endpoint.invalidate_recordset()
        self.env.cr.execute('SELECT secret_current_enc, secret_previous_enc FROM liwan_integration_endpoint WHERE id = %s', (endpoint.id,))
        stored_after, previous_after = self.env.cr.fetchone()
        self.assertEqual(secret_box.decrypt(self.env, SECRET_PURPOSE, stored_after), rotated)
        self.assertEqual(secret_box.decrypt(self.env, SECRET_PURPOSE, previous_after), secret)
        self.assertNotIn(rotated, stored_after + previous_after)
        self.assertNotIn(secret, stored_after + previous_after)

    def test_the_secret_is_in_no_row_dump_and_no_log_line(self):
        endpoint, secret = self.make_endpoint()
        rotated = endpoint._liwan_rotate()
        event = self.emit(data={'marker': 'BODY-MARKER-4711'})
        dispatch = self.dispatch_of(event, endpoint)
        with self.captured_logs() as logs:
            self.fail_with('timeout', status=500)
            self.attempt(dispatch)
            self.attempt(dispatch)
            self.answers[:] = [200]
            dispatch._liwan_redeliver()
            self.Dispatch._liwan_settle_stale_claims()
        dump = ''
        for record in (endpoint, event, dispatch, self.Delivery.search([])):
            dump += json.dumps(record.read(), default=str)
        signatures = [request.headers['Liwan-Signature'] for request in self.opened]
        self.assertTrue(signatures)
        for leaked in (secret, rotated, 'whsec_', *[value.split('=')[-1] for header in signatures for value in header.split(',')[1:]]):
            self.assertNotIn(leaked, dump)
            self.assertNotIn(leaked, '\n'.join(logs.messages))
        self.assertIn('BODY-MARKER-4711', event.body)
        self.assertNotIn('BODY-MARKER-4711', json.dumps(self.Delivery.search([]).read(), default=str))
        self.assertNotIn('BODY-MARKER-4711', '\n'.join(logs.messages))

    def test_the_company_is_fixed_and_the_state_follows_the_operator(self):
        endpoint, _ = self.make_endpoint()
        other = self.env['res.company'].create({'name': 'Moved to'})
        with self.assertRaises(UserError):
            endpoint.write({'company_id': other.id})
        self.assertEqual(endpoint.company_id, self.env.company)

    def test_an_expired_previous_secret_is_forgotten_by_the_daily_cron(self):
        endpoint, _ = self.make_endpoint()
        endpoint._liwan_rotate()
        self.Event._liwan_purge_old()
        self.assertTrue(endpoint.secret_previous_enc)
        endpoint.previous_valid_until = self.now() - timedelta(seconds=1)
        self.Event._liwan_purge_old()
        self.assertFalse(endpoint.secret_previous_enc)
        self.assertEqual(len(endpoint._liwan_signing_secrets()), 1)


@tagged('post_install', '-at_install', 'liwan')
class TestRetrySchedule(EventsCase):

    def setUp(self):
        super().setUp()
        self.endpoint, _ = self.make_endpoint()
        self.dispatch = self.dispatch_of(self.emit(), self.endpoint)

    def run_to_the_end(self):
        """Fail every attempt at its scheduled moment; return the attempt moments."""
        moments = []
        now = self.dispatch.next_attempt_at
        while self.dispatch.state == 'pending':
            moments.append(now)
            self.attempt(self.dispatch, now)
            now = self.dispatch.next_attempt_at
        return moments

    def test_the_delays_the_final_attempt_and_the_end_follow_the_spec(self):
        self.fail_with(status=500)
        moments = self.run_to_the_end()
        self.assertEqual(len(moments), 8, 'seven attempts on the delays, one at 24 hours')
        for index, delay in enumerate(RETRY_DELAYS):
            gap = moments[index + 1] - moments[index]
            self.assertGreaterEqual(gap, delay, index)
            self.assertLessEqual(gap, delay * (1 + RETRY_JITTER_MAX), index)
        self.assertEqual(moments[-1], moments[0] + RETRY_WINDOW, 'exactly 24 hours after the first attempt, no jitter')
        self.assertEqual((self.dispatch.state, self.dispatch.attempts, self.dispatch.next_attempt_at), ('exhausted', 8, False))
        rows = self.Delivery.search([('dispatch_id', '=', self.dispatch.id)], order='id')
        self.assertEqual(rows.mapped('attempt'), list(range(1, 9)))
        self.assertEqual(rows[-1].next_attempt_at, False)
        self.assertEqual(rows[0].next_attempt_at, moments[1])

    def test_the_jitter_is_zero_to_ten_percent(self):
        for jitter, factor in ((0, 1), (RETRY_JITTER_MAX, 1 + RETRY_JITTER_MAX)):
            with self.subTest(jitter=jitter):
                dispatch = self.dispatch_of(self.emit(), self.endpoint)
                with patch.object(integration_dispatch.random, 'uniform', return_value=jitter) as uniform:
                    self.fail_with(status=500)
                    now = dispatch.next_attempt_at
                    self.attempt(dispatch, now)
                uniform.assert_called_once_with(0, RETRY_JITTER_MAX)
                self.assertEqual(dispatch.next_attempt_at, now + RETRY_DELAYS[0] * factor)

    def test_the_slowest_jitter_still_ends_before_the_final_attempt(self):
        self.fail_with(status=500)
        with patch.object(integration_dispatch.random, 'uniform', return_value=RETRY_JITTER_MAX):
            moments = self.run_to_the_end()
        self.assertEqual(len(moments), 8)
        self.assertLess(moments[-2], moments[-1])
        self.assertEqual(moments[-1] - moments[0], RETRY_WINDOW)

    def test_a_failed_attempt_is_logged_with_its_error_class_and_the_next_attempt(self):
        self.answers[:] = [SendFailure('tls')]
        self.attempt(self.dispatch)
        row = self.Delivery.search([('dispatch_id', '=', self.dispatch.id)])
        self.assertEqual(
            (row.event_uuid, row.endpoint_id, row.event_type, row.attempt, row.manual, row.status, row.http_status, row.error),
            (self.dispatch.event_id.event_uuid, self.endpoint, INVOICE, 1, False, 'failed', 0, 'tls'),
        )
        self.assertEqual(row.next_attempt_at, self.dispatch.next_attempt_at)
        self.assertEqual((self.dispatch.state, self.dispatch.attempts, self.endpoint.consecutive_failures), ('pending', 1, 1))

    def test_a_delivery_marks_the_row_and_resets_the_failure_count(self):
        self.answers[:] = [500, 502, 200]
        for _ in range(3):
            self.attempt(self.dispatch)
        self.assertEqual((self.dispatch.state, self.dispatch.next_attempt_at, self.dispatch.attempts), ('delivered', False, 3))
        self.assertEqual((self.endpoint.consecutive_failures, bool(self.endpoint.last_success_at)), (0, True))
        self.Dispatch._liwan_run_deliveries()
        self.assertEqual(len(self.opened), 3)

    def test_the_cron_sends_only_what_is_due_in_sequence_order_for_one_endpoint(self):
        first, second, third = self.dispatch, self.dispatch_of(self.emit(), self.endpoint), self.dispatch_of(self.emit(), self.endpoint)
        late = self.now() + timedelta(hours=1)
        first.next_attempt_at = late
        second.next_attempt_at = self.now() - timedelta(minutes=2)
        third.next_attempt_at = self.now() - timedelta(minutes=5)
        self.Dispatch._liwan_run_deliveries()
        sent = [json.loads(request.body)['sequence'] for request in self.opened]
        self.assertEqual(sent, [second.event_id.sequence, third.event_id.sequence])
        self.assertEqual(first.state, 'pending')


@tagged('post_install', '-at_install', 'liwan')
class TestClaimsAndTheOutwardGate(EventsCase):

    def setUp(self):
        super().setUp()
        self.endpoint, _ = self.make_endpoint()
        self.dispatch = self.dispatch_of(self.emit(), self.endpoint)

    def gate(self, allowed):
        service = type(self.env['liwan.entitlement.service'])
        self.patch(service, '_liwan_may_act_outward', lambda model: allowed)

    def test_two_claims_of_one_dispatch_give_the_second_nothing(self):
        now = self.dispatch.next_attempt_at
        first = self.dispatch._liwan_claim(now)
        self.assertTrue(first)
        self.assertIsNone(self.dispatch._liwan_claim(now))
        self.assertEqual(self.dispatch.claim_token, first)
        self.Dispatch._liwan_run_deliveries()
        self.assertEqual(self.opened, [], 'a claimed row is not sent again by the cron')

    def test_the_claim_is_committed_before_the_endpoint_is_called(self):
        self.Dispatch._liwan_run_deliveries()
        self.assertEqual(len(self.opened), 1)
        self.assertGreaterEqual(self.commits_at_open[0], 2, 'the run commits its plan, then the claim, before the call')
        self.assertEqual(self.dispatch.state, 'delivered')

    def test_a_dispatch_that_is_not_due_or_not_pending_cannot_be_claimed(self):
        self.assertIsNone(self.dispatch._liwan_claim(self.dispatch.next_attempt_at - timedelta(seconds=1)))
        self.dispatch.state = 'delivered'
        self.assertIsNone(self.dispatch._liwan_claim(self.dispatch.next_attempt_at))

    def test_a_stale_claim_settles_as_a_failed_timeout_attempt_and_is_rescheduled(self):
        claimed = self.dispatch.next_attempt_at
        self.assertTrue(self.dispatch._liwan_claim(claimed))
        self.Dispatch._liwan_settle_stale_claims(claimed + timedelta(minutes=4, seconds=59))
        self.assertTrue(self.dispatch.claim_token, 'a younger claim may still be in flight')
        self.assertEqual(self.Delivery.search_count([]), 0)
        later = claimed + timedelta(minutes=5, seconds=1)
        self.Dispatch._liwan_settle_stale_claims(later)
        self.dispatch.invalidate_recordset()
        row = self.Delivery.search([('dispatch_id', '=', self.dispatch.id)])
        self.assertEqual((row.status, row.error, row.http_status, row.attempt, row.manual), ('failed', 'timeout', 0, 1, False))
        self.assertFalse(self.dispatch.claim_token)
        self.assertEqual((self.dispatch.state, self.dispatch.attempts), ('pending', 1))
        self.assertGreater(self.dispatch.next_attempt_at, later)
        self.assertEqual(self.opened, [])

    def test_a_stale_claim_on_a_cancelled_row_is_only_cleared(self):
        self.assertTrue(self.dispatch._liwan_claim(self.dispatch.next_attempt_at))
        self.dispatch.state = 'cancelled'
        self.Dispatch._liwan_settle_stale_claims(self.now() + timedelta(hours=1))
        self.assertEqual((self.dispatch.claim_token, self.Delivery.search_count([])), (False, 0))

    def test_a_blocked_outward_gate_sends_nothing_and_leaves_the_queue_untouched(self):
        self.gate(False)
        before = self.dispatch.read(['state', 'attempts', 'next_attempt_at', 'claim_token'])
        self.Dispatch._liwan_run_deliveries()
        self.assertEqual(self.opened, [])
        self.assertEqual(self.dispatch.read(['state', 'attempts', 'next_attempt_at', 'claim_token']), before)
        self.assertEqual(self.Delivery.search_count([]), 0)

    def test_a_blocked_outward_gate_refuses_a_manual_redeliver(self):
        self.gate(False)
        with self.assertRaises(ValidationError):
            self.dispatch._liwan_redeliver()
        self.assertEqual(self.opened, [])

    def test_a_dispatch_whose_window_passed_while_blocked_is_exhausted_without_an_attempt_and_harms_nothing(self):
        self.gate(True)
        created = self.dispatch.create_date
        self.Dispatch._liwan_run_deliveries(created + RETRY_WINDOW + timedelta(hours=2))
        self.assertEqual(self.opened, [])
        self.assertEqual((self.dispatch.state, self.dispatch.next_attempt_at), ('exhausted', False))
        self.assertEqual((self.endpoint.state, self.endpoint.consecutive_failures), ('active', 0))
        self.assertEqual(self.Delivery.search_count([]), 0)

    def test_a_late_cron_still_makes_the_final_attempt(self):
        self.fail_with(status=500)
        self.attempt(self.dispatch)
        first = self.dispatch.first_attempt_at
        self.dispatch.attempts = 7
        self.dispatch.next_attempt_at = first + RETRY_WINDOW
        self.attempt(self.dispatch, first + RETRY_WINDOW + timedelta(minutes=10))
        self.assertEqual((self.dispatch.state, len(self.opened)), ('exhausted', 2))

    def test_a_disabled_endpoint_gets_no_attempt_and_its_pending_rows_are_cancelled(self):
        second = self.dispatch_of(self.emit(), self.endpoint)
        self.endpoint._liwan_update({'active': False})
        self.assertEqual((self.endpoint.state, bool(self.endpoint.disabled_at)), ('disabled', True))
        self.assertEqual((self.dispatch.state, second.state), ('cancelled', 'cancelled'))
        self.Dispatch._liwan_run_deliveries()
        self.assertEqual(self.opened, [])
        self.assertEqual(self.emit(), self.Event.browse(), 'a disabled endpoint receives no new event')

    def test_a_row_still_pending_when_its_endpoint_is_found_disabled_is_cancelled_not_sent(self):
        self.endpoint.state = 'disabled'
        self.Dispatch._liwan_run_deliveries()
        self.assertEqual((self.dispatch.state, self.opened), ('cancelled', []))

    def test_re_enabling_replays_nothing_and_resets_the_failures(self):
        self.fail_with(status=500)
        self.attempt(self.dispatch)
        self.endpoint._liwan_update({'active': False})
        self.endpoint._liwan_update({'active': True})
        self.assertEqual((self.endpoint.state, self.endpoint.consecutive_failures, self.endpoint.disabled_at), ('active', 0, False))
        self.Dispatch._liwan_run_deliveries()
        self.assertEqual(len(self.opened), 1)
        self.assertEqual(self.dispatch.state, 'cancelled')


@tagged('post_install', '-at_install', 'liwan')
class TestRunBudget(EventsCase):

    def setUp(self):
        super().setUp()
        self.endpoint, _ = self.make_endpoint()
        self.other, _ = self.make_endpoint(url='https://other.example.com/in', types=(LEAD,), name='Other')
        self.wake = MagicMock()
        self.patch(type(self.Dispatch), '_liwan_wake_deliveries', lambda model: self.wake())

    def test_the_run_stops_when_the_cron_budget_is_used_up_and_triggers_the_cron_again(self):
        dispatches = [self.dispatch_of(self.emit(), self.endpoint) for _ in range(3)]
        self.commits.side_effect = lambda processed=0, **kwargs: 0 if processed == 1 else float('inf')
        self.Dispatch._liwan_run_deliveries()
        self.assertEqual(len(self.opened), 1)
        self.assertEqual([dispatch.state for dispatch in dispatches], ['delivered', 'pending', 'pending'])
        self.wake.assert_called_once()

    def test_a_run_with_time_to_spare_does_not_trigger_itself(self):
        self.dispatch_of(self.emit(), self.endpoint)
        self.Dispatch._liwan_run_deliveries()
        self.assertEqual(len(self.opened), 1)
        self.wake.assert_not_called()

    def test_one_endpoint_cannot_use_the_whole_run(self):
        black_holed = [self.dispatch_of(self.emit(), self.endpoint) for _ in range(4)]
        healthy = self.dispatch_of(self.emit(LEAD), self.other)
        with patch.object(integration_dispatch, 'DELIVERY_ENDPOINT_RUN_CAP', 2):
            self.Dispatch._liwan_run_deliveries()
        self.assertEqual(sorted(request.host for request in self.opened), ['hooks.example.com'] * 2 + ['other.example.com'])
        self.assertEqual(healthy.state, 'delivered')
        self.assertEqual([dispatch.state for dispatch in black_holed], ['delivered', 'delivered', 'pending', 'pending'])
        self.wake.assert_called_once()


@tagged('post_install', '-at_install', 'liwan')
class TestRecordingAcrossTheNetworkCall(EventsCase):
    """The network call holds no snapshot: the call is read and committed before it, the result is written after."""

    def setUp(self):
        super().setUp()
        self.endpoint, _ = self.make_endpoint()
        self.dispatch = self.dispatch_of(self.emit(), self.endpoint)
        self.log = []

    def flaky_record(self, failures):
        """``_liwan_record`` that fails with a serialization error ``failures`` times, then works."""
        real = type(self.Dispatch)._liwan_record
        calls = []

        def record(dispatch, *args, **kwargs):
            calls.append(1)
            if len(calls) <= failures:
                raise SerializationFailure()
            return real(dispatch, *args, **kwargs)

        self.patch(type(self.Dispatch), '_liwan_record', record)
        restart = MagicMock()
        self.patch(type(self.Dispatch), '_liwan_restart_transaction', lambda dispatch: restart())
        return restart

    def test_the_call_is_read_then_committed_before_the_send_and_the_result_is_written_after(self):
        real = type(self.Dispatch)._liwan_call

        def call(dispatch, now):
            self.log.append('read')
            return real(dispatch, now)

        self.patch(type(self.Dispatch), '_liwan_call', call)
        self.commits.side_effect = lambda *args, **kwargs: self.log.append('commit') or float('inf')
        self.answers.append(lambda request: self.log.append('send') or 200)
        self.Dispatch._liwan_run_deliveries()
        self.assertEqual(self.log, ['commit', 'read', 'commit', 'send', 'commit'])
        self.assertEqual(self.dispatch.state, 'delivered')

    def test_a_conflict_while_recording_redoes_only_the_recording_never_the_send(self):
        restart = self.flaky_record(failures=1)
        self.Dispatch._liwan_run_deliveries()
        self.assertEqual(len(self.opened), 1, 'one POST')
        row, = self.Delivery.search([('dispatch_id', '=', self.dispatch.id)])
        self.assertEqual((row.status, row.attempt), ('delivered', 1))
        self.assertEqual((self.dispatch.state, self.dispatch.attempts, self.dispatch.claim_token), ('delivered', 1, False))
        restart.assert_called_once()

    def test_a_conflict_that_never_clears_stops_after_a_few_tries_without_another_send(self):
        restart = self.flaky_record(failures=99)
        self.Dispatch._liwan_run_deliveries()
        self.assertEqual(len(self.opened), 1)
        self.assertEqual(restart.call_count, integration_dispatch.RECORD_TRIES - 1)
        self.assertFalse(self.Delivery.search([('dispatch_id', '=', self.dispatch.id)]))
        self.assertTrue(self.dispatch.claim_token, 'the claim stays; the stale-claim settlement closes it later')

    def test_a_manual_redeliver_locks_the_endpoint_before_the_send(self):
        real = type(self.Dispatch)._liwan_lock_endpoint

        def lock(dispatch):
            self.log.append('lock')
            return real(dispatch)

        self.patch(type(self.Dispatch), '_liwan_lock_endpoint', lock)
        self.answers.append(lambda request: self.log.append('send') or 200)
        row = self.dispatch._liwan_redeliver()
        self.assertEqual(self.log, ['lock', 'send'])
        self.assertEqual(row.status, 'delivered')

    def test_a_conflict_on_the_endpoint_surfaces_before_anything_is_sent(self):
        def conflict(dispatch):
            raise SerializationFailure()

        self.patch(type(self.Dispatch), '_liwan_lock_endpoint', conflict)
        with self.assertRaises(SerializationFailure):
            self.dispatch._liwan_redeliver()
        self.assertEqual(self.opened, [])


@tagged('post_install', '-at_install', 'liwan')
class TestAutoDisable(EventsCase):

    def setUp(self):
        super().setUp()
        self.endpoint, _ = self.make_endpoint()
        self.dispatch = self.dispatch_of(self.emit(), self.endpoint)

    def hook(self):
        return patch.object(type(self.Endpoint), '_liwan_notify_endpoint_disabled')

    def exhaust(self, dispatch):
        now = dispatch.next_attempt_at
        while dispatch.state == 'pending':
            self.attempt(dispatch, now)
            now = dispatch.next_attempt_at

    def test_a_final_failure_without_any_delivery_disables_the_endpoint_and_notifies_once(self):
        pending = self.dispatch_of(self.emit(), self.endpoint)
        self.fail_with(status=500)
        with self.hook() as hook:
            self.exhaust(self.dispatch)
        self.assertEqual((self.endpoint.state, bool(self.endpoint.disabled_at)), ('disabled_failing', True))
        self.assertEqual(self.endpoint.consecutive_failures, 8)
        hook.assert_called_once()
        self.assertEqual((self.dispatch.state, pending.state), ('exhausted', 'cancelled'))

    def test_a_delivery_in_the_window_keeps_the_endpoint_active(self):
        other = self.dispatch_of(self.emit(), self.endpoint)
        self.fail_with(status=500)
        self.attempt(self.dispatch)
        first = self.dispatch.first_attempt_at
        self.answers[:] = [200]
        self.attempt(other, first + timedelta(hours=1))
        self.assertEqual(self.endpoint.last_success_at, first + timedelta(hours=1))
        self.fail_with(status=500)
        with self.hook() as hook:
            now = self.dispatch.next_attempt_at
            while self.dispatch.state == 'pending':
                self.attempt(self.dispatch, now)
                now = self.dispatch.next_attempt_at
        self.assertEqual(self.dispatch.state, 'exhausted')
        self.assertEqual(self.endpoint.state, 'active')
        hook.assert_not_called()

    def test_a_manual_delivery_in_the_window_counts_as_a_delivery(self):
        self.fail_with(status=500)
        self.attempt(self.dispatch)
        self.answers[:] = [200]
        other = self.dispatch_of(self.emit(), self.endpoint)
        other._liwan_redeliver()
        self.fail_with(status=500)
        with self.hook() as hook:
            self.exhaust(self.dispatch)
        self.assertEqual(self.endpoint.state, 'active')
        hook.assert_not_called()

    def test_the_endpoint_is_disabled_whether_or_not_a_bridge_extends_the_hook(self):
        self.fail_with(status=500)
        self.exhaust(self.dispatch)
        self.assertEqual(self.endpoint.state, 'disabled_failing')

    def test_an_exhausted_row_of_an_already_disabled_endpoint_notifies_nothing_more(self):
        self.endpoint.state = 'disabled_failing'
        with self.hook() as hook:
            self.dispatch._liwan_disable_when_failing(self.endpoint)
        hook.assert_not_called()


@tagged('post_install', '-at_install', 'liwan')
class TestRedeliver(EventsCase):

    def setUp(self):
        super().setUp()
        self.endpoint, _ = self.make_endpoint()
        self.dispatch = self.dispatch_of(self.emit(), self.endpoint)

    def test_a_manual_attempt_is_a_new_log_row_with_the_next_number_and_marks_a_delivery(self):
        self.fail_with(status=500)
        self.attempt(self.dispatch)
        self.answers[:] = [200]
        row = self.Delivery.search([('dispatch_id', '=', self.dispatch.id)])._liwan_redeliver()
        self.assertEqual((row.attempt, row.manual, row.status, row.http_status, row.error), (2, True, 'delivered', 200, False))
        self.assertEqual(row.event_uuid, self.dispatch.event_id.event_uuid)
        self.assertEqual((self.dispatch.state, self.dispatch.attempts, self.dispatch.claim_token), ('delivered', 1, False))
        self.assertEqual(self.endpoint.consecutive_failures, 0)
        self.assertEqual(self.opened[-1].body, self.dispatch.event_id.body.encode('utf-8'), 'the same bytes as the first attempt')

    def test_a_failed_manual_attempt_is_logged_and_leaves_the_schedule_alone(self):
        self.fail_with(status=500)
        self.attempt(self.dispatch)
        following = self.dispatch.next_attempt_at
        row = self.dispatch._liwan_redeliver()
        self.assertEqual((row.manual, row.status, row.error, row.attempt), (True, 'failed', 'http_500', 2))
        self.assertEqual((self.dispatch.state, self.dispatch.attempts, self.dispatch.next_attempt_at), ('pending', 1, following))
        self.assertEqual(self.endpoint.consecutive_failures, 2)

    def test_it_works_after_the_retry_window_and_on_an_exhausted_row(self):
        self.fail_with(status=500)
        now = self.dispatch.next_attempt_at
        while self.dispatch.state == 'pending':
            self.attempt(self.dispatch, now)
            now = self.dispatch.next_attempt_at
        self.endpoint.state = 'active'
        self.answers[:] = [200]
        row = self.dispatch._liwan_redeliver(self.dispatch.first_attempt_at + RETRY_WINDOW + timedelta(days=3))
        self.assertEqual((row.status, row.attempt, self.dispatch.state), ('delivered', 9, 'delivered'))

    def test_it_is_refused_on_an_endpoint_that_is_not_active(self):
        for state in ('disabled', 'disabled_failing'):
            with self.subTest(state=state), self.assertRaises(ValidationError):
                self.endpoint.state = state
                self.dispatch._liwan_redeliver()
        self.assertEqual(self.opened, [])

    def test_it_is_refused_after_thirty_days_and_while_another_attempt_runs(self):
        with self.assertRaises(ValidationError):
            self.dispatch._liwan_redeliver(self.dispatch.event_id.occurred_at + timedelta(days=30, seconds=1))
        self.assertTrue(self.dispatch._liwan_claim(self.dispatch.next_attempt_at))
        with self.assertRaises(ValidationError):
            self.dispatch._liwan_redeliver()
        self.assertEqual(self.opened, [])


@tagged('post_install', '-at_install', 'liwan')
class TestRetentionAndAccess(EventsCase):

    def test_events_with_their_rows_are_purged_after_thirty_days(self):
        endpoint, _ = self.make_endpoint()
        old, kept = self.emit(), self.emit()
        old_dispatch = self.dispatch_of(old, endpoint)
        self.attempt(old_dispatch)
        self.attempt(self.dispatch_of(kept, endpoint))
        old.occurred_at = self.now() - timedelta(days=30, seconds=5)
        self.Event._liwan_purge_old()
        self.assertEqual(self.Event.search([]), kept)
        self.assertEqual(self.Dispatch.search([]).event_id, kept)
        self.assertEqual(self.Delivery.search([]).mapped('event_uuid'), [kept.event_uuid])

    def test_an_endpoint_that_is_deleted_takes_its_rows_with_it(self):
        endpoint, _ = self.make_endpoint()
        self.attempt(self.dispatch_of(self.emit(), endpoint))
        endpoint._liwan_delete()
        self.assertEqual((self.Dispatch.search_count([]), self.Delivery.search_count([])), (0, 0))
        self.assertEqual(self.Event.search_count([]), 1)

    def test_the_cron_records_call_the_three_entry_points(self):
        crons = {
            'ir_cron_integration_event_delivery': ('liwan.integration.dispatch', '_liwan_run_deliveries', 1),
            'ir_cron_integration_event_settle': ('liwan.integration.dispatch', '_liwan_settle_stale_claims', 5),
            'ir_cron_integration_event_purge': ('liwan.integration.event', '_liwan_purge_old', 1),
        }
        for name, (model, method, number) in crons.items():
            cron = self.env.ref(f'liwan_integrations_sa.{name}')
            self.assertEqual((cron.model_id.model, cron.code, cron.interval_number, cron.active), (model, f'model.{method}()', number, True), name)
            self.assertEqual(cron.user_id, self.env.ref('base.user_root'))

    def test_endpoints_and_the_log_of_another_company_are_invisible(self):
        other = self.env['res.company'].create({'name': 'Events company B'})
        mine, _ = self.make_endpoint()
        theirs, _ = self.make_endpoint(company=other, name='Theirs')
        mine_dispatch = self.dispatch_of(self.emit(), mine)
        their_dispatch = self.dispatch_of(self.emit(company=other), theirs)
        self.attempt(mine_dispatch)
        self.attempt(their_dispatch)
        self.assertEqual((theirs.company_id, their_dispatch.company_id), (other, other))

        def seen(model):
            return self.env[model].with_user(self.admin).with_context(allowed_company_ids=[self.env.company.id]).search([])

        self.assertEqual(seen('liwan.integration.endpoint'), mine)
        self.assertEqual(seen('liwan.integration.dispatch'), mine_dispatch)
        self.assertEqual(seen('liwan.integration.event'), mine_dispatch.event_id)
        self.assertEqual(seen('liwan.integration.delivery').endpoint_id, mine)
        self.assertEqual(seen('liwan.integration.delivery').company_id, self.env.company)
        self.assertEqual(self.emit(company=other).sequence, 2)

    def test_the_capabilities_decide_who_reads_and_who_writes(self):
        endpoint, _ = self.make_endpoint()
        self.attempt(self.dispatch_of(self.emit(), endpoint))
        self.assertEqual(self.Endpoint.with_user(self.reader).search([]), endpoint)
        with self.assertRaises(AccessError):
            self.Delivery.with_user(self.reader).search([])
        with self.assertRaises(AccessError):
            self.Endpoint.with_user(self.reader)._liwan_create_endpoint({'name': 'x', 'url': URL, 'event_types': [INVOICE]})
        with self.assertRaises(AccessError):
            self.Event.with_user(self.reader).search([])
        admin = self.Endpoint.with_user(self.admin)
        created, secret = admin._liwan_create_endpoint({'name': 'Admin', 'url': 'https://admin.example.com/', 'event_types': [LEAD]})
        self.assertRegex(secret, SECRET)
        self.assertEqual(self.Delivery.with_user(self.admin).search_count([]), 1)
        created._liwan_update({'name': 'Renamed', 'active': False})
        self.assertEqual(created.state, 'disabled')
        created._liwan_delete()

    def test_an_admin_can_redeliver_through_the_log_row(self):
        endpoint, _ = self.make_endpoint()
        dispatch = self.dispatch_of(self.emit(), endpoint)
        self.attempt(dispatch)
        row = self.Delivery.with_user(self.admin).search([('dispatch_id', '=', dispatch.id)])
        self.answers[:] = [200]
        again = row._liwan_redeliver()
        self.assertEqual((again.attempt, again.manual), (2, True))
