"""Read-only queue snapshots, independent of the event counters and of customer identities."""
import tempfile
import unittest
from pathlib import Path

from fakes import FakeCellStore, FakeEsl, make_settings, make_tenant, queue_row

from pbx_agent.esl import EslClient, EslError
from pbx_agent.queue_status import QueueStatus

HEADER = 'queue|session_uuid|joined_epoch|bridge_epoch|serving_agent|state|cid_number'
NAME = 'q4@acme.example.test'
COMMAND = f'callcenter_config queue list members {NAME}'


def listing(*rows):
    return HEADER + '\n' + '\n'.join(rows) + '\n+OK\n'


class QueueStatusTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.now = 1700000000.0
        self.tenant = make_tenant('acme')
        self.settings = make_settings(Path(self.tmp.name), tenants=[self.tenant])
        self.store = FakeCellStore()
        self.store.upsert_queue(queue_row('acme'))
        self.esl = FakeEsl({COMMAND: '+OK\n'})
        self.status = QueueStatus(self.store, EslClient(self.esl), clock=lambda: self.now)

    def read(self):
        return self.status.read(self.tenant, [4])

    def test_warming_then_authoritative_waiting_trying_and_answered_without_identifiers(self):
        self.assertEqual(self.read()['queues'][0]['state'], 'warming')
        self.esl.answers[COMMAND] = listing(
            f'{NAME}|private-call|1699999980|0||Waiting|+966500000000',
            f'{NAME}|private-call-2|1699999990|0||Trying|+966500000001',
            f'{NAME}|private-call-3|1699999900|1699999995|1001@acme.example.test|Answered|+966500000002',
        )
        self.status.refresh()
        answer = self.read()
        self.assertEqual(answer['queues'][0], {
            'queue_id': 4, 'state': 'ready', 'measured_at': self.now,
            'waiting_seconds': [20, 10], 'active': [{'extension': '1001', 'seconds': 5}],
        })
        self.assertNotIn('private-call', str(answer))
        self.assertNotIn('+966', str(answer))

    def test_snapshot_replaces_departed_calls_and_ages_out_without_invented_zero(self):
        self.read()
        self.status.refresh()
        self.assertEqual(self.read()['queues'][0]['waiting_seconds'], [])
        self.now += 31
        row = self.read()['queues'][0]
        self.assertEqual(row['state'], 'stale')
        self.assertEqual(row['measured_at'], self.now - 31)
        self.esl.answers[COMMAND] = EslError('down')
        self.status.refresh()
        row = self.read()['queues'][0]
        self.assertEqual(row['state'], 'unavailable')
        self.assertIsNone(row['waiting_seconds'])
        self.assertIsNone(row['active'])
        self.esl.answers[COMMAND] = '+OK\n'
        self.now += 6
        self.status.refresh()
        self.assertEqual(self.read()['queues'][0]['state'], 'ready')

    def test_malformed_foreign_queue_or_impossible_times_are_unknown(self):
        for reply in ('', HEADER, listing(f'{NAME}|x|oops|0||Waiting|'),
                      listing('q4@other.example.test|x|1699999990|0||Waiting|'),
                      listing(f'{NAME}|x|1800000010|0||Waiting|')):
            with self.subTest(reply=reply):
                self.read()
                self.esl.answers[COMMAND] = reply
                self.now += 6
                self.status.refresh()
                self.assertEqual(self.read()['queues'][0]['state'], 'unavailable')

    def test_foreign_agent_name_is_never_emitted(self):
        self.read()
        self.esl.answers[COMMAND] = listing(f'{NAME}|x|1699999900|0|1001@foreign.test|Answered|')
        self.status.refresh()
        self.assertEqual(self.read()['queues'][0]['active'], [{'extension': None, 'seconds': None}])

    def test_inactive_missing_or_foreign_queue_is_refused_before_any_esl(self):
        with self.assertRaises(ValueError):
            self.status.read(self.tenant, [9])
        self.assertEqual(self.esl.commands, [])

    def test_unreachable_cell_is_unknown_even_with_cached_queue_configuration(self):
        self.read()
        self.status.refresh()
        self.store.is_reachable = False
        self.now += 6
        self.status.refresh()
        answer = self.read()
        self.assertEqual(answer['queues'][0]['state'], 'unavailable')
        self.assertEqual(answer['cell_state'], 'unavailable')

    def test_departed_and_abandoned_call_disappear_from_the_next_snapshot(self):
        self.read()
        self.esl.answers[COMMAND] = listing(f'{NAME}|left|1699999990|0||Waiting|')
        self.status.refresh()
        self.assertEqual(self.read()['queues'][0]['waiting_seconds'], [10])
        self.now += 6
        self.esl.answers[COMMAND] = listing(f'{NAME}|left|1699999990|0||Abandoned|')
        self.status.refresh()
        self.assertEqual(self.read()['queues'][0]['waiting_seconds'], [])

    def test_only_requested_queues_are_refreshed_and_interest_expires(self):
        self.read()
        self.status.refresh()
        self.assertEqual(self.esl.commands, [COMMAND])
        self.now += 61
        self.status.refresh()
        self.assertEqual(self.esl.commands, [COMMAND])
        self.assertEqual(self.read()['queues'][0]['state'], 'warming')

    def test_purge_and_tenant_config_replacement_cannot_reuse_previous_measurement(self):
        from dataclasses import replace
        self.read()
        self.status.refresh()
        self.status.forget(self.tenant.tenant_id)
        self.assertEqual(self.read()['queues'][0]['state'], 'warming')
        self.status.refresh()
        replacement = replace(self.tenant, reverse_key=b'x' * 32)
        self.assertEqual(self.status.read(replacement, [4])['queues'][0]['state'], 'warming')

    def test_cell_health_expires_with_empty_or_stale_interest(self):
        self.read()
        self.status.refresh()
        self.assertEqual(self.status.read(self.tenant, [])['cell_state'], 'unknown')
        self.now += 31
        self.assertEqual(self.read()['cell_state'], 'unknown')

    def test_untrusted_caller_delimiters_and_unknown_states_fail_closed(self):
        self.read()
        for reply in (listing(f'{NAME}|x|1699999990|0||Waiting|bad|caller'),
                      listing(f'{NAME}|x|1699999990|0||Unknown|'),
                      listing(f'{NAME}|x|1699999990|0||Waiting|bad\ncaller')):
            self.esl.answers[COMMAND] = reply
            self.now += 6
            self.status.refresh()
            row = self.read()['queues'][0]
            self.assertEqual(row['state'], 'unavailable')
            self.assertNotIn('caller', str(row))

    def test_one_sweep_is_bounded_and_later_sweeps_reach_other_requested_queues(self):
        from dataclasses import replace
        for queue_id in range(5, 10):
            self.store.upsert_queue(replace(queue_row('acme'), queue_id=queue_id, number=str(700 + queue_id)))
        self.status.read(self.tenant, list(range(4, 10)))
        self.status.refresh()
        self.assertEqual(len(self.esl.commands), 4)
        self.status.refresh()
        self.assertEqual(len(self.esl.commands), 6)

    def test_one_failed_queue_cannot_leave_a_green_cell_badge(self):
        from dataclasses import replace
        self.store.upsert_queue(replace(queue_row('acme'), queue_id=5, number='705'))
        self.status.read(self.tenant, [4, 5])
        self.esl.answers[COMMAND] = EslError('down')
        self.status.refresh()
        self.assertEqual(self.status.read(self.tenant, [4, 5])['cell_state'], 'unavailable')

    def test_a_mixed_tenant_store_reply_cannot_authorize_a_requested_id(self):
        from dataclasses import replace
        from unittest.mock import patch
        foreign = replace(queue_row('other'), queue_id=9)
        with patch.object(self.store, 'list_queues', return_value=[foreign]), self.assertRaises(ValueError):
            self.status.read(self.tenant, [9])

    def test_abandoned_rows_with_empty_session_do_not_hide_live_members(self):
        self.read()
        header = ('queue|instance_id|uuid|session_uuid|cid_number|cid_name|system_epoch|joined_epoch|'
                  'rejoined_epoch|bridge_epoch|abandoned_epoch|base_score|skill_score|serving_agent|'
                  'serving_system|state|score')
        self.esl.answers[COMMAND] = '\n'.join([
            header,
            f'{NAME}|single_box|old-uuid||+966500000001|Caller|1699999900|1699999900|0|0|1699999950|0|0|ring-all||Abandoned|43',
            f'{NAME}|single_box|live-uuid|live-session|+966500000002|Caller 2|1699999990|1699999990|0|0|0|0|0|ring-all||Trying|10',
            '+OK',
        ])
        self.status.refresh()
        row = self.read()['queues'][0]
        self.assertEqual(row['state'], 'ready')
        self.assertEqual(row['waiting_seconds'], [10])
        self.assertEqual(row['active'], [])
        self.assertNotIn('+966', str(row))
