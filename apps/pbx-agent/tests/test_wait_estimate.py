"""Queue wait estimates use measured conversations and guard native waiting callers at execution."""
import unittest
import xml.etree.ElementTree as ET
from dataclasses import replace

import test_callcenter as cc_tests
import test_odoo_routes as route_tests
from fakes import queue_row
from test_odoo_routes import signed_request

from pbx_agent.callcenter import CallCenter
from pbx_agent.esl import EslClient
from pbx_agent.xml_curl import render_xml_curl

CALLER = cc_tests.CALLER
QUEUE = cc_tests.QUEUE
AGENT = cc_tests.AGENT


class WaitEstimateTest(unittest.TestCase):
    setUp = cc_tests.CallCenterTest.setUp
    commands = cc_tests.CallCenterTest.commands

    def enable(self, **changes):
        self.store.upsert_queue(replace(queue_row('acme'), wait_time_announcement=True, max_wait_seconds=1800,
                                       position_announcement_seconds=30, **changes))
        self.engine.rebuild()
        self.esl.answers['callcenter_config agent list'] = f'name|status|state\n{AGENT}|Available|In a queue call\n+OK\n'
        for name in ('cc_agent_found', 'cc_agent_bridged', 'bridge_uuid', 'liwan_callback_internal', 'liwan_callback_offer_token'):
            self.esl.answers[f'uuid_getvar {CALLER} {name}'] = '_undef_'

    def sample(self, index, duration=120):
        caller = f'5f0c7a1e-0000-4000-8000-{index:012d}'
        self.engine.handle_event(cc_tests.queue_event('member-queue-start', caller=caller))
        self.engine.handle_event(cc_tests.queue_event('bridge-agent-start', caller=caller))
        self.engine.handle_event(cc_tests.bridge_event(caller))
        self.now += duration
        self.engine.handle_event({'Event-Name': 'CHANNEL_HANGUP_COMPLETE', 'Unique-ID': caller})

    def waiting(self, *, state='Waiting'):
        self.engine.handle_event(cc_tests.queue_event('member-queue-start'))
        self.esl.answers[f'callcenter_config queue list members {QUEUE}'] = (
            f'queue|session_uuid|joined_epoch|state\n{QUEUE}|{CALLER}|{int(self.now)}|{state}\n+OK\n')

    def render(self, **params):
        tokens = self.commands(f'uuid_setvar {CALLER} liwan_queue_announcement_token ')
        self.assertTrue(tokens)
        token = tokens[-1].rsplit(' ', 1)[1]
        xml = render_xml_curl({'section': 'dialplan', 'Caller-Context': 'tenant_acme',
                              'Hunt-Context': 'tenant_acme', 'Hunt-Destination-Number': 'liwan_queue_announcement',
                              'Caller-Destination-Number': '2001', 'variable_domain_name': 'acme.example.test',
                              'Unique-ID': CALLER, 'variable_liwan_queue_announcement_token': token, **params},
                             settings=self.settings, store=self.store, clock=lambda: self.now, announcements=self.engine)
        return [(item.attrib['application'], item.attrib.get('data', '')) for item in ET.fromstring(xml).findall('.//action')]

    def due(self):
        self.now += 31
        self.engine.tick()

    def test_three_completed_human_calls_with_wrapup_announce_approximate_minutes(self):
        self.enable(position_announcement=True)
        for index in range(3):
            self.sample(index + 10)
        self.waiting()
        self.due()
        self.assertIn(f"uuid_broadcast {CALLER} 'execute_extension::liwan_queue_announcement XML tenant_acme' aleg", self.esl.commands)
        actions = self.render()
        self.assertEqual([data for app, data in actions if app == 'playback'], [
            '/usr/share/freeswitch/sounds/liwan/position/1.wav', '/usr/share/freeswitch/sounds/liwan/wait/3.wav'])
        self.assertFalse(any(app in {'answer', 'bridge', 'record_session'} for app, _ in actions))
        self.assertEqual(self.render(), [])

    def test_estimate_is_the_same_for_every_queue_strategy(self):
        for strategy in ('ring_all', 'longest_idle', 'round_robin', 'sequential', 'random', 'fewest_calls'):
            with self.subTest(strategy=strategy):
                self.setUp()
                self.enable(strategy=strategy)
                for index in range(3):
                    self.sample(index + 10)
                self.waiting()
                self.due()
                self.assertEqual([data for app, data in self.render() if app == 'playback'],
                                 ['/usr/share/freeswitch/sounds/liwan/wait/3.wav'])

    def test_insufficient_stale_disconnected_or_purged_samples_never_invent_minutes(self):
        self.enable()
        self.sample(10)
        self.sample(11)
        self.waiting()
        self.due()
        self.assertFalse(any('/wait/' in data for _, data in self.render()))
        self.sample(12)
        self.now += 1801
        self.due()
        self.assertFalse(any('/wait/' in data for _, data in self.render()))
        for index in range(13, 16):
            self.sample(index)
        self.engine.stream_connected()
        self.due()
        self.assertFalse(any('/wait/' in data for _, data in self.render()))
        self.engine.purge_tenant(self.tenant)
        self.due()
        self.assertEqual(self.engine.waiting_count('acme', 4), 0)

    def test_answer_callback_wrong_token_and_expired_guard_cannot_receive_audio(self):
        self.enable()
        for index in range(3):
            self.sample(index + 10)
        for guard in ('answered', 'virtual', 'callback', 'expired', 'token'):
            with self.subTest(guard=guard):
                self.waiting(state='Answered' if guard == 'answered' else 'Waiting')
                self.due()
                self.esl.answers[f'uuid_getvar {CALLER} liwan_callback_internal'] = 'true' if guard == 'virtual' else '_undef_'
                self.esl.answers[f'uuid_getvar {CALLER} liwan_callback_offer_token'] = 'offering' if guard == 'callback' else '_undef_'
                if guard == 'expired':
                    self.now += 11
                changes = {'variable_liwan_queue_announcement_token': 'bad'} if guard == 'token' else {}
                self.assertFalse(any(app == 'playback' for app, _ in self.render(**changes)))

    def test_missing_wait_file_preserves_position_and_elapsed_deadline_skips_estimate(self):
        self.enable(position_announcement=True)
        for index in range(3):
            self.sample(index + 10)
        self.waiting()
        self.due()
        self.esl.answers['file_exists /usr/share/freeswitch/sounds/liwan/wait/3.wav'] = 'false'
        self.assertEqual([data for app, data in self.render() if app == 'playback'], ['/usr/share/freeswitch/sounds/liwan/position/1.wav'])
        self.now += 1700
        self.due()
        self.assertFalse(any('/wait/' in data for _, data in self.render()))

    def test_idle_or_unreachable_staff_and_subminute_or_overpack_values_stay_silent(self):
        self.enable()
        for index in range(3):
            self.sample(index + 10, 10)
        self.waiting()
        self.due()
        self.assertFalse(any('/wait/' in data for _, data in self.render()))

        for index in range(13, 16):
            self.sample(index, 120)
        self.esl.answers['callcenter_config agent list'] = f'name|status|state\n{AGENT}|Available|Waiting\n+OK\n'
        self.due()
        self.assertFalse(any('/wait/' in data for _, data in self.render()))
        self.esl.answers['callcenter_config agent list'] = f'name|status|state\n{AGENT}|Available|In a queue call\n+OK\n'
        self.esl.answers[cc_tests.LISTING] = 'Total items returned: 0\n'
        self.due()
        self.assertFalse(any('/wait/' in data for _, data in self.render()))

    def test_free_worker_and_rounding_past_deadline_suppress_estimate(self):
        from pbx_agent.wait_estimate import WaitEstimates
        evidence = WaitEstimates()
        for index in range(3):
            evidence.bridged('acme', 4, f'caller{index}', now=0)
            evidence.completed(f'caller{index}', now=180)
        options = dict(now=181, ahead=0, staff=2, busy=1, wrap_up_seconds=10, remaining_seconds=300)
        self.assertIsNone(evidence.minutes('acme', 4, **options))
        options.update(staff=1, busy=1, remaining_seconds=200)
        self.assertIsNone(evidence.minutes('acme', 4, **options))
        options.update(remaining_seconds=240)
        self.assertEqual(evidence.minutes('acme', 4, **options), 4)

    def test_pending_guards_expire_without_render_and_hangup_removes_them(self):
        self.enable()
        self.waiting()
        self.due()
        self.assertIn(CALLER, self.engine._announcements)
        self.now += 11
        self.engine.tick()
        self.assertNotIn(CALLER, self.engine._announcements)
        self.due()
        self.assertIn(CALLER, self.engine._announcements)
        self.engine.handle_event({'Event-Name': 'CHANNEL_HANGUP_COMPLETE', 'Unique-ID': CALLER})
        self.assertNotIn(CALLER, self.engine._announcements)

    def test_restart_has_no_samples_and_ended_without_bridge_is_not_a_sample(self):
        self.enable()
        for index in range(3):
            self.sample(index + 10)
        self.engine = CallCenter(self.settings, self.store, EslClient(self.esl), self.events, clock=lambda: self.now)
        self.engine.rebuild()
        self.waiting()
        for index in range(20, 23):
            self.engine.handle_event(cc_tests.queue_event('member-queue-start', caller=str(index)))
            self.now += 120
            self.engine.handle_event({'Event-Name': 'CHANNEL_HANGUP_COMPLETE', 'Unique-ID': str(index)})
        self.due()
        self.assertFalse(any('/wait/' in data for _, data in self.render()))

    def test_missing_live_staff_reading_keeps_position_audio(self):
        from pbx_agent.esl import EslError
        self.enable(position_announcement=True)
        for index in range(3):
            self.sample(index + 10)
        self.waiting()
        self.due()
        self.esl.answers['callcenter_config agent list'] = EslError('unreachable')
        self.assertEqual([data for app, data in self.render() if app == 'playback'], ['/usr/share/freeswitch/sounds/liwan/position/1.wav'])

    def test_missing_join_epoch_cannot_invent_remaining_wait_deadline(self):
        self.enable(position_announcement=True)
        for index in range(3):
            self.sample(index + 10)
        self.waiting()
        self.esl.answers[f'callcenter_config queue list members {QUEUE}'] = f'queue|session_uuid|state\n{QUEUE}|{CALLER}|Waiting\n+OK\n'
        self.due()
        self.assertEqual([data for app, data in self.render() if app == 'playback'], ['/usr/share/freeswitch/sounds/liwan/position/1.wav'])

    def test_evidence_is_bounded_and_scoped_to_own_tenant_queue(self):
        from pbx_agent.wait_estimate import WaitEstimates
        evidence = WaitEstimates()
        for index in range(100):
            evidence.bridged('acme', 4, str(index), now=0)
            evidence.completed(str(index), now=180)
        options = dict(now=181, ahead=0, staff=1, busy=1, wrap_up_seconds=10, remaining_seconds=600)
        self.assertEqual(evidence.minutes('acme', 4, **options), 4)
        self.assertIsNone(evidence.minutes('beta', 4, **options))
        self.assertIsNone(evidence.minutes('acme', 5, **options))
        self.assertLessEqual(len(evidence._samples[('acme', 4)]), 64)
        evidence.clear('beta')
        self.assertEqual(evidence.minutes('acme', 4, **options), 4)
        evidence.clear('acme')
        self.assertIsNone(evidence.minutes('acme', 4, **options))
        for index in range(3):
            evidence.bridged('acme', 4, str(index), now=0)
            evidence.completed(str(index), now=4000)
        options.update(now=4001, remaining_seconds=7200)
        self.assertIsNone(evidence.minutes('acme', 4, **options))


class WaitEstimateProjectionTest(unittest.TestCase):
    setUp = route_tests.OdooRoutesTest.setUp

    def test_signed_queue_wait_flag_defaults_false_and_is_strict_boolean(self):
        payload = route_tests.queue_payload()
        response = signed_request(self.client, 'PUT', '/queues/4', payload=payload)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(self.store.get_queue('acme', queue_id=4).wait_time_announcement)
        payload['wait_time_announcement'] = True
        self.assertEqual(signed_request(self.client, 'PUT', '/queues/4', payload=payload).status_code, 200)
        self.assertTrue(self.store.get_queue('acme', queue_id=4).wait_time_announcement)
        payload['wait_time_announcement'] = 'true'
        self.assertEqual(signed_request(self.client, 'PUT', '/queues/4', payload=payload).status_code, 422)
