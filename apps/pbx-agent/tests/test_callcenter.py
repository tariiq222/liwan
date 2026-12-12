"""Tests for the queue engine: rebuild over ESL, queue events, agent status, recording and position prompts."""

from __future__ import annotations

import contextlib
import json
import sys
import tempfile
import threading
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from fakes import FakeCellStore, FakeEsl, make_settings, make_tenant, queue_row, registration_listing
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pbx_agent.app import create_app  # noqa: E402
from pbx_agent.callcenter import CallCenter  # noqa: E402
from pbx_agent.cell_db import CellStoreError, QueueMemberRow  # noqa: E402
from pbx_agent.esl import SUBSCRIBED_EVENTS, EslClient, EslError  # noqa: E402
from pbx_agent.queue import EventQueue  # noqa: E402

QUEUE = "q4@acme.example.test"
AGENT = "1001@acme.example.test"
CALLER = "5f0c7a1e-0000-4000-8000-000000000001"
REGISTERED = "Total items returned: 1\n"
LISTING = "sofia status profile internal reg"


def registration_command(agent: str) -> str:
    return f"sofia status profile internal user {agent}"


AGENT_LEG = "5f0c7a1e-0000-4000-8000-0000000000a1"


def queue_event(action: str, *, queue: str = QUEUE, agent: str = AGENT, caller: str = CALLER, cause: str = "") -> dict[str, str]:
    return {
        "Event-Name": "CUSTOM",
        "Event-Subclass": "callcenter::info",
        "CC-Action": action,
        "CC-Queue": queue,
        "CC-Agent": agent,
        "CC-Member-Session-UUID": caller,
        "CC-Hangup-Cause": cause,
    }


def end_event(cause: str, *, caller: str = CALLER) -> dict[str, str]:
    return {**queue_event("member-queue-end", caller=caller), "CC-Cause": cause}


def bridge_event(originator: str = CALLER, other: str = AGENT_LEG) -> dict[str, str]:
    return {
        "Event-Name": "CHANNEL_BRIDGE",
        "Unique-ID": originator,
        "Bridge-A-Unique-ID": originator,
        "Bridge-B-Unique-ID": other,
    }


class CallCenterTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.now = 1700000000.0
        self.tenant = make_tenant("acme", max_recording_bytes=1000)
        self.settings = make_settings(Path(self.tmp.name), tenants=[self.tenant])
        self.store = FakeCellStore(clock=lambda: self.now)
        self.events = EventQueue(self.settings.queue_path)
        self.addCleanup(self.events.close)
        self.esl = FakeEsl(
            {
                "module_exists mod_callcenter": "true",
                registration_command(AGENT): REGISTERED,
                LISTING: registration_listing(AGENT),
            }
        )
        self.engine = CallCenter(self.settings, self.store, EslClient(self.esl), self.events, clock=lambda: self.now)
        self.store.upsert_queue(queue_row("acme"))
        self.store.upsert_agent_status("acme", extension="1001", status="available")

    def commands(self, prefix: str) -> list[str]:
        return [command for command in self.esl.commands if command.startswith(prefix)]

    def deliver(self, event: dict[str, str]) -> None:
        """The listener reads an event, then the agent status worker applies what it handed over."""
        self.engine.handle_event(event)
        while self.engine.apply_agent_update():
            pass

    def join(self, caller: str = CALLER) -> None:
        self.engine.handle_event(queue_event("member-queue-start", caller=caller))

    def answer(self) -> None:
        """An agent takes the call and the engine bridges the two."""
        self.engine.handle_event(queue_event("bridge-agent-start"))
        self.engine.handle_event(bridge_event())

    def test_rebuild_loads_the_module_first_then_queues_agents_and_tiers(self) -> None:
        self.esl.answers["module_exists mod_callcenter"] = "false"
        self.store.upsert_queue_config("acme", ring_seconds=25, wrap_up_seconds=7, auto_unavailable_missed_calls=3)
        self.engine.rebuild()
        self.assertEqual(self.esl.commands[:2], ["module_exists mod_callcenter", "load mod_callcenter"])
        self.assertEqual(
            [c for c in self.commands("callcenter_config ") if " list" not in c],
            [
                f"callcenter_config queue load {QUEUE}",
                f"callcenter_config agent add {AGENT} callback",
                f"callcenter_config agent set contact {AGENT} [leg_timeout=25]user/{AGENT}",
                f"callcenter_config agent set max_no_answer {AGENT} 0",
                f"callcenter_config agent set wrap_up_time {AGENT} 7",
                f"callcenter_config agent set status {AGENT} 'Available'",
                f"callcenter_config tier add {QUEUE} {AGENT} 1 1",
            ],
        )

    def test_rebuild_after_reconnect_reloads_removes_stale_objects_and_reseeds_waiting_counts(self) -> None:
        self.esl.answers.update(
            {
                "callcenter_config queue list": f"name|strategy\n{QUEUE}|ring-all\nq8@acme.example.test|ring-all\n+OK\n",
                "callcenter_config tier list": f"queue|agent|state|level|position\n{QUEUE}|{AGENT}|Ready|1|1\n"
                f"{QUEUE}|1009@acme.example.test|Ready|1|2\n+OK\n",
                "callcenter_config agent list": f"name|status|state\n{AGENT}|Available|Waiting\n"
                "1009@acme.example.test|Available|Waiting\n+OK\n",
                f"callcenter_config queue list members {QUEUE}": "queue|session_uuid|joined_epoch|state\n"
                f"{QUEUE}|aaa|1699999990|Waiting\n{QUEUE}|bbb|1699999995|Trying\n{QUEUE}|ccc|1699999999|Answered\n+OK\n",
            }
        )
        self.engine.rebuild()
        self.assertIn("callcenter_config tier del q4@acme.example.test 1009@acme.example.test", self.esl.commands)
        self.assertIn("callcenter_config agent del 1009@acme.example.test", self.esl.commands)
        self.assertIn("callcenter_config queue unload q8@acme.example.test", self.esl.commands)
        self.assertIn(f"callcenter_config queue reload {QUEUE}", self.esl.commands)
        self.assertIn(f"callcenter_config tier set position {QUEUE} {AGENT} 1", self.esl.commands)
        self.assertEqual(self.commands("callcenter_config agent add"), [])
        self.assertEqual(self.commands("load "), [])
        self.assertEqual(self.engine.waiting_count("acme", 4), 2)
        self.assertEqual(self.engine.agent_states(self.tenant), {"1001": "Waiting", "1009": "Waiting"})

    def test_a_failed_rebuild_is_retried_and_an_unreachable_cell_db_unloads_nothing(self) -> None:
        self.store.is_reachable = False
        self.engine.rebuild()
        self.assertEqual(self.commands("callcenter_config "), [])
        self.store.is_reachable = True
        self.engine.tick()
        self.assertIn(f"callcenter_config queue load {QUEUE}", self.esl.commands)

    def test_effective_status_follows_the_requested_status_and_device_registration(self) -> None:
        available = f"callcenter_config agent set status {AGENT} 'Available'"
        logged_out = f"callcenter_config agent set status {AGENT} 'Logged Out'"
        registration = {"Event-Name": "CUSTOM", "from-user": "1001", "from-host": "acme.example.test"}
        self.deliver({**registration, "Event-Subclass": "sofia::register"})
        self.assertEqual(self.commands("callcenter_config agent set status"), [available])
        self.esl.answers[registration_command(AGENT)] = "Total items returned: 0\n"
        self.deliver({**registration, "Event-Subclass": "sofia::unregister"})
        self.assertEqual(self.commands("callcenter_config agent set status")[-1], logged_out)
        # An expiry of one contact while another stays registered changes nothing.
        self.esl.answers[registration_command(AGENT)] = REGISTERED
        self.deliver({"Event-Name": "CUSTOM", "Event-Subclass": "sofia::expire", "user": "1001", "host": "acme.example.test"})
        self.assertEqual(self.commands("callcenter_config agent set status")[-1], available)
        self.engine.agent_status_requested(self.tenant, "1001", "break")
        self.assertEqual(self.commands("callcenter_config agent set status")[-1], f"callcenter_config agent set status {AGENT} 'On Break'")

    def test_recording_starts_only_when_an_agent_answers(self) -> None:
        self.store.upsert_recording_config("acme", policy="always", announce=True)
        self.join()
        self.engine.handle_event(queue_event("agent-offering"))
        self.engine.handle_event(queue_event("bridge-agent-fail", cause="NO_ANSWER"))
        self.assertEqual(self.commands("uuid_record"), [])
        self.engine.handle_event(queue_event("bridge-agent-start"))
        # The agent has answered but the two are not connected yet: an announcement now could be cut off.
        self.assertEqual(self.commands("uuid_broadcast") + self.commands("uuid_record"), [])
        self.engine.handle_event(bridge_event())
        self.engine.handle_event(bridge_event())
        target = f"{self.settings.recordings_dir}/acme/{CALLER}.wav"
        self.assertEqual(self.commands("uuid_record"), [f"uuid_record {CALLER} start {target}"])
        announce = f"uuid_broadcast {CALLER} {self.settings.recording_announce_sound} both"
        self.assertEqual(self.commands("uuid_broadcast"), [announce])
        self.assertLess(self.esl.commands.index(announce), self.esl.commands.index(f"uuid_record {CALLER} start {target}"))
        for tag in ("liwan_queue_outcome answered", "liwan_queue_left_epoch 1700000000", "liwan_answered_extension 1001"):
            self.assertIn(f"uuid_setvar {CALLER} {tag}", self.esl.commands)
        self.assertEqual(self.engine.waiting_count("acme", 4), 0)

    def test_a_bridge_records_only_a_call_an_agent_has_just_answered(self) -> None:
        self.store.upsert_recording_config("acme", policy="always", announce=False)
        self.engine.handle_event(bridge_event())
        self.engine.handle_event(queue_event("bridge-agent-start"))
        self.engine.handle_event(end_event("Cancel"))
        self.engine.handle_event(bridge_event())
        self.assertEqual(self.commands("uuid_record"), [])

    def test_an_answered_call_is_recorded_whichever_of_its_bridge_and_queue_end_comes_first(self) -> None:
        self.store.upsert_recording_config("acme", policy="always", announce=True)
        announce = f"uuid_broadcast {CALLER} {self.settings.recording_announce_sound} both"
        record = f"uuid_record {CALLER} start {self.settings.recordings_dir}/acme/{CALLER}.wav"
        for order, events in (
            ("bridge first", (bridge_event(), end_event("Terminated"))),
            ("queue end first", (end_event("Terminated"), bridge_event())),
        ):
            with self.subTest(order):
                self.esl.commands.clear()
                self.engine.handle_event(queue_event("bridge-agent-start"))
                for event in events:
                    self.engine.handle_event(event)
                self.assertEqual(self.commands("uuid_broadcast") + self.commands("uuid_record"), [announce, record])

    def test_a_bridge_from_the_agent_leg_records_the_caller(self) -> None:
        self.store.upsert_recording_config("acme", policy="always", announce=True)
        announce = f"uuid_broadcast {CALLER} {self.settings.recording_announce_sound} both"
        record = f"uuid_record {CALLER} start {self.settings.recordings_dir}/acme/{CALLER}.wav"
        for name, event in (
            ("bridge legs", bridge_event(AGENT_LEG, CALLER)),
            ("member variable", {**bridge_event(AGENT_LEG, ""), "variable_cc_member_session_uuid": CALLER}),
        ):
            with self.subTest(name):
                self.esl.commands.clear()
                self.engine.handle_event(queue_event("bridge-agent-start"))
                self.engine.handle_event(event)
                self.assertEqual(self.commands("uuid_broadcast") + self.commands("uuid_record"), [announce, record])

    def test_only_an_esl_reconnect_forgets_the_answered_calls_still_waiting_for_their_bridge(self) -> None:
        self.store.upsert_recording_config("acme", policy="always", announce=False)
        self.engine.handle_event(queue_event("bridge-agent-start"))
        self.engine.stream_connected()
        self.engine.handle_event(bridge_event())
        self.assertEqual(self.commands("uuid_record"), [])

        self.engine.handle_event(queue_event("bridge-agent-start"))
        self.engine.rebuild()
        self.engine.handle_event(bridge_event())
        self.assertEqual(len(self.commands("uuid_record")), 1)

    def test_a_caller_who_hangs_up_before_the_bridge_is_forgotten(self) -> None:
        self.store.upsert_recording_config("acme", policy="always", announce=False)
        self.engine.handle_event(queue_event("bridge-agent-start"))
        self.engine.handle_event({"Event-Name": "CHANNEL_HANGUP_COMPLETE", "Unique-ID": CALLER})
        self.engine.handle_event(bridge_event())
        self.assertEqual(self.commands("uuid_record"), [])

    def test_a_missing_announcement_file_records_nothing(self) -> None:
        # ``uuid_broadcast`` of a missing file still answers ``+OK``.
        self.store.upsert_recording_config("acme", policy="always", announce=True)
        self.esl.answers[f"file_exists {self.settings.recording_announce_sound}"] = "false"
        self.answer()
        self.assertEqual(self.commands("uuid_broadcast"), [])
        self.assertEqual(self.commands("uuid_record"), [])

    def test_the_recording_gate_fails_closed_on_queue_calls(self) -> None:
        def answered() -> list[str]:
            self.esl.commands.clear()
            self.answer()
            return self.commands("uuid_record")

        self.assertEqual(answered(), [], "no recording config")
        self.store.upsert_recording_config("acme", policy="off", announce=False)
        self.assertEqual(answered(), [], "policy off")
        self.store.upsert_recording_config("acme", policy="always", announce=False)
        self.assertEqual(len(answered()), 1)
        self.store.upsert_queue(replace(queue_row("acme"), recording="never"))
        self.assertEqual(answered(), [], "queue never records")
        self.store.upsert_queue(queue_row("acme"))
        self.store.upsert_recording_config("acme", policy="always", announce=True)
        self.esl.answers[f"uuid_broadcast {CALLER} {self.settings.recording_announce_sound} both"] = "-ERR no"
        self.assertEqual(answered(), [], "announcement failed")
        self.store.upsert_recording_config("acme", policy="always", announce=False)
        (self.settings.recordings_dir / "acme" / "full.wav").write_bytes(b"x" * 1000)
        self.assertEqual(answered(), [], "quota reached")

    def test_a_caller_is_transferred_once_the_retries_are_used_up(self) -> None:
        self.store.upsert_queue(replace(queue_row("acme"), no_answer_retries=1))
        self.join()
        self.engine.handle_event(queue_event("bridge-agent-fail", cause="ORIGINATOR_CANCEL"))
        self.engine.handle_event(queue_event("bridge-agent-fail", cause="USER_BUSY"))
        self.assertEqual(self.commands("uuid_transfer"), [])
        self.engine.handle_event(queue_event("bridge-agent-fail", cause="USER_BUSY"))
        self.engine.handle_event(queue_event("bridge-agent-fail", cause="USER_BUSY"))
        self.assertEqual(self.commands("uuid_transfer"), [f"uuid_transfer {CALLER} liwan_noanswer_4 XML tenant_acme"])
        self.assertEqual(self.engine.waiting_count("acme", 4), 0)

    def test_ring_all_counts_one_round_as_one_attempt(self) -> None:
        members = tuple(QueueMemberRow(extension=ext, position=1) for ext in ("1001", "1002", "1003"))
        self.store.upsert_queue(replace(queue_row("acme"), strategy="ring_all", no_answer_retries=1, members=members))
        self.join()
        for extension in ("1001", "1002", "1003"):
            self.engine.handle_event(queue_event("bridge-agent-fail", agent=f"{extension}@acme.example.test", cause="USER_BUSY"))
        self.assertEqual(self.commands("uuid_transfer"), [])
        self.engine.handle_event(queue_event("bridge-agent-fail", cause="USER_BUSY"))
        self.assertEqual(len(self.commands("uuid_transfer")), 1)

    def test_one_agent_at_a_time_strategies_count_every_failed_offer_as_an_attempt(self) -> None:
        members = tuple(QueueMemberRow(extension=ext, position=1) for ext in ("1001", "1002", "1003"))
        for strategy in ("random", "fewest_calls"):
            with self.subTest(strategy=strategy):
                self.setUp()
                self.store.upsert_queue(replace(queue_row("acme"), strategy=strategy, no_answer_retries=1, members=members))
                self.join()
                self.engine.handle_event(queue_event("bridge-agent-fail", agent="1001@acme.example.test", cause="USER_BUSY"))
                self.assertEqual(self.commands("uuid_transfer"), [])
                self.engine.handle_event(queue_event("bridge-agent-fail", agent="1002@acme.example.test", cause="USER_BUSY"))
                self.assertEqual(len(self.commands("uuid_transfer")), 1)

    def test_consecutive_missed_calls_put_the_agent_on_break_and_tell_odoo(self) -> None:
        self.store.upsert_queue_config("acme", ring_seconds=20, wrap_up_seconds=10, auto_unavailable_missed_calls=2)
        miss = queue_event("bridge-agent-fail", cause="NO_ANSWER")
        self.engine.handle_event(miss)
        # An answered call resets the count.
        self.engine.handle_event(queue_event("bridge-agent-start"))
        self.engine.handle_event(miss)
        self.assertEqual(self.store.list_agent_statuses("acme"), {"1001": "available"})
        self.deliver(miss)
        self.assertEqual(self.store.list_agent_statuses("acme"), {"1001": "break"})
        self.assertIn(f"callcenter_config agent set status {AGENT} 'On Break'", self.esl.commands)
        [queued] = self.events.due(now=int(self.now))
        body = json.loads(queued.body)
        body.pop("event_id")
        self.assertEqual(
            body,
            {
                "database": "liwan_acme",
                "occurred_at": "2023-11-14T22:13:20Z",
                "source": "esl",
                "reconciled": False,
                "agent": {
                    "extension": "1001",
                    "status": "break",
                    "auto_reason": "missed_calls",
                    "changed_at": "2023-11-14T22:13:20Z",
                },
            },
        )

    def test_only_a_changed_status_forgets_the_missed_calls(self) -> None:
        self.store.upsert_queue_config("acme", ring_seconds=20, wrap_up_seconds=10, auto_unavailable_missed_calls=2)
        self.join()
        missed = queue_event("bridge-agent-fail", cause="NO_ANSWER")
        self.engine.handle_event(missed)
        self.engine.agent_status_requested(self.tenant, "1001", "break")
        self.engine.agent_status_requested(self.tenant, "1001", "available")
        self.engine.handle_event(missed)
        self.assertEqual(self.store.list_agent_statuses("acme"), {"1001": "available"})
        # The hourly resync sends the same status again.
        self.engine.agent_status_requested(self.tenant, "1001", "available")
        self.engine.handle_event(missed)
        self.assertEqual(self.store.list_agent_statuses("acme"), {"1001": "break"})

    def test_the_event_listener_never_waits_for_a_running_rebuild(self) -> None:
        self.store.upsert_queue_config("acme", ring_seconds=20, wrap_up_seconds=10, auto_unavailable_missed_calls=1)
        register = {
            "Event-Name": "CUSTOM",
            "Event-Subclass": "sofia::register",
            "from-user": "1001",
            "from-host": "acme.example.test",
        }

        def listen() -> None:
            self.engine.handle_event(register)
            self.engine.handle_event(queue_event("bridge-agent-fail", cause="NO_ANSWER"))

        listener = threading.Thread(target=listen, daemon=True)
        # Held by ``rebuild`` and ``sync_tenant`` for as long as they run.
        with self.engine._apply_lock:
            listener.start()
            listener.join(timeout=5)
            self.assertFalse(listener.is_alive())
            self.assertEqual(self.commands("callcenter_config agent set status"), [])
        while self.engine.apply_agent_update():
            pass
        # Applied in event order, and the break is what the agent ends on.
        self.assertEqual(self.commands("callcenter_config agent set status")[-1], f"callcenter_config agent set status {AGENT} 'On Break'")
        self.assertEqual(self.events.depth(), 1)

    def test_a_status_sent_before_a_waiting_break_is_applied_replaces_it(self) -> None:
        self.store.upsert_queue_config("acme", ring_seconds=20, wrap_up_seconds=10, auto_unavailable_missed_calls=1)
        self.engine.handle_event(queue_event("bridge-agent-fail", cause="NO_ANSWER"))
        self.engine.agent_status_requested(self.tenant, "1001", "available")
        while self.engine.apply_agent_update():
            pass
        self.assertEqual(
            self.commands("callcenter_config agent set status"), [f"callcenter_config agent set status {AGENT} 'Available'"]
        )

    def test_a_status_sent_before_an_unstored_break_is_applied_replaces_it(self) -> None:
        self.store.upsert_queue_config("acme", ring_seconds=20, wrap_up_seconds=10, auto_unavailable_missed_calls=1)
        with mock.patch.object(self.store, "upsert_agent_status", side_effect=CellStoreError("down")):
            self.engine.handle_event(queue_event("bridge-agent-fail", cause="NO_ANSWER"))
        # The stored status still reads available, so Odoo's request changes no value.
        self.engine.agent_status_requested(self.tenant, "1001", "available")
        while self.engine.apply_agent_update():
            pass
        self.assertEqual(
            self.commands("callcenter_config agent set status"), [f"callcenter_config agent set status {AGENT} 'Available'"]
        )

    def test_a_status_sent_while_a_break_is_being_stored_replaces_it(self) -> None:
        self.store.upsert_queue_config("acme", ring_seconds=20, wrap_up_seconds=10, auto_unavailable_missed_calls=1)
        store_status = self.store.upsert_agent_status
        request = threading.Thread(
            target=self.engine.agent_status_requested, args=(self.tenant, "1001", "available"), daemon=True
        )

        def store_during_a_request(tenant_id: str, *, extension: str, status: str) -> None:
            if status == "break":
                request.start()
                # Long enough for the request to run to its end if nothing holds it back.
                request.join(timeout=0.5)
            store_status(tenant_id, extension=extension, status=status)

        with mock.patch.object(self.store, "upsert_agent_status", side_effect=store_during_a_request):
            self.engine.handle_event(queue_event("bridge-agent-fail", cause="NO_ANSWER"))
            request.join(timeout=5)
        self.assertFalse(request.is_alive())
        while self.engine.apply_agent_update():
            pass
        self.assertEqual(self.store.list_agent_statuses("acme"), {"1001": "available"})
        self.assertEqual(
            self.commands("callcenter_config agent set status"), [f"callcenter_config agent set status {AGENT} 'Available'"]
        )

    def test_only_the_latest_waiting_registration_of_an_agent_is_applied_after_earlier_work(self) -> None:
        self.store.upsert_queue_config("acme", ring_seconds=20, wrap_up_seconds=10, auto_unavailable_missed_calls=1)
        register = {
            "Event-Name": "CUSTOM",
            "Event-Subclass": "sofia::register",
            "from-user": "1001",
            "from-host": "acme.example.test",
        }
        self.engine.handle_event(register)
        self.engine.handle_event(queue_event("bridge-agent-fail", cause="NO_ANSWER"))
        for _ in range(3):
            self.engine.handle_event(register)
        applied = []
        with (
            mock.patch.object(self.engine, "_set_status", side_effect=lambda _, status: applied.append(status)),
            mock.patch.object(self.store, "list_agent_statuses", return_value={"1001": "available"}),
        ):
            while self.engine.apply_agent_update():
                pass
        # One registration is left, and it still follows the break that came before it.
        self.assertEqual(applied, ["On Break", "Available"])

    def test_a_tick_checks_every_agent_with_one_listing_and_one_queue_read_per_tenant(self) -> None:
        beta = make_tenant("beta", events_key=bytes.fromhex("33" * 32), reverse_key=bytes.fromhex("44" * 32))
        settings = make_settings(Path(self.tmp.name), tenants=[self.tenant, beta])
        engine = CallCenter(settings, self.store, EslClient(self.esl), self.events, clock=lambda: self.now)
        members = tuple(QueueMemberRow(extension=str(ext), position=1) for ext in range(1001, 1055))
        for tenant_id in ("acme", "beta"):
            self.store.upsert_queue(replace(queue_row(tenant_id), members=members))
            for member in members:
                self.store.upsert_agent_status(tenant_id, extension=member.extension, status="available")
        engine.rebuild()
        # Only acme's phone is registered: beta's extension of the same number must not count as present.
        self.esl.answers[LISTING] = registration_listing(AGENT, "1002@beta.example.test")
        self.esl.commands.clear()
        with mock.patch.object(self.store, "list_queues", wraps=self.store.list_queues) as reads:
            engine.tick()
        self.assertEqual([call.args for call in reads.call_args_list], [("acme",), ("beta",)])
        self.assertEqual(self.commands("sofia "), [LISTING])
        # The rebuild left every agent logged out (the per-user answers say so except for 1001 of acme).
        self.assertEqual(
            self.commands("callcenter_config agent set status"),
            ["callcenter_config agent set status 1002@beta.example.test 'Available'"],
        )

    def test_an_unreadable_listing_changes_no_agent(self) -> None:
        self.engine.rebuild()
        self.esl.answers[LISTING] = "Invalid Profile!\n"
        self.esl.commands.clear()
        self.engine.tick()
        self.assertEqual(self.commands("callcenter_config agent set status"), [])

    def test_a_zero_missed_call_limit_never_changes_the_agent(self) -> None:
        self.store.upsert_queue_config("acme", ring_seconds=20, wrap_up_seconds=10, auto_unavailable_missed_calls=0)
        for _ in range(10):
            self.engine.handle_event(queue_event("bridge-agent-fail", cause="NO_ANSWER"))
        self.assertEqual(self.store.list_agent_statuses("acme"), {"1001": "available"})
        self.assertEqual(self.events.depth(), 0)

    def test_waiting_callers_hear_their_position_at_the_queue_interval(self) -> None:
        self.store.upsert_queue(replace(queue_row("acme"), position_announcement=True, position_announcement_seconds=30))
        self.engine.rebuild()
        self.join("first")
        self.now += 1
        self.join("second")
        self.now += 20
        self.engine.tick()
        self.assertEqual(self.commands("uuid_broadcast"), [])
        self.now += 10
        self.engine.tick()
        prompt = "/usr/share/freeswitch/sounds/liwan/position"
        self.assertEqual(
            self.commands("uuid_broadcast"),
            [f"uuid_broadcast first {prompt}/1.wav aleg", f"uuid_broadcast second {prompt}/2.wav aleg"],
        )
        self.engine.handle_event(queue_event("member-queue-end", caller="first"))
        self.assertEqual(self.engine.waiting_count("acme", 4), 1)

    def test_purging_a_tenant_removes_its_queues_agents_and_tiers_and_fails_closed(self) -> None:
        self.esl.answers.update(
            {
                "callcenter_config queue list": f"name|strategy\n{QUEUE}|ring-all\n+OK\n",
                "callcenter_config tier list": f"queue|agent\n{QUEUE}|{AGENT}\n+OK\n",
                "callcenter_config agent list": f"name|state\n{AGENT}|Waiting\n+OK\n",
            }
        )
        self.events.purge_tenant("acme")
        self.engine.purge_tenant(self.tenant)
        self.assertEqual(
            [c for c in self.commands("callcenter_config ") if " list" not in c],
            [
                f"callcenter_config tier del {QUEUE} {AGENT}",
                f"callcenter_config agent del {AGENT}",
                f"callcenter_config queue unload {QUEUE}",
            ],
        )
        self.esl.answers[f"callcenter_config agent del {AGENT}"] = EslError("down")
        with self.assertRaises(EslError):
            self.engine.purge_tenant(self.tenant)


