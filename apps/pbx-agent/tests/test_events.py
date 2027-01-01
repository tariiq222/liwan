from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pbx_agent.events import (  # noqa: E402
    agent_break_event,
    cdr_call_event,
    esl_call_event,
    parse_esl_time,
    queue_offer_event,
    recording_ready_event,
)

CONTRACT = Path(__file__).resolve().parents[3] / "packages/contracts/src/telephony/event.ts"
CALLER = "caller-uuid"
QUEUE_FACTS = ("line_id", "queue_id", "wait_seconds", "queue_outcome")
JOINED = 1764051600


def caller_event(name: str = "CHANNEL_HANGUP_COMPLETE", **variables: str) -> dict[str, str]:
    """An ESL event of a caller's channel that entered queue 4 through line 7, 40 seconds before the event."""
    channel = {
        "liwan_direction": "in",
        "liwan_line_id": "7",
        "liwan_queue_id": "4",
        "liwan_queue_joined_epoch": str(JOINED),
        "liwan_queue_outcome": "abandoned",
        **variables,
    }
    return {
        "Event-Name": name,
        "Unique-ID": CALLER,
        "Channel-Call-UUID": "reassigned-by-the-bridge",
        "Caller-Context": "public",
        "Caller-Caller-ID-Number": "+966500000000",
        "Caller-Destination-Number": "+966112223333",
        "Event-Date-Timestamp": f"{JOINED + 40}000000",
        **{f"variable_{key}": value for key, value in channel.items()},
    }


def agent_leg_event(name: str) -> dict[str, str]:
    """An ESL event of the leg the queue offered to agent 1001."""
    return {
        "Event-Name": name,
        "Unique-ID": "offer-uuid",
        "Channel-Call-UUID": "offer-uuid",
        "Caller-Caller-ID-Number": "+966500000000",
        "Caller-Destination-Number": "1001",
        "Event-Date-Timestamp": f"{JOINED + 12}000000",
        "variable_cc_side": "agent",
        "variable_cc_agent": "1001@acme.example.test",
        "variable_cc_queue": "q4@acme.example.test",
        "variable_cc_member_session_uuid": CALLER,
    }


def caller_cdr(**variables: str) -> dict:
    channel = {
        "uuid": CALLER,
        "call_uuid": "reassigned-by-the-bridge",
        "liwan_direction": "in",
        "liwan_line_id": "7",
        "liwan_queue_id": "4",
        "liwan_queue_joined_epoch": str(JOINED),
        "liwan_queue_outcome": "abandoned",
        "start_epoch": str(JOINED),
        "answer_epoch": str(JOINED),
        "end_epoch": str(JOINED + 40),
        **variables,
    }
    return {
        "variables": channel,
        "callflow": [{"caller_profile": {"context": "public", "destination_number": "liwan_noanswer_4"}}],
    }


def esl(event: dict[str, str]) -> dict | None:
    return esl_call_event(event, database="liwan_acme", now=float(JOINED + 40))


def cdr(record: dict) -> dict | None:
    return cdr_call_event(record, database="liwan_acme", now=float(JOINED + 100))


def contract_fields(declaration: str, indent: int) -> dict[str, str]:
    """``{key: zod expression}`` of one object literal of the events contract."""
    body = CONTRACT.read_text(encoding="utf-8").split(declaration, 1)[1].split("{\n", 1)[1]
    body = re.split(rf"^ {{{indent - 2}}}\}}", body, maxsplit=1, flags=re.MULTILINE)[0]
    return dict(re.findall(rf"^ {{{indent}}}(\w+)(?:: (.+))?,$", body, flags=re.MULTILINE))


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


