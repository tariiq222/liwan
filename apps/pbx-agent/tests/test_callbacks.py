"""Callback consent, signed call continuity and durable at-most-once reservations."""
from __future__ import annotations

import base64
import io
import tempfile
import threading
import unittest
import wave
from dataclasses import replace
from pathlib import Path

from fakes import FakeCellStore, FakeEsl, make_settings, make_tenant, queue_row

from pbx_agent.cell_db import LineRouteRow, LineRow
from pbx_agent.odoo_routes import QueueSyncRequest

SOURCE = "5f0c7a1e-0000-4000-8000-000000000001"
MEMBER = "5f0c7a1e-0000-4000-8000-000000000002"
AGENT = "5f0c7a1e-0000-4000-8000-000000000003"


def audio():
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(8000)
        wav.writeframes(b"\0\0" * 800)
    return {"id": 7, "content_base64": base64.b64encode(output.getvalue()).decode()}


class CallbackProjectionTest(unittest.TestCase):
    def body(self):
        return dict(database="liwan_acme", company_id=1, name="Support", number="7001", strategy="ring_all",
                    max_wait_seconds=180, no_answer_retries=0, max_waiting_callers=0, hold_music="default",
                    position_announcement=False, position_announcement_seconds=30, recording="policy",
                    no_answer={"type": "hangup", "target": None}, members=[], active=True)

    def test_disabled_default_and_enabled_projection_requires_company_prompt_and_delay(self):
        row = QueueSyncRequest.model_validate(self.body())
        self.assertFalse(row.callback_enabled)
        self.assertEqual(row.callback_delay_seconds, 30)
        valid = {**self.body(), "callback_enabled": True, "callback_revision": 1, "callback_expires_at": 1700000300,
                 "callback_delay_seconds": 30, "callback_prompt": audio()}
        self.assertTrue(QueueSyncRequest.model_validate(valid).callback_enabled)
        for changes in ({"company_id": None}, {"callback_prompt": None}, {"callback_delay_seconds": 180},
                        {"callback_enabled": 1}, {"callback_prompt": {"id": 7, "content_base64": "invalid"}}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                QueueSyncRequest.model_validate({**valid, **changes})


class CallbackRuntimeTest(unittest.TestCase):
    def setUp(self):
        from pbx_agent.callbacks import CallbackLedger, Callbacks, origin_token
        from pbx_agent.esl import EslClient
        from pbx_agent.ivr import IvrPrompt, IvrPromptRef, PromptMedia
        from pbx_agent.queue import EventQueue
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.now = 1700000000
        self.tenant = make_tenant("acme")
        self.settings = make_settings(Path(self.temp.name), tenants=[self.tenant])
        self.store = FakeCellStore()
        self.queue = EventQueue(self.settings.queue_path)
        self.addCleanup(self.queue.close)
        self.esl = FakeEsl()
        self.esl.answers["callcenter_config queue list members q4@acme.example.test"] = (
            "queue|session_uuid|state\nq4@acme.example.test|" + SOURCE + "|Waiting\n+OK")
        self.ledger = CallbackLedger(Path(self.temp.name) / "callbacks.sqlite3")
        self.addCleanup(self.ledger.close)
        self.callbacks = Callbacks(self.settings, self.store, EslClient(self.esl), self.queue,
                                   ledger=self.ledger, clock=lambda: self.now)
        self.line = LineRow("acme", 2, "sip", "a", "credentials", "trunk.example.test", 5060,
                            "u", "p", "", "+966112345678", 2, True, True,
                            (LineRouteRow("+966112345678", "queue", "4"),), 1)
        self.store.lines[("acme", 2)] = self.line
        prompt = IvrPrompt.model_validate(audio())
        self.config = replace(queue_row("acme"), company_id=1, callback_enabled=True, callback_revision=1,
                              callback_expires_at=self.now + 300, callback_delay_seconds=30,
                              callback_prompt=IvrPromptRef(id=prompt.id, filename=prompt.filename, duration_ms=prompt.duration_ms))
        self.store.upsert_queue(self.config)
        PromptMedia(self.settings.callback_media_dir).stage_tenant("acme", prompts=(prompt,))
        self.origin = origin_token(self.tenant, call_id=SOURCE, company_id=1, line_id=2,
                                   caller="+966501234567", now=self.now)

    def event(self, action, *, caller=SOURCE, **extra):
        return {"Event-Name": "CUSTOM", "Event-Subclass": "callcenter::info", "CC-Action": action,
                "CC-Queue": "q4@acme.example.test", "CC-Member-Session-UUID": caller,
                "CC-Agent": "1001@acme.example.test", "CC-Agent-UUID": AGENT,
                "variable_liwan_callback_origin": self.origin, **extra}

    def offer(self):
        self.callbacks.handle_event(self.event("member-queue-start"))
        self.now += 29
        self.callbacks.tick()
        self.assertFalse(any("uuid_broadcast" in cmd for cmd in self.esl.commands))
        self.now += 1
        self.callbacks.tick()
        row = self.ledger.get("acme", SOURCE)
        self.assertEqual(row.state, "offered")
        from pbx_agent.callbacks import CALLBACK_OFFER
        xml = self.callbacks.render(self.tenant, {"Caller-Destination-Number": CALLBACK_OFFER, "Unique-ID": SOURCE,
                                    "variable_liwan_callback_offer_token": self.callbacks.token(self.tenant, row, "offer")})
        self.assertIn("cc_exit_keys=1", xml)
        self.assertIn('application="playback"', xml)
        return row

    def consent(self):
        from pbx_agent.callbacks import CALLBACK_RETURN
        row = self.offer()
        xml = self.callbacks.render(self.tenant, {"Caller-Destination-Number": CALLBACK_RETURN, "Unique-ID": SOURCE,
                                    "variable_cc_exit_key": "1", "variable_liwan_queue_id": "4",
                                    "variable_liwan_callback_token": self.callbacks.token(self.tenant, row, "consent")})
        self.assertIn('application="park"', xml)
        return self.ledger.get("acme", SOURCE)

    def reserve(self):
        from pbx_agent.callbacks import CALLBACK_MEMBER
        row = self.consent()
        xml = self.callbacks.render(self.tenant, {"Caller-Destination-Number": CALLBACK_MEMBER, "Unique-ID": MEMBER,
                                    "Channel-Name": "loopback/liwan_callback_member-b",
                                    "variable_other_loopback_leg_uuid": row.anchor_uuid,
                                    "variable_liwan_callback_id": SOURCE,
                                    "variable_liwan_callback_token": self.callbacks.token(self.tenant, row, "member")})
        self.assertIn('application="callcenter"', xml)
        self.assertIn("cc_base_score=30", xml)
        self.assertFalse(any(cmd.startswith("uuid_kill " + SOURCE) for cmd in self.esl.commands))
        self.esl.answers["callcenter_config queue list members q4@acme.example.test"] = (
            "queue|session_uuid|state\nq4@acme.example.test|" + MEMBER + "|Waiting\n+OK")
        self.callbacks.handle_event(self.event("member-queue-start", caller=MEMBER,
                                             variable_liwan_callback_id=SOURCE))
        self.assertEqual(self.ledger.get("acme", SOURCE).state, "waiting")
        self.assertTrue(any(cmd.startswith("uuid_kill " + SOURCE) for cmd in self.esl.commands))
        return self.ledger.get("acme", SOURCE)

    def test_consent_keeps_caller_until_virtual_queue_member_confirmed(self):
        row = self.reserve()
        self.assertEqual(row.caller, "+966501234567")
        commands = [cmd for cmd in self.esl.commands if "originate " in cmd]
        self.assertEqual(len(commands), 1)
        self.assertIn("loopback_bowout=false", commands[0])
        self.assertNotIn("sofia/gateway", commands[0])

    def test_human_bridge_is_required_and_replayed_event_does_not_dial_twice(self):
        from pbx_agent.callbacks import CALLBACK_DIAL
        row = self.reserve()
        self.callbacks.handle_event(self.event("bridge-agent-start", caller=MEMBER))
        self.assertEqual(self.ledger.get("acme", SOURCE).state, "waiting")
        event = {"Event-Name": "CHANNEL_BRIDGE", "Unique-ID": MEMBER,
                 "Bridge-A-Unique-ID": MEMBER, "Bridge-B-Unique-ID": AGENT}
        for _ in range(3):
            self.callbacks.handle_event(event)
        row = self.ledger.get("acme", SOURCE)
        self.assertEqual(row.state, "dialing")
        commands = [cmd for cmd in self.esl.commands if cmd.startswith("uuid_transfer " + row.anchor_uuid)]
        self.assertEqual(len(commands), 1)
        xml = self.callbacks.render(self.tenant, {"Caller-Destination-Number": CALLBACK_DIAL, "Unique-ID": row.anchor_uuid,
                                    "variable_liwan_callback_id": SOURCE,
                                    "variable_liwan_callback_token": self.callbacks.token(self.tenant, row, "delivery")})
        self.assertIn("sofia/gateway/t_acme_line_2/+966501234567", xml)
        self.assertIn("hash liwan_co_calls acme", xml)
        self.assertIn("hash liwan_line_calls acme_2", xml)
        self.assertIn("liwan_co_rate", xml)
        replay = self.callbacks.render(self.tenant, {"Caller-Destination-Number": CALLBACK_DIAL, "Unique-ID": row.anchor_uuid,
                                       "variable_liwan_callback_id": SOURCE,
                                       "variable_liwan_callback_token": self.callbacks.token(self.tenant, row, "delivery")})
        self.assertNotIn("sofia/gateway", replay)

    def test_concurrent_consent_originates_one_reservation(self):
        from pbx_agent.callbacks import CALLBACK_RETURN
        row = self.offer()
        params = {"Caller-Destination-Number": CALLBACK_RETURN, "Unique-ID": SOURCE, "variable_cc_exit_key": "1",
                  "variable_liwan_queue_id": "4", "variable_liwan_callback_token": self.callbacks.token(self.tenant, row, "consent")}
        threads = [threading.Thread(target=self.callbacks.render, args=(self.tenant, params)) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(len([cmd for cmd in self.esl.commands if "originate " in cmd]), 1)

    def test_unconfirmed_reservation_rejoins_original_with_priority(self):
        self.consent()
        self.now += 11
        self.callbacks.tick()
        self.assertEqual(self.ledger.get("acme", SOURCE).state, "failed")
        self.assertTrue(any(cmd.startswith("uuid_transfer " + SOURCE) for cmd in self.esl.commands))
        self.assertFalse(any(cmd.startswith("uuid_kill " + SOURCE) for cmd in self.esl.commands))

    def test_ineligible_original_and_cross_company_lines_never_get_offer(self):
        from pbx_agent.callbacks import origin_token
        for number in ("anonymous", "+966700123456", "+966112345678", "+12025550100", "911"):
            self.origin = origin_token(self.tenant, call_id=SOURCE, company_id=1, line_id=2, caller=number, now=self.now)
            self.callbacks.handle_event(self.event("member-queue-start"))
            self.now += 31
            self.callbacks.tick()
            self.assertFalse(any("uuid_broadcast" in cmd for cmd in self.esl.commands))
        self.origin = origin_token(self.tenant, call_id=SOURCE, company_id=1, line_id=2, caller="+966501234567", now=self.now)
        self.store.lines[("acme", 2)] = replace(self.line, company_id=2)
        self.callbacks.handle_event(self.event("member-queue-start"))
        self.now += 31
        self.callbacks.tick()
        self.assertIsNone(self.ledger.get("acme", SOURCE))

    def test_disable_expiry_and_tenant_purge_cancel_without_outbound(self):
        row = self.reserve()
        self.store.upsert_queue(replace(self.config, callback_enabled=False, callback_prompt=None, callback_revision=2))
        self.callbacks.tick()
        self.assertEqual(self.ledger.get("acme", SOURCE).state, "cancelled")
        self.assertTrue(any(cmd.startswith("uuid_kill " + row.anchor_uuid) for cmd in self.esl.commands))
        self.queue.purge_tenant("acme")
        self.callbacks.purge_tenant("acme")
        self.assertIsNone(self.ledger.get("acme", SOURCE))
        self.assertFalse(any("sofia/gateway" in cmd for cmd in self.esl.commands))

    def test_restart_does_not_reoriginate_reservation(self):
        from pbx_agent.callbacks import Callbacks
        from pbx_agent.esl import EslClient
        row = self.reserve()
        restarted = Callbacks(self.settings, self.store, EslClient(self.esl), self.queue,
                              ledger=self.ledger, clock=lambda: self.now)
        restarted.tick()
        self.assertEqual(self.ledger.get("acme", SOURCE).anchor_uuid, row.anchor_uuid)
        self.assertEqual(len([cmd for cmd in self.esl.commands if "originate " in cmd]), 1)

    def test_xml_authenticated_ingress_mints_call_bound_proof_in_both_modes(self):
        from pbx_agent.xml_curl import render_xml_curl
        for mode in ("a", "b"):
            with self.subTest(mode=mode):
                self.store.lines[("acme", 2)] = replace(self.line, mode=mode)
                self.store.inbound_routes[("acme", "+966112345678")] = (2, "queue", "4")
                params = {"section": "dialplan", "Unique-ID": SOURCE, "Caller-Caller-ID-Number": "+966501234567",
                          "Caller-Destination-Number": "+966112345678", "variable_domain_name": self.tenant.domain}
                if mode == "a":
                    params.update({"Caller-Context": "public", "variable_sip_gateway_name": "t_acme_line_2"})
                else:
                    params.update({"Caller-Context": self.tenant.context, "variable_liwan_mode_b_line_id": "2"})
                xml = render_xml_curl(params, settings=self.settings, store=self.store, clock=lambda: self.now)
                self.assertIn("liwan_callback_origin=", xml)
                hidden = render_xml_curl({**params, "Caller-Privacy-Hide-Number": "true"},
                                         settings=self.settings, store=self.store, clock=lambda: self.now)
                self.assertNotIn("liwan_callback_origin=", hidden)

    def test_synthetic_members_never_create_answered_call_or_recording_history(self):
        from pbx_agent.events import cdr_call_event, esl_call_event
        event = {"Event-Name": "CHANNEL_ANSWER", "Unique-ID": MEMBER,
                 "variable_liwan_callback_internal": "true", "variable_cc_member_session_uuid": SOURCE}
        self.assertIsNone(esl_call_event(event, database=self.tenant.database, now=self.now))
        cdr = {"variables": {"uuid": MEMBER, "liwan_callback_internal": "true"}}
        self.assertIsNone(cdr_call_event(cdr, database=self.tenant.database, now=self.now))

    def test_private_return_continuation_is_wired_through_xml_only_with_signed_token(self):
        from pbx_agent.callbacks import CALLBACK_RETURN
        from pbx_agent.xml_curl import render_xml_curl
        row = self.offer()
        params = {"section": "dialplan", "Caller-Context": self.tenant.context,
                  "variable_domain_name": self.tenant.domain, "Caller-Destination-Number": CALLBACK_RETURN,
                  "Unique-ID": SOURCE, "variable_cc_exit_key": "1", "variable_liwan_queue_id": "4",
                  "variable_liwan_callback_token": self.callbacks.token(self.tenant, row, "consent")}
        xml = render_xml_curl(params, settings=self.settings, store=self.store, callbacks=self.callbacks, clock=lambda: self.now)
        self.assertIn('application="park"', xml)
        foreign = make_tenant("beta")
        self.assertNotIn('application="park"', self.callbacks.render(foreign, params))

    def test_member_start_event_alone_does_not_drop_original_before_native_insertion(self):
        from pbx_agent.callbacks import CALLBACK_MEMBER
        row = self.consent()
        self.callbacks.render(self.tenant, {"Caller-Destination-Number": CALLBACK_MEMBER, "Unique-ID": MEMBER,
                              "Channel-Name": "loopback/liwan_callback_member-b",
                              "variable_other_loopback_leg_uuid": row.anchor_uuid,
                              "variable_liwan_callback_id": SOURCE,
                              "variable_liwan_callback_token": self.callbacks.token(self.tenant, row, "member")})
        self.callbacks.handle_event(self.event("member-queue-start", caller=MEMBER))
        self.assertEqual(self.ledger.get("acme", SOURCE).state, "reserving")
        self.assertFalse(any(cmd.startswith("uuid_kill " + SOURCE) for cmd in self.esl.commands))
        self.esl.answers["callcenter_config queue list members q4@acme.example.test"] = (
            "queue|session_uuid|state\nq4@acme.example.test|" + MEMBER + "|Waiting\n+OK")
        self.callbacks.tick()
        self.assertEqual(self.ledger.get("acme", SOURCE).state, "waiting")

    def test_policy_withdrawal_during_reservation_returns_original_caller(self):
        self.consent()
        self.store.upsert_queue(replace(self.config, callback_enabled=False, callback_prompt=None, callback_revision=2))
        self.callbacks.tick()
        self.assertEqual(self.ledger.get("acme", SOURCE).state, "cancelled")
        self.assertTrue(any(cmd.startswith("uuid_transfer " + SOURCE) for cmd in self.esl.commands))

    def test_loopback_delivery_uses_supported_trunk_codecs_instead_of_internal_l16(self):
        from pbx_agent.callbacks import CALLBACK_DIAL
        row = self.reserve()
        self.callbacks.handle_event(self.event("bridge-agent-start", caller=MEMBER))
        self.callbacks.handle_event({"Event-Name": "CHANNEL_BRIDGE", "Unique-ID": MEMBER,
                                     "Bridge-A-Unique-ID": MEMBER, "Bridge-B-Unique-ID": AGENT})
        row = self.ledger.get("acme", SOURCE)
        xml = self.callbacks.render(self.tenant, {"Caller-Destination-Number": CALLBACK_DIAL, "Unique-ID": row.anchor_uuid,
                                    "variable_liwan_callback_id": SOURCE,
                                    "variable_liwan_callback_token": self.callbacks.token(self.tenant, row, "delivery")})
        self.assertIn("{absolute_codec_string=PCMU}sofia/gateway/t_acme_line_2/+966501234567", xml)

    def test_answered_callback_is_not_cut_off_by_original_queue_wait_deadline(self):
        from pbx_agent.callbacks import CALLBACK_DIAL
        row = self.reserve()
        self.callbacks.handle_event(self.event("bridge-agent-start", caller=MEMBER))
        self.callbacks.handle_event({"Event-Name": "CHANNEL_BRIDGE", "Unique-ID": MEMBER,
                                     "Bridge-A-Unique-ID": MEMBER, "Bridge-B-Unique-ID": AGENT})
        row = self.ledger.get("acme", SOURCE)
        self.callbacks.render(self.tenant, {"Caller-Destination-Number": CALLBACK_DIAL, "Unique-ID": row.anchor_uuid,
                              "variable_liwan_callback_id": SOURCE,
                              "variable_liwan_callback_token": self.callbacks.token(self.tenant, row, "delivery")})
        self.callbacks.handle_event({"Event-Name": "CHANNEL_BRIDGE", "Unique-ID": row.anchor_uuid,
                                     "Bridge-A-Unique-ID": row.anchor_uuid,
                                     "Bridge-B-Unique-ID": "5f0c7a1e-0000-4000-8000-000000000004"})
        self.assertEqual(self.ledger.get("acme", SOURCE).state, "connected")
        self.now = row.expires_at + 1
        self.callbacks.tick()
        self.assertEqual(self.ledger.get("acme", SOURCE).state, "connected")
        self.assertIn("sched_del liwan_callback_" + SOURCE, self.esl.commands)

    def test_cell_database_outage_cannot_use_cached_callback_authorization(self):
        self.store.fail_on.add("get_callback_policy")
        self.callbacks.handle_event(self.event("member-queue-start"))
        self.now += 31
        self.callbacks.tick()
        self.assertIsNone(self.ledger.get("acme", SOURCE))

    def test_expired_signed_lease_cancels_pending_callback_without_dialing(self):
        row = self.reserve()
        self.store.upsert_queue(replace(self.config, max_wait_seconds=600, callback_expires_at=self.now + 20, callback_revision=2))
        self.now += 21
        self.callbacks.tick()
        self.assertEqual(self.ledger.get("acme", SOURCE).state, "cancelled")
        self.assertFalse(any("sofia/gateway" in cmd for cmd in self.esl.commands))
        self.assertTrue(any(cmd.startswith("uuid_kill " + row.anchor_uuid) for cmd in self.esl.commands))

    def test_failed_esl_cleanup_is_persisted_and_retried_after_restart(self):
        from pbx_agent.callbacks import Callbacks
        from pbx_agent.esl import EslClient, EslError
        row = self.reserve()
        self.store.upsert_queue(replace(self.config, callback_enabled=False, callback_prompt=None, callback_revision=2))
        self.esl.answers["uuid_kill " + row.anchor_uuid + " NORMAL_CLEARING"] = EslError("unreachable")
        self.callbacks.tick()
        self.assertTrue(self.ledger.get("acme", SOURCE).cleanup_pending)
        del self.esl.answers["uuid_kill " + row.anchor_uuid + " NORMAL_CLEARING"]
        restarted = Callbacks(self.settings, self.store, EslClient(self.esl), self.queue,
                              ledger=self.ledger, clock=lambda: self.now)
        restarted.tick()
        self.assertFalse(self.ledger.get("acme", SOURCE).cleanup_pending)
        self.assertEqual(self.ledger.get("acme", SOURCE).state, "cancelled")

    def test_answered_or_departed_original_is_never_offered_callback(self):
        for outcome in ("pickup", "leave", "hangup", "bridge"):
            with self.subTest(outcome=outcome):
                self.ledger.purge("acme")
                self.esl.commands.clear()
                self.callbacks.handle_event(self.event("member-queue-start"))
                if outcome == "pickup":
                    self.callbacks.handle_event(self.event("bridge-agent-start"))
                elif outcome == "leave":
                    self.callbacks.handle_event(self.event("member-queue-end", **{"CC-Cause": "Cancel", "CC-Cancel-Reason": "TIMEOUT"}))
                elif outcome == "hangup":
                    self.callbacks.handle_event({"Event-Name": "CHANNEL_HANGUP_COMPLETE", "Unique-ID": SOURCE})
                else:
                    self.callbacks.handle_event({"Event-Name": "CHANNEL_BRIDGE", "Unique-ID": SOURCE,
                                                 "Bridge-A-Unique-ID": SOURCE, "Bridge-B-Unique-ID": AGENT})
                self.now += 31
                self.callbacks.tick()
                self.assertEqual(self.ledger.get("acme", SOURCE).state, "cancelled")
                self.assertFalse(any(cmd.startswith("uuid_broadcast") for cmd in self.esl.commands))

    def test_native_member_answered_without_event_prevents_offer(self):
        self.callbacks.handle_event(self.event("member-queue-start"))
        self.esl.answers["callcenter_config queue list members q4@acme.example.test"] = (
            "queue|session_uuid|state\nq4@acme.example.test|" + SOURCE + "|Answered\n+OK")
        self.now += 31
        self.callbacks.tick()
        self.assertEqual(self.ledger.get("acme", SOURCE).state, "cancelled")
        self.assertFalse(any(cmd.startswith("uuid_broadcast") for cmd in self.esl.commands))

    def test_key_exit_preserves_consent_but_pickup_after_offer_clears_keys(self):
        row = self.offer()
        self.callbacks.handle_event(self.event("member-queue-end", **{
            "CC-Cause": "Cancel", "CC-Cancel-Reason": "EXIT_WITH_KEY", "variable_cc_exit_key": "1"}))
        self.assertEqual(self.ledger.get("acme", SOURCE).state, "offered")
        self.callbacks.handle_event(self.event("bridge-agent-start"))
        self.assertEqual(self.ledger.get("acme", SOURCE).state, "cancelled")
        self.assertIn("uuid_setvar " + SOURCE + " cc_exit_keys", self.esl.commands)
        self.assertIn("uuid_setvar " + SOURCE + " liwan_callback_token", self.esl.commands)
        self.assertNotEqual(row.state, self.ledger.get("acme", SOURCE).state)

    def test_queued_offer_becomes_noop_when_human_bridge_wins_race(self):
        from pbx_agent.callbacks import CALLBACK_OFFER
        row = self.offer()
        xml = self.callbacks.render(self.tenant, {
            "Caller-Destination-Number": CALLBACK_OFFER, "Unique-ID": SOURCE,
            "variable_liwan_callback_offer_token": self.callbacks.token(self.tenant, row, "offer"),
            "variable_cc_agent_found": "true"})
        self.assertNotIn('application="playback"', xml)
        self.assertNotIn("cc_exit_keys=1", xml)

    def test_rejoin_wait_deadline_is_cancelled_on_pickup_and_keeps_noanswer_route(self):
        self.consent()
        self.now += 11
        self.callbacks.tick()
        row = self.ledger.get("acme", SOURCE)
        xml = self.callbacks._rejoin_xml(self.tenant, row, now=self.now)
        self.assertNotIn('application="sched_hangup"', xml)
        self.assertIn("cc_base_score=0", xml)
        self.assertIn("liwan_noanswer_4 XML tenant_acme", xml)
        self.callbacks.handle_event(self.event("bridge-agent-start"))
        self.assertIn("sched_del liwan_callback_source_" + SOURCE, self.esl.commands)

    def test_offer_execute_extension_uses_hunt_destination_and_context(self):
        from pbx_agent.callbacks import CALLBACK_OFFER
        from pbx_agent.xml_curl import render_xml_curl
        row = self.offer()
        xml = render_xml_curl({"section": "dialplan", "Unique-ID": SOURCE,
                              "Caller-Destination-Number": "+966112345678", "Caller-Context": "public",
                              "Hunt-Destination-Number": CALLBACK_OFFER, "Hunt-Context": self.tenant.context,
                              "variable_domain_name": self.tenant.domain,
                              "variable_liwan_callback_offer_token": self.callbacks.token(self.tenant, row, "offer")},
                             settings=self.settings, store=self.store, callbacks=self.callbacks, clock=lambda: self.now)
        self.assertIn('application="playback"', xml)
        self.assertIn("cc_exit_keys=1", xml)
        self.assertNotIn('application="callcenter"', xml)

    def test_rejoin_deadline_rechecks_waiting_before_noanswer_transfer(self):
        from pbx_agent.callbacks import CALLBACK_TIMEOUT
        row = self.consent()
        self.now += 11
        self.callbacks.tick()
        row = self.ledger.get("acme", SOURCE)
        self.now = row.expires_at
        params = {"Caller-Destination-Number": CALLBACK_TIMEOUT, "Unique-ID": SOURCE,
                  "variable_liwan_callback_timeout_token": self.callbacks.token(self.tenant, row, "timeout")}
        xml = self.callbacks.render(self.tenant, params)
        self.assertIn("liwan_noanswer_4 XML tenant_acme", xml)
        self.assertNotIn('application="hangup"', xml)
        self.esl.answers["callcenter_config queue list members q4@acme.example.test"] = (
            "queue|session_uuid|state\nq4@acme.example.test|" + SOURCE + "|Answered\n+OK")
        raced = self.callbacks.render(self.tenant, params)
        self.assertNotIn('application="transfer"', raced)
        self.assertNotIn('application="hangup"', raced)

    def test_ordinary_outgoing_and_queue_fallback_use_their_own_company_default(self):
        from pbx_agent.xml_curl import render_xml_curl
        self.store.lines[("acme",1)] = replace(self.line,line_id=1,company_id=2)
        self.store.upsert_extension_session("acme",extension="1001",company_id=1,auth_id="normal",auth_username="1001-auth",
                                            password="fixture-secret",expires_at=self.now+120)
        base = {"section":"dialplan", "Unique-ID": SOURCE, "Caller-Context":self.tenant.context,
                "variable_domain_name":self.tenant.domain, "variable_effective_caller_id_number":"1001",
                "variable_sip_auth_username":"1001-auth"}
        xml = render_xml_curl({**base,"Caller-Destination-Number":"+966501234567"},
                              settings=self.settings,store=self.store,clock=lambda:self.now)
        self.assertIn("sofia/gateway/t_acme_line_2/+966501234567",xml)
        self.store.upsert_queue(replace(self.config,no_answer_type="external",no_answer_target="+966501234567",callback_revision=2))
        fallback = render_xml_curl({**base,"Caller-Destination-Number":"liwan_noanswer_4","variable_liwan_queue_id":"4"},
                                   settings=self.settings,store=self.store,clock=lambda:self.now)
        self.assertIn("sofia/gateway/t_acme_line_2/+966501234567",fallback)
        self.store.lines[("acme",2)] = replace(self.line,is_default_outbound=False)
        refused = render_xml_curl({**base,"Caller-Destination-Number":"+966501234567"},
                                  settings=self.settings,store=self.store,clock=lambda:self.now)
        self.assertNotIn("sofia/gateway",refused)

    def test_offer_restarts_outer_hold_media_after_playing_so_new_exit_key_is_sampled(self):
        from pbx_agent.callbacks import CALLBACK_OFFER
        row = self.offer()
        xml = self.callbacks.render(self.tenant, {"Caller-Destination-Number": CALLBACK_OFFER,"Unique-ID":SOURCE,
                                    "variable_liwan_callback_offer_token":self.callbacks.token(self.tenant,row,"offer")})
        self.assertIn("${uuid_break(${uuid})}",xml)
        self.assertLess(xml.index('application="playback"'),xml.index("${uuid_break(${uuid})}"))

    def test_authenticated_session_identity_wins_over_spoofed_client_caller_id(self):
        from pbx_agent.sessions import SessionManager
        from pbx_agent.xml_curl import render_xml_curl
        sessions = SessionManager(self.settings,self.store,clock=lambda:self.now)
        self.addCleanup(sessions.close)
        issued = sessions.issue(self.tenant,"1001",company_id=1,now=self.now)
        self.store.lines[("acme",1)] = replace(self.line,line_id=1,company_id=2)
        self.store.extension_companies[("acme","2002")] = 2
        params = {"section":"dialplan", "Caller-Context":self.tenant.context,
                  "Caller-Destination-Number":"+966501234567", "variable_domain_name":self.tenant.domain,
                  "variable_sip_auth_username":issued.auth_username,"variable_user_name":issued.auth_username,
                  "variable_effective_caller_id_number":"2002","Caller-Caller-ID-Number":"2002"}
        xml = render_xml_curl(params,settings=self.settings,store=self.store,clock=lambda:self.now)
        self.assertIn("sofia/gateway/t_acme_line_2/+966501234567",xml)
        self.assertNotIn("t_acme_line_1",xml)


class CallbackRoutesTest(unittest.TestCase):
    def setUp(self):
        import test_odoo_routes
        test_odoo_routes.OdooRoutesTest.setUp(self)

    def enabled_body(self, revision=1, expiry=None):
        from fakes import queue_payload
        return queue_payload(company_id=1, callback_enabled=True, callback_revision=revision,
                             callback_expires_at=int(self.now) + 300 if expiry is None else expiry,
                             callback_delay_seconds=30, callback_prompt=audio())

    def test_lease_renewal_never_reloads_native_queue_or_changes_waiting_place(self):
        from test_odoo_routes import signed_request
        self.assertEqual(signed_request(self.client, "PUT", "/queues/4", payload=self.enabled_body()).status_code, 200)
        self.esl.commands.clear()
        self.now += 60
        self.assertEqual(signed_request(self.client, "PUT", "/queues/4", payload=self.enabled_body(revision=2)).status_code, 200)
        self.assertFalse(any(cmd.startswith("callcenter_config") for cmd in self.esl.commands))

    def test_expired_future_or_same_revision_renewal_is_rejected(self):
        from test_odoo_routes import signed_request
        for expiry in (int(self.now), int(self.now) - 1, int(self.now) + 301):
            with self.subTest(expiry=expiry):
                self.assertEqual(signed_request(self.client, "PUT", "/queues/4", payload=self.enabled_body(expiry=expiry)).status_code, 422)
        first = self.enabled_body(expiry=int(self.now) + 240)
        self.assertEqual(signed_request(self.client, "PUT", "/queues/4", payload=first).status_code, 200)
        self.assertEqual(signed_request(self.client, "PUT", "/queues/4", payload=first).status_code, 200)
        self.assertEqual(signed_request(self.client, "PUT", "/queues/4", payload=self.enabled_body()).status_code, 409)
        self.assertEqual(self.store.get_queue("acme", queue_id=4).callback_expires_at, int(self.now) + 240)