class EslConnectHookTest(unittest.TestCase):
    def test_connecting_to_freeswitch_loads_mod_callcenter_before_rebuilding_the_queues(self) -> None:
        self.assertIn("CHANNEL_BRIDGE", SUBSCRIBED_EVENTS.split())
        self.assertTrue(SUBSCRIBED_EVENTS.endswith("CUSTOM callcenter::info sofia::register sofia::unregister sofia::expire"))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        settings = make_settings(Path(tmp.name))
        store = FakeCellStore()
        store.upsert_queue(queue_row("acme"))
        esl = FakeEsl({"module_exists mod_callcenter": "false"})
        connected = threading.Event()

        hangup = {"Event-Name": "CHANNEL_HANGUP_COMPLETE", "Unique-ID": CALLER}

        def connect_once(listener, stop: threading.Event) -> None:
            listener._on_connect()
            listener._on_event(hangup)
            connected.set()
            stop.wait()

        listener = mock.patch("pbx_agent.app.EslListener.run_forever", autospec=True, side_effect=connect_once)
        # The XML route is not really listening under the test client.
        ready = mock.patch("pbx_agent.app._sync_freeswitch_config_when_ready", return_value=True)
        forgotten = mock.patch.object(CallCenter, "stream_connected", autospec=True)
        handled = mock.patch.object(CallCenter, "handle_event", autospec=True)
        with listener, ready, forgotten as on_reconnect, handled as on_event, contextlib.ExitStack() as stack:
            stack.enter_context(TestClient(create_app(settings, EslClient(esl), cell_store=store)))
            self.assertTrue(connected.wait(timeout=10))

        on_reconnect.assert_called_once()
        on_event.assert_called_once_with(mock.ANY, hangup)
        load = esl.commands.index("load mod_callcenter")
        self.assertLess(load, esl.commands.index(f"callcenter_config queue load {QUEUE}"))


if __name__ == "__main__":
    unittest.main()
