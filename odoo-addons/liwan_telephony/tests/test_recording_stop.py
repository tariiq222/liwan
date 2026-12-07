# Part of Odoo. See LICENSE file for copyright and licensing details.
"""Stopping the recorders when the database says recording is off (design 4.4).

The dialplan reads the recording policy when a call starts, so a call already up keeps recording after the switch is
turned off: the stop request that follows the off policy is what makes the switch true for the channels that are up
now. A call that hangs up stops its recorder with its channel, so it is never stopped again and its file stays the
call's recording. A stop the agent refuses is reported and marks nothing.
"""
import json
import urllib.error

from odoo.tests import tagged

from .common import AGENT_KEY, AGENT_URL, LiwanTelephonyEventsCase

DIALOG_LOGGER = 'odoo.addons.liwan_telephony.models.agent_client'
STOP_PATH = '/recordings/stop'
CONFIG_PATH = '/recording/config'


@tagged('post_install', '-at_install', 'liwan')
class TestRecordingStop(LiwanTelephonyEventsCase):
    """Every transition that turns recording off stops the recorders that are up, or says why it could not."""

    def setUp(self):
        super().setUp()
        self.set_agent(AGENT_URL, AGENT_KEY)
        self.sent = []
        self.patch_agent(self.answer)
        self.settings = self.env['liwan.telephony.settings']._liwan_current()

    def answer(self, method, url, payload, headers):
        """The agent applies the policy it is given and stops every live call on a stop request."""
        body = json.loads(payload) if payload else {}
        self.sent.append((method, url, body))
        if url.endswith(STOP_PATH):
            return {'stopped': []}
        return {'applied': True}

    def refuse_stop(self, method, url, payload, headers):
        """The agent takes the policy and cannot reach Asterisk for the stop."""
        self.sent.append((method, url, json.loads(payload) if payload else {}))
        if url.endswith(STOP_PATH):
            reason = 'asterisk down'
            raise urllib.error.URLError(reason)
        return {'applied': True}

    def live_call(self, linkedid, state='answered'):
        return self.env['liwan.telephony.call'].create({
            'linkedid': linkedid,
            'direction': 'out',
            'state': state,
        })

    def switch(self, policy):
        """Save the policy the way the settings route does, then run the pushes the commit queued."""
        self.settings.write({'recording_policy': policy})
        self.settings._liwan_queue_agent_push()
        self.env.cr.postcommit.run()

    def commands(self):
        """The requests that reached the agent, by path, one list per path."""
        return [(url.removeprefix(AGENT_URL), json.dumps(body, sort_keys=True)) for _method, url, body in self.sent]

    def stops(self):
        """The stop requests that reached the agent: one body each, in order."""
        return [body for _method, url, body in self.sent if url.endswith(STOP_PATH)]

    def recorded_and_ended(self, linkedid):
        """A call the agent recorded and closed: the recording-ready event is the call's last event."""
        self.post_event(self.make_envelope(f'{linkedid}-end', linkedid=linkedid, state='ended', recording='ready'))
        call = self.env['liwan.telephony.call'].search([('linkedid', '=', linkedid)])
        self.assertEqual((call.state, call.recording_state), ('ended', 'available'))
        return call

    def test_switching_the_policy_off_stops_the_recording_of_every_live_call(self):
        """The policy leaves first, then the stop, in that order and after the commit: the pbx holds no stop without
        the off policy behind it. The stop names no call, because every live channel of the database is one the
        policy no longer allows."""
        live = self.live_call('1764400000.1')
        self.switch('off')
        self.assertEqual(self.commands()[0][0], CONFIG_PATH)
        self.assertEqual(json.loads(self.commands()[0][1]), {
            'database': self.env.cr.dbname, 'policy': 'off', 'announce': True,
        })
        self.assertEqual(self.stops(), [{'database': self.env.cr.dbname}])
        self.assertEqual(live.recording_state, 'none')

    def test_switching_the_policy_on_stops_nothing(self):
        """Only the transition to off stops a recorder: turning recording on leaves every call on the policy."""
        self.switch('always')
        self.assertEqual([path for path, _body in self.commands()], [CONFIG_PATH])
        self.assertEqual(self.stops(), [])

    def test_a_recorded_call_that_hangs_up_keeps_its_recording(self):
        """Asterisk ends the recorder with the channel, so a finished call is not what the stop is for: its file stays
        the call's recording, and the off switch that follows takes nothing from it."""
        recorded = self.recorded_and_ended('1764400001.1')
        self.switch('off')
        self.assertEqual(self.stops(), [{'database': self.env.cr.dbname}])
        self.assertEqual(recorded.recording_state, 'available')

    def test_a_refused_stop_is_reported_and_never_marks_a_live_call_recorded(self):
        """The agent takes the policy and cannot stop the channels: the failure names the database, the call keeps the
        truth (no recording was announced), and the next save asks again."""
        live = self.live_call('1764400002.1')
        self.patch_agent(self.refuse_stop)
        with self.assertLogs(DIALOG_LOGGER, level='WARNING') as logs:
            self.switch('off')
        self.assertIn(self.env.cr.dbname, ' '.join(logs.output))
        self.assertIn(STOP_PATH, ' '.join(logs.output))
        self.assertEqual(self.stops(), [{'database': self.env.cr.dbname}])
        self.assertEqual(live.recording_state, 'none')
        # The push is not a one-shot: the same save again asks the agent to stop what is still recording.
        with self.assertLogs(DIALOG_LOGGER, level='WARNING'):
            self.switch('off')
        self.assertEqual(self.stops(), [{'database': self.env.cr.dbname}] * 2)

    def test_a_stop_answer_that_is_not_a_stopped_list_is_reported(self):
        """An answer the contract does not allow is reported rather than read as "nothing was recording"."""
        live = self.live_call('1764400003.1')

        def answer_oddly(method, url, payload, headers):
            self.sent.append((method, url, json.loads(payload) if payload else {}))
            return {'stopped': 'all'}

        self.patch_agent(answer_oddly)
        with self.assertLogs(DIALOG_LOGGER, level='WARNING') as logs:
            self.switch('off')
        self.assertIn(self.env.cr.dbname, logs.output[0])
        self.assertEqual(live.recording_state, 'none')

    def test_the_ordinary_recorded_call_stays_green(self):
        """The policy on is the ordinary path: the ready event marks the recording available and no stop is asked."""
        self.switch('always')
        call = self.recorded_and_ended('1764400005.1')
        self.assertEqual(call.recording_state, 'available')
        self.assertEqual(self.stops(), [])

    def test_uninstalling_the_module_leaves_recording_off_and_stops_the_recordings_that_are_up(self):
        """A removed addon holds no policy and no sweep, so the hook tells the agent recording is off and stops the
        channels that are up while the models and the settings are still there."""
        live = self.live_call('1764400006.1', 'ringing')

        from odoo.addons.liwan_telephony import (  # noqa: PLC0415 - the attribute Odoo resolves
            uninstall_hook,
        )

        uninstall_hook(self.env)
        self.assertEqual(self.commands()[0][0], CONFIG_PATH)
        self.assertEqual(json.loads(self.commands()[0][1]), {
            'database': self.env.cr.dbname, 'policy': 'off', 'announce': False,
        })
        self.assertEqual(self.stops(), [{'database': self.env.cr.dbname}])
        self.assertEqual(live.recording_state, 'none')
