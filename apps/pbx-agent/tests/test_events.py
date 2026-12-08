from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pbx_agent.events import (  # noqa: E402
    cdr_call_event,
    esl_call_event,
    parse_esl_time,
    recording_ready_event,
)


class EslMappingTest(unittest.TestCase):
    def test_channel_create_starts_ringing_call(self) -> None:
        event = {
            "Event-Name": "CHANNEL_CREATE",
            "Unique-ID": "chan-uuid-1",
            "Channel-Call-UUID": "call-uuid-1",
            "Channel-Name": "sofia/internal/1001@acme.example.test",
            "Call-Direction": "outbound",
            "Caller-Context": "tenant_acme",
            "Caller-Caller-ID-Number": "1001",
            "Caller-Destination-Number": "+966501234567",
            "Event-Date-Timestamp": "1764051600123456",
        }
        payload = esl_call_event(event, database="liwan_acme", now=1764051600.0)
        self.assertIsNotNone(payload)
        self.assertEqual(payload["database"], "liwan_acme")
        self.assertEqual(payload["source"], "esl")
        self.assertFalse(payload["reconciled"])
        call = payload["call"]
        self.assertEqual(call["linkedid"], "call-uuid-1")
        self.assertEqual(call["uniqueid"], "chan-uuid-1")
        self.assertEqual(call["direction"], "out")
        self.assertEqual(call["state"], "ringing")
        self.assertEqual(call["started_at"], "2025-11-25T06:20:00.123456Z")
        self.assertIsNone(call["answered_at"])
        self.assertIsNone(call["ended_at"])

    def test_channel_answer_and_hangup_transitions(self) -> None:
        ans = esl_call_event(
            {
                "Event-Name": "CHANNEL_ANSWER",
                "Unique-ID": "chan-1",
                "Channel-Call-UUID": "call-1",
                "Call-Direction": "inbound",
                "Caller-Context": "public",
                "Caller-Caller-ID-Number": "+966500000000",
                "Caller-Destination-Number": "1001",
                "Event-Date-Timestamp": "1764051605000000",
            },
            database="liwan_acme",
            now=1764051605.0,
        )
        self.assertEqual(ans["call"]["state"], "answered")
        self.assertEqual(ans["call"]["direction"], "in")
        self.assertIsNotNone(ans["call"]["answered_at"])

        end = esl_call_event(
            {
                "Event-Name": "CHANNEL_HANGUP_COMPLETE",
                "Unique-ID": "chan-1",
                "Event-Date-Timestamp": "1764051650000000",
            },
            database="liwan_acme",
            now=1764051650.0,
        )
        self.assertEqual(end["call"]["state"], "ended")
        self.assertEqual(end["call"]["linkedid"], "chan-1")
        self.assertIsNotNone(end["call"]["ended_at"])

    def test_direction_uses_liwan_direction_and_never_raw_call_direction_inbound(self) -> None:
        # FreeSWITCH A-leg of an outbound browser call always has Call-Direction: inbound!
        outbound_a_leg = esl_call_event(
            {
                "Event-Name": "CHANNEL_CREATE",
                "Unique-ID": "u-out",
                "Channel-Call-UUID": "c-out",
                "Call-Direction": "inbound",
                "Caller-Context": "tenant_acme",
                "variable_liwan_direction": "out",
            },
            database="liwan_acme",
            now=1764051600.0,
        )
        self.assertEqual(outbound_a_leg["call"]["direction"], "out")

        # Early CHANNEL_CREATE before dialplan: Saudi local/toll-free/unified/premium/emergency/E.164 MUST be "out"
        for dest in ("0501234567", "0112345678", "920012345", "8001234567", "70012345", "925012345", "911", "+966501234567"):
            ev = esl_call_event(
                {
                    "Event-Name": "CHANNEL_CREATE",
                    "Unique-ID": f"u-{dest}",
                    "Channel-Call-UUID": f"c-{dest}",
                    "Call-Direction": "inbound",
                    "Caller-Context": "tenant_acme",
                    "Caller-Destination-Number": dest,
                },
                database="liwan_acme",
                now=1764051600.0,
            )
            self.assertEqual(ev["call"]["direction"], "out", f"expected 'out' for {dest}")

        early_internal = esl_call_event(
            {
                "Event-Name": "CHANNEL_CREATE",
                "Unique-ID": "u-early-int",
                "Channel-Call-UUID": "c-early-int",
                "Call-Direction": "inbound",
                "Caller-Context": "tenant_acme",
                "Caller-Destination-Number": "1001",
            },
            database="liwan_acme",
            now=1764051600.0,
        )
        self.assertEqual(early_internal["call"]["direction"], "internal")

        early_mode_b_in = esl_call_event(
            {
                "Event-Name": "CHANNEL_CREATE",
                "Unique-ID": "u-mb",
                "Channel-Call-UUID": "c-mb",
                "Call-Direction": "inbound",
                "Caller-Context": "tenant_acme",
                "variable_liwan_mode_b_line_id": "9",
                "Caller-Destination-Number": "+966112223333",
            },
            database="liwan_acme",
            now=1764051600.0,
        )
        self.assertEqual(early_mode_b_in["call"]["direction"], "in")

        internal_leg = esl_call_event(
            {
                "Event-Name": "CHANNEL_ANSWER",
                "Unique-ID": "u-int",
                "Channel-Call-UUID": "c-int",
                "Call-Direction": "inbound",
                "Caller-Context": "tenant_acme",
                "variable_liwan_direction": "internal",
            },
            database="liwan_acme",
            now=1764051605.0,
        )
        self.assertEqual(internal_leg["call"]["direction"], "internal")

        inbound_mode_b = esl_call_event(
            {
                "Event-Name": "CHANNEL_ANSWER",
                "Unique-ID": "u-in",
                "Channel-Call-UUID": "c-in",
                "Call-Direction": "inbound",
                "Caller-Context": "tenant_acme",
                "variable_liwan_direction": "in",
            },
            database="liwan_acme",
            now=1764051605.0,
        )
        self.assertEqual(inbound_mode_b["call"]["direction"], "in")

    def test_non_call_events_and_missing_uuid_are_ignored(self) -> None:
        self.assertIsNone(esl_call_event({"Event-Name": "HEARTBEAT", "Unique-ID": "u1"}, database="liwan_acme", now=1.0))
        self.assertIsNone(esl_call_event({"Event-Name": "CHANNEL_CREATE"}, database="liwan_acme", now=1.0))

    def test_parse_esl_time_handles_microseconds_seconds_and_zero(self) -> None:
        self.assertIsNone(parse_esl_time("0"))
        self.assertIsNone(parse_esl_time(0))
        self.assertEqual(parse_esl_time("1764051600"), "2025-11-25T06:20:00Z")
        self.assertEqual(parse_esl_time("1764051600500000"), "2025-11-25T06:20:00.500000Z")
        self.assertEqual(parse_esl_time("2026-11-25T09:00:00Z"), "2026-11-25T09:00:00Z")