class QueueCallTest(unittest.TestCase):
    def assert_facts(self, call: dict, *expected: object) -> None:
        self.assertEqual(tuple(call[key] for key in QUEUE_FACTS), expected)

    def test_a_caller_who_hung_up_waiting_is_abandoned_and_waited_until_the_call_ended(self) -> None:
        for call in (esl(caller_event())["call"], cdr(caller_cdr())["call"]):
            self.assert_facts(call, 7, 4, 40, "abandoned")
            self.assertEqual(call["linkedid"], CALLER)
            self.assertIsNone(call["answered_at"])

    def test_leaving_the_queue_ends_the_wait_and_the_no_answer_destination_is_not_a_number(self) -> None:
        for outcome in ("timeout", "overflow"):
            variables = {"liwan_queue_outcome": outcome, "liwan_queue_left_epoch": str(JOINED + 25)}
            event = {**caller_event(**variables), "Caller-Destination-Number": "liwan_noanswer_4"}
            for call in (esl(event)["call"], cdr(caller_cdr(**variables))["call"]):
                self.assert_facts(call, 7, 4, 25, outcome)
                self.assertIsNone(call["dialed_exten"])

    def test_an_answered_call_names_the_answering_agent(self) -> None:
        cases = (
            {"liwan_queue_outcome": "answered", "liwan_answered_extension": "1001", "cc_agent": "1002@acme.example.test"},
            {"cc_cause": "answered", "cc_agent": "1001@acme.example.test"},
            {"cc_agent_bridged": "true", "cc_agent": "1001@acme.example.test"},
        )
        for variables in cases:
            variables = {**variables, "liwan_queue_left_epoch": str(JOINED + 12)}
            for call in (esl(caller_event(**variables))["call"], cdr(caller_cdr(**variables))["call"]):
                with self.subTest(variables=variables):
                    self.assert_facts(call, 7, 4, 12, "answered")
                    self.assertEqual((call["dialed_exten"], call["connected_number"]), ("1001", "1001"))
                    self.assertEqual(call["answered_at"], "2025-11-25T06:20:12Z")

    def test_a_cdr_url_encodes_the_answering_agent(self) -> None:
        variables = {"cc_cause": "answered", "cc_agent": "1001%40acme.example.test"}
        call = cdr(caller_cdr(**variables))["call"]
        self.assertEqual((call["dialed_exten"], call["connected_number"]), ("1001", "1001"))

    def test_the_queue_answering_the_caller_is_not_the_call_being_answered(self) -> None:
        self.assertIsNone(esl(caller_event("CHANNEL_ANSWER")))

    def test_only_the_offer_an_agent_answers_is_reported_as_the_callers_call(self) -> None:
        self.assertIsNone(esl(agent_leg_event("CHANNEL_CREATE")))
        self.assertIsNone(esl(agent_leg_event("CHANNEL_HANGUP_COMPLETE")))
        call = esl(agent_leg_event("CHANNEL_ANSWER"))["call"]
        self.assertEqual((call["linkedid"], call["uniqueid"], call["state"]), (CALLER, "offer-uuid", "answered"))
        self.assertEqual((call["dialed_exten"], call["connected_number"]), ("1001", "1001"))
        self.assert_facts(call, None, 4, None, "answered")

    def test_an_offered_leg_has_no_cdr_call(self) -> None:
        self.assertIsNone(cdr({"variables": {"uuid": "offer-uuid", "cc_side": "agent", "end_epoch": str(JOINED)}}))

    def test_a_call_outside_a_queue_sends_null_queue_facts_and_keeps_its_line(self) -> None:
        event = {"Event-Name": "CHANNEL_HANGUP_COMPLETE", "Unique-ID": "u1", "variable_liwan_line_id": "7"}
        record = {"variables": {"uuid": "u1", "liwan_line_id": "7", "end_epoch": str(JOINED)}}
        for call in (esl(event)["call"], cdr(record)["call"]):
            self.assert_facts(call, 7, None, None, None)

    def test_queue_offer_event_names_the_agent_and_the_queue(self) -> None:
        event = queue_offer_event("tenant_db", "1003", 6, now=1798707600.0)
        self.assertEqual(
            event["offer"],
            {"extension": "1003", "queue_id": 6, "outcome": "missed", "offered_at": "2026-12-31T09:00:00Z"},
        )
        self.assertNotIn("call", event)
        self.assertNotIn("agent", event)


class ContractTest(unittest.TestCase):
    def assert_matches(self, payload: dict, fields: dict[str, str]) -> None:
        required = {key for key, expression in fields.items() if ".optional()" not in expression}
        self.assertLessEqual(required, set(payload))
        self.assertLessEqual(set(payload), set(fields))

    def test_every_event_payload_has_exactly_the_keys_of_the_zod_schema(self) -> None:
        envelope = contract_fields("const envelope = ", 2)
        call_fields = contract_fields("export const TelephonyEventCallSchema = ", 4)
        self.assertLessEqual({*QUEUE_FACTS, "linkedid", "recording"}, set(call_fields))
        ended = esl(caller_event())
        payloads = (
            ended,
            esl(agent_leg_event("CHANNEL_ANSWER")),
            esl({"Event-Name": "CHANNEL_CREATE", "Unique-ID": "u1"}),
            cdr(caller_cdr()),
            recording_ready_event(ended, now=float(JOINED + 41)),
        )
        for payload in payloads:
            # ``event_id`` is added by the durable queue.
            self.assertEqual({*payload, "event_id"}, {*envelope, "call"})
            self.assert_matches(payload["call"], call_fields)

        agent = agent_break_event("liwan_acme", "1001", now=float(JOINED))
        self.assertEqual({*agent, "event_id"}, {*envelope, "agent"})
        self.assert_matches(agent["agent"], contract_fields("export const TelephonyEventAgentSchema = ", 4))

        offer = queue_offer_event("liwan_acme", "1001", 4, now=float(JOINED))
        self.assertEqual({*offer, "event_id"}, {*envelope, "offer"})
        self.assert_matches(offer["offer"], contract_fields("export const TelephonyEventOfferSchema = ", 4))


if __name__ == "__main__":
    unittest.main()
