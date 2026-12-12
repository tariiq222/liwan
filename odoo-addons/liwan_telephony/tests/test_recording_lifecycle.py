# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The life of a recording's data: the append-only listen trail, the anonymised call that keeps it, and the request
to the agent that never leaves for another host."""
import json
import threading
import urllib.error
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer

from odoo import fields
from odoo.exceptions import AccessError
from odoo.tests import tagged

from .common import (
    AGENT_KEY,
    AGENT_URL,
    MANAGER_PASSWORD,
    LiwanTelephonyCase,
    LiwanTelephonyEventsCase,
    set_feature,
)
from odoo.addons.liwan_telephony.models.agent_client import (
    AGENT_TIMEOUT_SECONDS,
    LINK_TIMEOUT_SECONDS,
)
from odoo.addons.liwan_telephony.models.feature_registry import (
    EVENTS_FEATURE,
    RECORDING_FEATURE,
)
from odoo.addons.liwan_telephony.models.telephony_call import RETENTION_CRON
from odoo.addons.liwan_telephony.models.telephony_cron import (
    DELETE_RECORDINGS_PATH,
    LOST_END_GRACE,
    SWEEP_RECORDINGS_PATH,
)

ACCESS = 'liwan.telephony.recording.access'


@tagged('post_install', '-at_install', 'liwan')
class TestRecordingLifecycle(LiwanTelephonyCase):

    def setUp(self):
        super().setUp()
        set_feature(self, EVENTS_FEATURE)
        set_feature(self, RECORDING_FEATURE)
        self.call.write({'recording_state': 'available', 'state': 'ended'})
        self.set_agent(AGENT_URL, AGENT_KEY)
        self.link = f'/api/v1/telephony/calls/{self.call.id}/recording'
        self.sent = []
        agent = type(self.env['liwan.telephony.agent'])
        self.real_send = agent._liwan_send
        self.patch(agent, '_liwan_send', lambda _model, *request: self.answer(*request))

    def answer(self, method, url, payload, headers, timeout):
        body = json.loads(payload)
        self.sent.append((url.removeprefix(AGENT_URL), body, timeout))
        if url.endswith(DELETE_RECORDINGS_PATH):
            return {'deleted': body['linkedids'], 'missing': []}
        if url.endswith(SWEEP_RECORDINGS_PATH):
            return {'deleted': []}
        return {'url': 'https://recordings.test/a.wav', 'expiresInSeconds': 60}

    def listen(self):
        self.sign_in(self.manager, MANAGER_PASSWORD)
        return self.api('GET', self.link)

    def trail(self):
        return self.env[ACCESS].search([('call_id', '=', self.call.id)])

    def test_the_listen_trail_is_written_by_the_route_alone_and_never_changed(self):
        self.assertEqual(self.listen().status_code, 200)
        self.assertEqual(self.sent[0][2], LINK_TIMEOUT_SECONDS)
        entry = self.trail()
        self.assertEqual((len(entry), entry.user_id), (1, self.manager))
        # Neither a person nor an elevated environment writes, rewrites or removes an entry outside the route.
        for env_entry in (entry, entry.with_user(self.manager)):
            with self.assertRaises(AccessError):
                env_entry.create({'call_id': self.call.id, 'user_id': self.phone_user.id})
            with self.assertRaises(AccessError):
                env_entry.write({'listened_at': '2020-01-01 00:00:00'})
            with self.assertRaises(AccessError):
                env_entry.unlink()
        self.assertEqual(self.trail(), entry)

    def test_an_anonymised_call_forgets_the_party_and_keeps_its_trail(self):
        self.assertEqual(self.listen().status_code, 200)
        entry = self.trail()
        triggers = self.env['ir.cron.trigger'].search_count([('cron_id', '=', self.env.ref(RETENTION_CRON).id)])
        self.call.with_user(self.manager)._liwan_anonymise()
        self.assertEqual((self.call.remote_number, self.call.partner_id.id), (False, False))
        self.assertTrue(self.call.anonymised_at)
        self.assertTrue(self.call.exists())
        self.assertEqual(self.trail(), entry)
        self.assertEqual(
            self.env['ir.cron.trigger'].search_count([('cron_id', '=', self.env.ref(RETENTION_CRON).id)]),
            triggers + 1,
        )
        # The audio is no longer served while it waits for its deletion.
        self.assertEqual(self.listen().status_code, 404)

    def test_only_a_user_who_may_change_calls_anonymises_one(self):
        with self.assertRaises(AccessError):
            self.call.with_user(self.phone_user)._liwan_anonymise()

    def test_the_run_deletes_the_recording_of_a_finished_anonymised_call_inside_retention(self):
        self.call.write({'state': 'ended', 'ended_at': fields.Datetime.now()})
        calls = self.env['liwan.telephony.call']
        ringing = calls.create({
            'linkedid': '1764300000.1', 'direction': 'in', 'state': 'ringing', 'recording_state': 'available',
        })
        unrecorded = calls.create({'linkedid': '1764300000.2', 'direction': 'in', 'state': 'missed'})
        (self.call | ringing | unrecorded)._liwan_anonymise()
        self.assertEqual(self.env['liwan.telephony.cron']._liwan_expire_recordings(), 1)
        path, body, timeout = self.sent[0]
        self.assertEqual((path, timeout), (DELETE_RECORDINGS_PATH, AGENT_TIMEOUT_SECONDS))
        self.assertEqual(body['linkedids'], [self.call.linkedid])
        # A call still up waits for its end, and a call that was never recorded is never called expired.
        self.assertEqual(
            (self.call.recording_state, ringing.recording_state, unrecorded.recording_state),
            ('expired', 'available', 'none'),
        )

    def test_an_anonymised_call_whose_end_was_lost_is_asked_about_after_the_grace_period(self):
        calls = self.env['liwan.telephony.call']
        recorded = calls.create({'linkedid': '1764300001.1', 'direction': 'in', 'state': 'answered'})
        unrecorded = calls.create({'linkedid': '1764300001.2', 'direction': 'in', 'state': 'ringing'})
        ringing = calls.create({'linkedid': '1764300001.3', 'direction': 'in', 'state': 'ringing'})
        (recorded | unrecorded | ringing)._liwan_anonymise()
        # Odoo strips the log-access columns from create and write values: the rows are aged in SQL.
        self.env.cr.execute(
            'UPDATE liwan_telephony_call SET create_date = %s WHERE id IN %s',
            (fields.Datetime.now() - LOST_END_GRACE - timedelta(hours=1), (recorded.id, unrecorded.id)),
        )
        calls.invalidate_model()

        def answer(method, url, payload, headers, timeout):
            body = json.loads(payload)
            if url.endswith(SWEEP_RECORDINGS_PATH):
                return {'deleted': []}
            self.sent.append(sorted(body['linkedids']))
            return {'deleted': [recorded.linkedid], 'missing': [unrecorded.linkedid]}

        self.answer = answer
        self.assertEqual(self.env['liwan.telephony.cron']._liwan_expire_recordings(), 1)
        self.assertEqual(self.sent, [[recorded.linkedid, unrecorded.linkedid]])
        self.assertEqual(
            (recorded.recording_state, unrecorded.recording_state, ringing.recording_state),
            ('expired', 'none', 'none'),
        )

    def test_the_agent_request_follows_no_redirect(self):
        seen = []

        class Redirect(BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append(self.path)
                self.send_response(302)
                self.send_header('Location', '/elsewhere')
                self.end_headers()

            def log_message(self, *args):
                pass

        server = HTTPServer(('127.0.0.1', 0), Redirect)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        # The seam itself, not the stand-in of this class.
        with self.assertRaises(urllib.error.HTTPError) as refused:
            self.real_send(
                self.env['liwan.telephony.agent'],
                'GET', f'http://127.0.0.1:{server.server_port}/recordings/usage', b'', {}, AGENT_TIMEOUT_SECONDS,
            )
        self.assertEqual(refused.exception.code, 302)
        self.assertEqual(seen, ['/recordings/usage'])


@tagged('post_install', '-at_install', 'liwan')
class TestAnonymisedCallEvents(LiwanTelephonyEventsCase):

    def test_a_late_event_gives_an_anonymised_call_no_number_and_notes_its_recording_for_deletion(self):
        self.call._liwan_anonymise()
        response = self.post_event(self.make_envelope(
            'late-1', linkedid=self.call.linkedid, state='ended', recording='ready',
        ))
        self.assertEqual(response.status_code, 200, response.text)
        self.call.invalidate_recordset()
        self.assertEqual(
            (self.call.remote_number, self.call.partner_id.id, self.call.recording_state), (False, False, 'available'),
        )