class CdrMappingTest(unittest.TestCase):
    def test_cdr_event_rebuilds_completed_call_leg(self) -> None:
        cdr = {
            "variables": {
                "uuid": "leg-1",
                "call_uuid": "call-1",
                "direction": "inbound",
                "start_uepoch": "1764051600000000",
                "answer_uepoch": "1764051605000000",
                "end_uepoch": "1764051660000000",
            },
            "callflow": [
                {
                    "caller_profile": {
                        "context": "public",
                        "chan_name": "sofia/external/+966500000000@provider",
                        "caller_id_number": "+966500000000",
                        "destination_number": "+966112223333",
                    }
                }
            ],
        }
        payload = cdr_call_event(cdr, database="liwan_acme", now=1764051700.0)
        self.assertIsNotNone(payload)
        self.assertEqual(payload["source"], "cdr")
        self.assertTrue(payload["reconciled"])
        self.assertEqual(payload["call"]["state"], "ended")
        self.assertEqual(payload["call"]["direction"], "in")
        self.assertEqual(payload["call"]["linkedid"], "call-1")
        self.assertEqual(payload["call"]["uniqueid"], "leg-1")
        self.assertIsNotNone(payload["call"]["started_at"])
        self.assertIsNotNone(payload["call"]["answered_at"])
        self.assertIsNotNone(payload["call"]["ended_at"])

    def test_cdr_direction_respects_liwan_direction_and_browser_a_leg(self) -> None:
        cdr_out = {
            "variables": {"uuid": "l-1", "direction": "inbound", "liwan_direction": "out", "end_epoch": "1764051660"},
            "callflow": [{"caller_profile": {"context": "tenant_acme"}}],
        }
        self.assertEqual(cdr_call_event(cdr_out, database="liwan_acme", now=1764051700.0)["call"]["direction"], "out")

        cdr_int = {
            "variables": {"uuid": "l-2", "direction": "inbound", "liwan_direction": "internal", "end_epoch": "1764051660"},
            "callflow": [{"caller_profile": {"context": "tenant_acme"}}],
        }
        self.assertEqual(cdr_call_event(cdr_int, database="liwan_acme", now=1764051700.0)["call"]["direction"], "internal")

        cdr_fallback_out = {
            "variables": {"uuid": "l-3", "direction": "inbound", "end_epoch": "1764051660"},
            "callflow": [{"caller_profile": {"context": "tenant_acme"}}],
        }
        self.assertEqual(cdr_call_event(cdr_fallback_out, database="liwan_acme", now=1764051700.0)["call"]["direction"], "out")

    def test_recording_ready_event_preserves_call_and_sets_ready(self) -> None:
        ended = esl_call_event(
            {"Event-Name": "CHANNEL_HANGUP_COMPLETE", "Unique-ID": "u1", "Channel-Call-UUID": "c1"},
            database="liwan_acme",
            now=1764051650.0,
        )
        ready = recording_ready_event(ended, now=1764051652.0)
        self.assertEqual(ready["call"]["recording"], "ready")
        self.assertEqual(ready["call"]["linkedid"], "c1")
        self.assertNotIn("recording", ended["call"])


if __name__ == "__main__":
    unittest.main()
