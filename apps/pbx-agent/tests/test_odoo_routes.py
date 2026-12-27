"""All 23 private Odoo -> pbx-agent routes, GET /pbx/recordings/<token>, GET /health, and POST /fs/xml-curl."""

from __future__ import annotations

import contextlib
import json
import logging
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from fakes import FakeCellStore, FakeEsl, FakeObjectStore, make_bucket, make_settings, make_tenant, queue_payload, registration_listing
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pbx_agent.app import create_app  # noqa: E402
from pbx_agent.esl import EslClient, EslError  # noqa: E402
from pbx_agent.ingest import EslIngest  # noqa: E402
from pbx_agent.odoo_routes import _remaining_budget  # noqa: E402
from pbx_agent.queue import EventQueue  # noqa: E402
from pbx_agent.signing import reverse_headers, verify_recording_token  # noqa: E402

KEY = bytes.fromhex("cd" * 32)
OTHER = bytes.fromhex("ef" * 32)
NOW = 1700000000


def signed_request(
    client: TestClient,
    method: str,
    path: str,
    *,
    payload: dict | None = None,
    raw_body: bytes | None = None,
    key: bytes = KEY,
    database: str = "liwan_acme",
    timestamp: int = NOW,
    extra_headers: dict[str, str] | None = None,
):
    if raw_body is None:
        raw_body = b"" if payload is None else json.dumps(payload, separators=(",", ":")).encode("utf-8")
    headers = reverse_headers(key, method=method, path=path, body=raw_body, database=database, timestamp=timestamp)
    if payload is not None:
        headers["Content-Type"] = "application/json"
    if extra_headers:
        headers.update(extra_headers)
    return client.request(method, path, content=raw_body, headers=headers)


class OdooRoutesTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = mock.patch("pbx_agent.app.EslListener.run_forever", side_effect=lambda stop: stop.wait())
        patcher.start()
        self.addCleanup(patcher.stop)

        self.root = Path(self.tmp.name)
        self.now = float(NOW)
        self.tenant = make_tenant(
            "acme",
            reverse_key=KEY,
            sip_host="sip.acme.example.test",
            sip_port=5061,
            static_address="192.0.2.10",
        )
        self.settings = make_settings(self.root, tenants=[self.tenant])
        (self.settings.recordings_dir / "acme").mkdir(parents=True, exist_ok=True)
        self.esl = FakeEsl()
        self.store = FakeCellStore(clock=lambda: self.now)
        self.queue = EventQueue(self.settings.queue_path)
        self.addCleanup(self.queue.close)
        self.ingest = EslIngest(
            self.queue,
            tenants=self.settings.tenants,
            recordings_dir=self.settings.recordings_dir,
            clock=lambda: self.now,
        )
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        app = create_app(
            self.settings,
            EslClient(self.esl),
            cell_store=self.store,
            ingest=self.ingest,
            clock=lambda: self.now,
        )
        self.client = stack.enter_context(TestClient(app))

    def test_queue_status_is_signed_bounded_and_tenant_local(self):
        signed_request(self.client, "PUT", "/queues/4", payload=queue_payload())
        body = {"database": "liwan_acme", "queue_ids": [4]}
        response = signed_request(self.client, "POST", "/queues/status", payload=body)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["queues"][0]["queue_id"], 4)
        self.assertIn(response.json()["queues"][0]["state"], ["warming", "ready"])
        self.assertEqual(signed_request(self.client, "POST", "/queues/status", payload=body, key=OTHER).status_code, 401)
        self.assertEqual(signed_request(self.client, "POST", "/queues/status", payload={**body, "database": "foreign"}).status_code, 403)
        self.assertEqual(signed_request(self.client, "POST", "/queues/status", payload={**body, "queue_ids": [999]}).status_code, 403)
        for ids in ([4, 4], list(range(1, 52)), [True], ["4"]):
            self.assertEqual(signed_request(self.client, "POST", "/queues/status", payload={**body, "queue_ids": ids}).status_code, 422)

    def test_auth_rejects_bad_signature_and_unknown_database(self) -> None:
        resp = signed_request(self.client, "GET", "/lines/info", key=OTHER)
        self.assertEqual(resp.status_code, 401)

        resp_db = signed_request(self.client, "GET", "/lines/info", database="liwan_unknown")
        self.assertEqual(resp_db.status_code, 403)

    def test_registration_seeds_verified_company_but_refuses_conflicting_owner(self):
        self.store.set_extension_active("acme", extension="1001", active=True)
        body = {"extension":"1001", "database":"liwan_acme", "company_id":7}
        res = signed_request(self.client,"POST","/registration",payload=body)
        self.assertEqual(res.status_code,200,res.text)
        self.assertEqual(self.store.get_extension_company("acme",extension="1001"),7)
        conflict = signed_request(self.client,"POST","/registration",payload={**body,"company_id":8})
        self.assertEqual(conflict.status_code,409)
        refused = signed_request(self.client,"POST","/registration",payload={**body,"company_id":9},key=OTHER)
        self.assertEqual(refused.status_code,401)
        self.assertEqual(self.store.get_extension_company("acme",extension="1001"),7)

    def test_registration_and_extension_lifecycle(self) -> None:
        res = signed_request(self.client, "POST", "/registration", payload={"extension": "1001", "database": "liwan_acme"})
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data["ws_url"], "wss://acme.example.test/ws")
        self.assertEqual(data["extension"], "1001")
        self.assertTrue(data["auth_username"].startswith("1001-"))
        self.assertTrue(data["password"])

        upd = signed_request(self.client, "PUT", "/extensions/1001", payload={"database": "liwan_acme", "active": True})
        self.assertEqual(upd.status_code, 200)
        self.assertEqual(upd.json(), {"extension": "1001", "active": True})
        self.assertTrue(self.store.is_extension_active("acme", extension="1001"))

        dis = signed_request(self.client, "PUT", "/extensions/1001", payload={"database": "liwan_acme", "active": False})
        self.assertEqual(dis.status_code, 200)
        self.assertFalse(self.store.is_extension_active("acme", extension="1001"))
        self.assertEqual(self.store.list_active_sessions("acme", extension="1001", now=self.now), [])

        rev = signed_request(self.client, "DELETE", "/registration/1001")
        self.assertEqual(rev.status_code, 200)
        self.assertEqual(rev.json(), {"revoked": True, "extension": "1001"})

        dele = signed_request(self.client, "DELETE", "/extensions/1001")
        self.assertEqual(dele.status_code, 200)
        self.assertEqual(dele.json(), {"disabled": True, "extension": "1001"})

    def test_lines_info_sync_delete_and_test(self) -> None:
        info = signed_request(self.client, "GET", "/lines/info")
        self.assertEqual(info.status_code, 200)
        self.assertEqual(
            info.json(),
            {"sip_host": "sip.acme.example.test", "sip_port": 5061, "static_address": "192.0.2.10"},
        )

        # Mode-a SIP trunk sync
        sync = signed_request(
            self.client,
            "PUT",
            "/lines/7",
            payload={
                "database": "liwan_acme",
                "kind": "sip_trunk",
                "mode": "a",
                "auth_method": "credentials",
                "provider_host": "sip.provider.sa",
                "provider_port": 5060,
                "auth_username": "acct7",
                "auth_password": "pw7",
                "outbound_format": "0",
                "caller_id": "+966112223333",
                "max_concurrent": 10,
                "active": True,
                "is_default_outbound": True,
                "routes": [{"did": "+966112223333", "target_type": "extension", "target": "1001"}],
            },
        )
        self.assertEqual(sync.status_code, 200)
        self.assertEqual(sync.json()["endpoint"], "t_acme_line_7")
        # Mode-a sync MUST killgw before rescan and reloadacl
        kill_idx = self.esl.commands.index("sofia profile external killgw t_acme_line_7")
        rescan_idx = len(self.esl.commands) - 1 - self.esl.commands[::-1].index("sofia profile external rescan")
        self.assertLess(kill_idx, rescan_idx)
        self.assertIn("reloadacl", self.esl.commands)

        self.esl.answers["sofia status gateway t_acme_line_7"] = "Name t_acme_line_7\nState REGED\nStatus UP\n"
        tested = signed_request(self.client, "POST", "/lines/7/test", payload={"database": "liwan_acme"})
        self.assertEqual(tested.status_code, 200)
        self.assertEqual(tested.json(), {"state": "connected", "detail": None})

        # IP-auth trunk with State NOREG + Status UP tests as connected
        signed_request(
            self.client,
            "PUT",
            "/lines/8",
            payload={
                "database": "liwan_acme",
                "kind": "sip_trunk",
                "mode": "a",
                "auth_method": "ip",
                "provider_host": "203.0.113.10",
                "provider_port": 5060,
                "active": True,
                "is_default_outbound": False,
                "routes": [],
            },
        )
        self.esl.answers["sofia status gateway t_acme_line_8"] = "Name t_acme_line_8\nState NOREG\nStatus UP\n"
        tested_ip = signed_request(self.client, "POST", "/lines/8/test", payload={"database": "liwan_acme"})
        self.assertEqual(tested_ip.json(), {"state": "connected", "detail": None})

        # Mode-b gateway sync with generated credentials
        sync_b = signed_request(
            self.client,
            "PUT",
            "/lines/9",
            payload={
                "database": "liwan_acme",
                "kind": "analog_gateway",
                "mode": "b",
                "auth_method": "credentials",
                "active": True,
                "is_default_outbound": False,
                "generate_credentials": True,
                "routes": [],
            },
        )
        self.assertEqual(sync_b.status_code, 200)
        self.assertEqual(sync_b.json()["device_username"], "line_9")
        self.assertTrue(sync_b.json()["device_password"])

        self.esl.answers["sofia status profile external user line_9@acme.example.test"] = (
            "Registrations:\nUser: line_9@acme.example.test\nTotal items returned: 1\n"
        )
        tested_b = signed_request(self.client, "POST", "/lines/9/test", payload={"database": "liwan_acme"})
        self.assertEqual(tested_b.json(), {"state": "connected", "detail": None})

        # Delete line kills gateway, reloads ACL, and rescans
        removed = signed_request(self.client, "DELETE", "/lines/7")
        self.assertEqual(removed.status_code, 200)
        self.assertEqual(removed.json(), {"deleted": True, "line_id": 7})
        self.assertIn("sofia profile external killgw t_acme_line_7", self.esl.commands)

    RELOAD_COMMANDS = ["sofia profile external killgw t_acme_line_7", "reloadacl", "sofia profile external rescan"]

    def put_trunk(self, line_id: int = 7, **changes: object):
        """PUT a mode-a trunk; answer the response and the gateway commands FreeSWITCH received for it."""
        payload = {
            "database": "liwan_acme", "kind": "sip_trunk", "mode": "a", "auth_method": "credentials",
            "provider_host": "sip.provider.sa", "provider_port": 5060, "auth_username": "acct7", "auth_password": "pw7",
            "active": True, "is_default_outbound": False, "routes": [], **changes,
        }
        self.esl.commands.clear()
        response = signed_request(self.client, "PUT", f"/lines/{line_id}", payload=payload)
        gateway_prefixes = ("sofia profile external killgw", "sofia profile external rescan")
        return response, [c for c in self.esl.commands if c == "reloadacl" or c.startswith(gateway_prefixes)]

    def sync_trunk(self, line_id: int = 7, **changes: object) -> list[str]:
        """PUT a mode-a trunk and answer the gateway commands FreeSWITCH received for it."""
        response, commands = self.put_trunk(line_id, **changes)
        self.assertEqual(response.status_code, 200)
        return commands

    def test_a_completed_or_unneeded_reload_answers_not_pending(self) -> None:
        for changes in ({}, {}, {"reload_gateway": True}):
            response, _ = self.put_trunk(**changes)
            self.assertEqual((response.status_code, response.json()["gateway_reload_pending"]), (200, False))

    def test_identical_trunk_sync_does_not_reload_the_gateway(self) -> None:
        first = self.sync_trunk()
        self.assertEqual(first, ["sofia profile external killgw t_acme_line_7", "reloadacl", "sofia profile external rescan"])
        self.assertEqual(self.sync_trunk(), [])
        # Fields that do not define the gateway never reload it, and a password left out means "unchanged".
        self.assertEqual(self.sync_trunk(caller_id="+966112223333", max_concurrent=3, is_default_outbound=True), [])
        self.assertEqual(self.sync_trunk(auth_password=None), [])

    def test_changed_gateway_fields_reload_the_gateway(self) -> None:
        reload_commands = ["sofia profile external killgw t_acme_line_7", "reloadacl", "sofia profile external rescan"]
        self.sync_trunk()
        for changes in ({"provider_host": "sip2.provider.sa"}, {"provider_port": 5070}, {"auth_password": "pw8"},
                        {"auth_username": "acct8"}, {"auth_method": "ip"}, {"active": False}):
            with self.subTest(changes=changes):
                self.assertEqual(self.sync_trunk(**changes), reload_commands)
                self.sync_trunk()
                self.assertEqual(self.sync_trunk(), [])

    def test_unchanged_trunk_is_reloaded_when_freeswitch_lost_the_gateway(self) -> None:
        self.sync_trunk()
        self.esl.answers["sofia status gateway t_acme_line_7"] = "Invalid Gateway!"
        self.assertEqual(
            self.sync_trunk(),
            ["sofia profile external killgw t_acme_line_7", "reloadacl", "sofia profile external rescan"],
        )
        # Disabling removes the gateway once; a disabled line has none to repair afterwards.
        self.assertEqual(len(self.sync_trunk(active=False)), 3)
        self.assertEqual(self.sync_trunk(active=False), [])

    def test_a_failed_gateway_reload_answers_200_and_stays_pending_until_it_succeeds(self) -> None:
        first, _ = self.put_trunk()
        self.assertEqual(first.json()["gateway_reload_pending"], False)
        for failing in ("sofia profile external killgw t_acme_line_7", "reloadacl", "sofia profile external rescan"):
            with self.subTest(failing=failing):
                password = "changed-" + failing[-5:]
                self.esl.answers[failing] = "-ERR no"
                response, commands = self.put_trunk(auth_password=password)
                # The line is stored, so Odoo keeps its save; only the answer says the reload is still owed.
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()["gateway_reload_pending"], True)
                self.assertEqual(self.store.lines[("acme", 7)].auth_password, password)
                self.assertIn(("acme", 7), self.store.gateway_reload_pending)
                self.assertEqual(commands[0], self.RELOAD_COMMANDS[0])
                # The identical request owes the same reload and keeps answering pending while FreeSWITCH refuses.
                again, retried = self.put_trunk(auth_password=password)
                self.assertEqual((again.status_code, again.json()["gateway_reload_pending"]), (200, True))
                self.assertEqual(retried[0], self.RELOAD_COMMANDS[0])
                del self.esl.answers[failing]
                healed, healed_commands = self.put_trunk(auth_password=password)
                self.assertEqual((healed.status_code, healed.json()["gateway_reload_pending"]), (200, False))
                self.assertEqual(healed_commands, self.RELOAD_COMMANDS)
                self.assertNotIn(("acme", 7), self.store.gateway_reload_pending)
                self.assertEqual(self.sync_trunk(auth_password=password), [])

    def test_an_unreachable_freeswitch_answers_200_and_leaves_the_reload_pending(self) -> None:
        self.sync_trunk()
        self.esl.answers["sofia profile external killgw t_acme_line_7"] = EslError("ESL down")
        with self.assertLogs("pbx_agent.odoo_routes", level="WARNING") as logs:
            response, _ = self.put_trunk(provider_host="sip2.provider.sa")
        self.assertEqual((response.status_code, response.json()["gateway_reload_pending"]), (200, True))
        self.assertIn("tenant=acme line=7", logs.output[0])
        self.assertNotIn("pw7", logs.output[0])
        self.assertIn(("acme", 7), self.store.gateway_reload_pending)
        del self.esl.answers["sofia profile external killgw t_acme_line_7"]
        self.assertEqual(self.sync_trunk(provider_host="sip2.provider.sa"), self.RELOAD_COMMANDS)
        self.assertEqual(self.sync_trunk(provider_host="sip2.provider.sa"), [])

    def test_an_invalid_gateway_name_is_an_esl_failure_not_a_502(self) -> None:
        self.sync_trunk()
        with mock.patch.object(EslClient, "kill_gateway", side_effect=EslError("invalid ESL parameter: gateway")):
            response, _ = self.put_trunk(auth_password="other")
        self.assertEqual((response.status_code, response.json()["gateway_reload_pending"]), (200, True))
        self.assertIn(("acme", 7), self.store.gateway_reload_pending)

    def test_a_store_failure_clearing_the_flag_answers_200_pending_and_keeps_it(self) -> None:
        self.sync_trunk()
        self.store.fail_on.add("clear_gateway_reload")
        response, commands = self.put_trunk(auth_password="other")
        self.assertEqual((response.status_code, response.json()["gateway_reload_pending"]), (200, True))
        self.assertEqual(commands, self.RELOAD_COMMANDS)
        self.assertIn(("acme", 7), self.store.gateway_reload_pending)
        self.store.fail_on.clear()
        self.assertEqual(self.sync_trunk(auth_password="other"), self.RELOAD_COMMANDS)
        self.assertNotIn(("acme", 7), self.store.gateway_reload_pending)

    def hold_reload(self, cmd: str, *, deadline: float = 0.3):
        """Block ``cmd`` on the fake FreeSWITCH and shorten the request budget; answer the event that releases it."""
        gate = self.esl.hold(cmd)
        self.addCleanup(gate.set)
        patcher = mock.patch("pbx_agent.odoo_routes.LINE_SYNC_BUDGET_SECONDS", deadline)
        patcher.start()
        self.addCleanup(patcher.stop)
        return gate

    def put_trunk_timed(self, **changes: object):
        started = time.monotonic()
        response, _ = self.put_trunk(**changes)
        self.assertLess(time.monotonic() - started, 2.0)
        self.assertTrue(self.esl.blocked.is_set())
        return response

    @staticmethod
    def wait_until(condition, timeout: float = 5.0) -> None:
        end = time.monotonic() + timeout
        while not condition() and time.monotonic() < end:
            time.sleep(0.01)
        assert condition(), "condition not reached in time"

    def cleared(self) -> bool:
        return any(name == "clear_gateway_reload" for name, _ in self.store.calls)

    def test_a_reload_past_the_deadline_answers_pending_and_the_late_finish_clears_the_flag(self) -> None:
        self.sync_trunk()
        gate = self.hold_reload(self.RELOAD_COMMANDS[0])
        with self.assertLogs("pbx_agent.odoo_routes", level="WARNING") as logs:
            response = self.put_trunk_timed(auth_password="changed")
        self.assertEqual((response.status_code, response.json()["gateway_reload_pending"]), (200, True))
        self.assertEqual(self.store.lines[("acme", 7)].auth_password, "changed")
        # The write owes the reload durably, so the next request retries it even if this thread never finishes.
        self.assertIn(("acme", 7), self.store.gateway_reload_pending)
        self.assertIn("deadline tenant=acme line=7", logs.output[0])
        self.assertNotIn("changed", logs.output[0])
        gate.set()
        self.wait_until(lambda: ("acme", 7) not in self.store.gateway_reload_pending)

    def test_a_late_reload_does_not_clear_the_flag_of_a_newer_write(self) -> None:
        self.sync_trunk()
        gate = self.hold_reload(self.RELOAD_COMMANDS[0])
        self.assertEqual(self.put_trunk_timed(auth_password="s1").json()["gateway_reload_pending"], True)
        self.store.upsert_line("acme", **self.trunk_row(auth_password="s2"))
        gate.set()
        self.wait_until(self.cleared)
        self.assertIn(("acme", 7), self.store.gateway_reload_pending)

    def test_a_retry_while_the_first_reload_is_still_blocked_ends_with_the_flag_cleared(self) -> None:
        self.sync_trunk()
        gate = self.hold_reload(self.RELOAD_COMMANDS[0])
        self.assertEqual(self.put_trunk_timed(auth_password="s1").json()["gateway_reload_pending"], True)
        # The identical request owes the same reload: it takes a new token and also runs past the deadline.
        self.assertEqual(self.put_trunk_timed(auth_password="s1").json()["gateway_reload_pending"], True)
        gate.set()
        # Both reloads finish; only the one holding the newest token clears the flag.
        self.wait_until(lambda: ("acme", 7) not in self.store.gateway_reload_pending)
        self.wait_until(lambda: sum(c == "reloadacl" for c in self.esl.commands) >= 2)
        self.assertEqual(self.sync_trunk(auth_password="s1"), [])

    def test_a_forced_reload_past_the_deadline_answers_pending_and_finishes_late(self) -> None:
        self.sync_trunk()
        gate = self.hold_reload(self.RELOAD_COMMANDS[0])
        response = self.put_trunk_timed(reload_gateway=True)
        self.assertEqual((response.status_code, response.json()["gateway_reload_pending"]), (200, True))
        # The request is its own retry: nothing about the line changed, so no durable flag is owed.
        self.assertNotIn(("acme", 7), self.store.gateway_reload_pending)
        gate.set()
        self.wait_until(lambda: self.esl.commands[-1] == self.RELOAD_COMMANDS[-1])
        self.assertEqual(self.sync_trunk(reload_gateway=True), self.RELOAD_COMMANDS)

    def test_a_missing_gateway_check_past_the_deadline_answers_pending_and_the_next_sync_repeats_it(self) -> None:
        self.sync_trunk()
        status = "sofia status gateway t_acme_line_7"
        self.esl.answers[status] = "Invalid Gateway!"
        gate = self.hold_reload(status)
        response = self.put_trunk_timed()
        self.assertEqual((response.status_code, response.json()["gateway_reload_pending"]), (200, True))
        # The check is stateless: while the gateway is missing, every sync reloads it, so no durable flag is needed.
        self.assertNotIn(("acme", 7), self.store.gateway_reload_pending)
        gate.set()
        self.wait_until(lambda: self.esl.commands[-1] == self.RELOAD_COMMANDS[-1])
        del self.esl.gates[status]
        self.assertEqual(self.sync_trunk(), self.RELOAD_COMMANDS)

    def test_an_unexpected_error_in_a_late_reload_is_logged_not_lost(self) -> None:
        self.sync_trunk()
        gate = self.hold_reload(self.RELOAD_COMMANDS[0])
        self.esl.answers[self.RELOAD_COMMANDS[0]] = RuntimeError("boom")
        with self.assertLogs("pbx_agent.odoo_routes", level="ERROR") as logs:
            response = self.put_trunk_timed(auth_password="changed")
            self.assertEqual(response.json()["gateway_reload_pending"], True)
            gate.set()
            self.wait_until(lambda: bool(logs.records))
        self.assertIn("late gateway reload failed tenant=acme line=7 error=RuntimeError", logs.output[0])
        self.assertIn(("acme", 7), self.store.gateway_reload_pending)

    def test_the_budget_left_for_the_reload_is_what_the_write_did_not_use(self) -> None:
        with mock.patch("pbx_agent.odoo_routes.LINE_SYNC_BUDGET_SECONDS", 3.0):
            self.assertEqual(_remaining_budget(100.0, 100.0), 3.0)
            self.assertAlmostEqual(_remaining_budget(100.0, 101.25), 1.75)
            self.assertEqual(_remaining_budget(100.0, 103.0), 0.0)
            self.assertEqual(_remaining_budget(100.0, 107.0), 0.0)

    def test_a_slow_write_shortens_the_wait_for_the_reload(self) -> None:
        self.sync_trunk()
        self.hold_reload(self.RELOAD_COMMANDS[0], deadline=0.7)
        real_upsert = self.store.upsert_line

        def slow_upsert(*args: object, **kwargs: object):
            time.sleep(0.4)
            return real_upsert(*args, **kwargs)

        started = time.monotonic()
        with mock.patch.object(self.store, "upsert_line", slow_upsert):
            response, _ = self.put_trunk(auth_password="changed")
        elapsed = time.monotonic() - started
        self.assertEqual((response.status_code, response.json()["gateway_reload_pending"]), (200, True))
        # The 0.4 s write counts against the 0.7 s budget: waiting the full budget after it would take 1.1 s.
        self.assertLess(elapsed, 0.95)

    def test_reloads_of_one_line_run_one_after_the_other(self) -> None:
        self.sync_trunk()
        gate = self.hold_reload(self.RELOAD_COMMANDS[0])
        self.assertEqual(self.put_trunk_timed(auth_password="s1").json()["gateway_reload_pending"], True)
        # The first reload is stuck on its kill (the command list was cleared by the next request): the second one waits for
        # the line's lock and sends nothing yet.
        second, started_meanwhile = self.put_trunk(auth_password="s2")
        self.assertEqual((second.status_code, second.json()["gateway_reload_pending"]), (200, True))
        self.assertEqual(started_meanwhile, [])
        gate.set()
        self.wait_until(lambda: len(self.esl.commands) >= 5 and ("acme", 7) not in self.store.gateway_reload_pending)
        # The first reload finishes its acl and rescan before the second kills the gateway, and the last one leaves it loaded.
        self.assertEqual(self.esl.commands[:2], self.RELOAD_COMMANDS[1:])
        self.assertEqual(self.esl.commands[2:], self.RELOAD_COMMANDS)
        self.assertEqual(self.store.lines[("acme", 7)].auth_password, "s2")

    def test_an_unexpected_error_before_the_deadline_still_answers_200_pending(self) -> None:
        self.sync_trunk()
        self.esl.answers[self.RELOAD_COMMANDS[0]] = RuntimeError("boom")
        with self.assertLogs("pbx_agent.odoo_routes", level="ERROR") as logs:
            response, _ = self.put_trunk(auth_password="changed")
        self.assertEqual((response.status_code, response.json()["gateway_reload_pending"]), (200, True))
        self.assertEqual(logs.output, ["ERROR:pbx_agent.odoo_routes:unexpected gateway reload failed tenant=acme line=7 error=RuntimeError"])
        self.assertEqual(self.store.lines[("acme", 7)].auth_password, "changed")
        self.assertIn(("acme", 7), self.store.gateway_reload_pending)

    def test_a_store_failure_writing_the_line_still_answers_502_and_touches_nothing(self) -> None:
        self.store.fail_on.add("upsert_line")
        response, commands = self.put_trunk()
        self.assertEqual(response.status_code, 502)
        self.assertEqual(commands, [])
        self.assertNotIn(("acme", 7), self.store.lines)

    def test_a_reload_that_finishes_after_a_newer_write_does_not_clear_the_newer_flag(self) -> None:
        owed = self.store.upsert_line("acme", **self.trunk_row(auth_password="s1"))
        self.assertIsNotNone(owed)
        # While the reload of that write runs, another request stores a newer gateway definition.
        newer = self.store.upsert_line("acme", **self.trunk_row(auth_password="s2"))
        self.store.clear_gateway_reload("acme", line_id=7, token=owed)
        self.assertIn(("acme", 7), self.store.gateway_reload_pending)
        self.store.clear_gateway_reload("acme", line_id=7, token=newer)
        self.assertNotIn(("acme", 7), self.store.gateway_reload_pending)

    @staticmethod
    def trunk_row(**changes: object) -> dict:
        return {"line_id": 7, "kind": "sip_trunk", "mode": "a", "auth_method": "credentials", "provider_host": "sip.provider.sa",
                "provider_port": 5060, "auth_username": "acct7", "auth_password": "pw7", "outbound_format": None,
                "caller_id": None, "max_concurrent": 1, "active": True, "is_default_outbound": False, "routes": [], **changes}

    def test_reload_gateway_reloads_an_unchanged_active_trunk_on_request(self) -> None:
        self.sync_trunk()
        self.assertEqual(self.sync_trunk(reload_gateway=True), self.RELOAD_COMMANDS)
        self.assertNotIn(("acme", 7), self.store.gateway_reload_pending)
        self.assertEqual(self.sync_trunk(), [])
        # Nothing to reload for a line that renders no gateway.
        self.assertEqual(len(self.sync_trunk(active=False)), 3)
        self.assertEqual(self.sync_trunk(active=False, reload_gateway=True), [])
        self.assertEqual(self.sync_trunk(provider_host=None, reload_gateway=True), [])

    def test_reload_gateway_never_touches_a_mode_b_line(self) -> None:
        payload = {"database": "liwan_acme", "kind": "analog_gateway", "mode": "b", "auth_method": "credentials",
                   "active": True, "is_default_outbound": False, "routes": [], "reload_gateway": True}
        response = signed_request(self.client, "PUT", "/lines/9", payload=payload)
        self.assertEqual((response.status_code, response.json()["gateway_reload_pending"]), (200, False))
        self.assertEqual([c for c in self.esl.commands if c == "reloadacl" or c.startswith("sofia profile external")], [])
        self.assertNotIn(("acme", 9), self.store.gateway_reload_pending)

    def test_a_line_that_stops_rendering_its_gateway_still_kills_it(self) -> None:
        self.sync_trunk(line_id=9)
        payload = {"database": "liwan_acme", "kind": "analog_gateway", "mode": "b", "auth_method": "credentials",
                   "active": True, "is_default_outbound": False, "routes": []}
        self.esl.commands.clear()
        self.assertEqual(signed_request(self.client, "PUT", "/lines/9", payload=payload).status_code, 200)
        self.assertIn("sofia profile external killgw t_acme_line_9", self.esl.commands)
        self.assertNotIn(("acme", 9), self.store.gateway_reload_pending)

    def test_mode_b_sync_never_touches_the_external_profile(self) -> None:
        payload = {"database": "liwan_acme", "kind": "analog_gateway", "mode": "b", "auth_method": "credentials",
                   "active": True, "is_default_outbound": False, "routes": []}
        for _ in range(2):
            self.esl.commands.clear()
            self.assertEqual(signed_request(self.client, "PUT", "/lines/9", payload=payload).status_code, 200)
            self.assertEqual([c for c in self.esl.commands if c == "reloadacl" or c.startswith("sofia profile external")], [])

    def test_line_routes_take_a_typed_target(self) -> None:
        line = {
            "database": "liwan_acme",
            "kind": "sip_trunk",
            "mode": "a",
            "auth_method": "credentials",
            "active": True,
            "is_default_outbound": False,
        }
        routes = [
            {"did": "+966112223333", "target_type": "extension", "target": "1001"},
            {"did": "+966112224444", "target_type": "queue", "target": "4"},
        ]
        self.assertEqual(signed_request(self.client, "PUT", "/lines/7", payload={**line, "routes": routes}).status_code, 200)
        self.assertEqual(self.store.find_inbound_route("acme", "+966112223333"), (7, "extension", "1001"))
        self.assertEqual(self.store.find_inbound_route("acme", "+966112224444"), (7, "queue", "4"))

        for bad in (
            {"did": "+966112223333", "extension": "1001"},
            {"did": "+966112223333", "target_type": "external", "target": "+966500000000"},
            {"did": "+966112223333", "target_type": "extension", "target": "1"},
            {"did": "+966112223333", "target_type": "queue", "target": "0"},
            {"did": "+966112223333", "target_type": "queue", "target": None},
        ):
            with self.subTest(route=bad):
                refused = signed_request(self.client, "PUT", "/lines/7", payload={**line, "routes": [bad]})
                self.assertEqual(refused.status_code, 422)

    def test_queue_sync_stores_the_queue_and_delete_removes_it(self) -> None:
        sync = signed_request(self.client, "PUT", "/queues/4", payload=queue_payload())
        self.assertEqual(sync.status_code, 200)
        self.assertEqual(sync.json(), {"synced": True, "queue_id": 4})
        stored = self.store.get_queue("acme", queue_id=4)
        self.assertEqual((stored.name, stored.number, stored.strategy), ("Support", "700", "longest_idle"))
        self.assertEqual((stored.no_answer_type, stored.no_answer_target), ("hangup", None))
        self.assertEqual([(m.extension, m.position) for m in stored.members], [("1002", 1), ("1001", 2)])

        removed = signed_request(self.client, "DELETE", "/queues/4")
        self.assertEqual(removed.status_code, 200)
        self.assertEqual(removed.json(), {"deleted": True, "queue_id": 4})
        self.assertIsNone(self.store.get_queue("acme", queue_id=4))

    def test_queue_sync_accepts_every_strategy(self) -> None:
        for strategy in ("ring_all", "longest_idle", "round_robin", "sequential", "random", "fewest_calls"):
            with self.subTest(strategy=strategy):
                sync = signed_request(self.client, "PUT", "/queues/4", payload=queue_payload(strategy=strategy))
                self.assertEqual(sync.status_code, 200)
                self.assertEqual(self.store.get_queue("acme", queue_id=4).strategy, strategy)

    def test_queue_sync_accepts_every_no_answer_destination(self) -> None:
        for kind, target in (
            ("extension", "1001"),
            ("queue", "5"),
            ("announcement", "try_later"),
            ("external", "+966500000000"),
            ("hangup", None),
        ):
            with self.subTest(type=kind):
                payload = queue_payload(no_answer={"type": kind, "target": target})
                self.assertEqual(signed_request(self.client, "PUT", "/queues/4", payload=payload).status_code, 200)
                self.assertEqual(self.store.get_queue("acme", queue_id=4).no_answer_target, target)

    def test_queue_sync_rejects_payloads_outside_the_contract(self) -> None:
        missing = queue_payload()
        del missing["members"]
        bad_payloads = [
            missing,
            queue_payload(extra=True),
            queue_payload(name=""),
            queue_payload(name="n" * 81),
            queue_payload(number="7"),
            queue_payload(strategy="unknown"),
            queue_payload(max_wait_seconds=9),
            queue_payload(max_wait_seconds=7201),
            queue_payload(no_answer_retries=21),
            queue_payload(max_waiting_callers=501),
            queue_payload(hold_music="jazz"),
            queue_payload(position_announcement="yes"),
            queue_payload(position_announcement_seconds=14),
            queue_payload(position_announcement_seconds=301),
            queue_payload(recording="always"),
            queue_payload(no_answer={"type": "hangup", "target": "1001"}),
            queue_payload(no_answer={"type": "extension", "target": None}),
            queue_payload(no_answer={"type": "queue", "target": "abc"}),
            queue_payload(no_answer={"type": "announcement", "target": "goodbye"}),
            queue_payload(no_answer={"type": "external", "target": "0500000000"}),
            queue_payload(members=[{"extension": "1001", "position": 0}]),
            queue_payload(members=[{"extension": "1001", "position": 1}, {"extension": "1001", "position": 2}]),
        ]
        for payload in bad_payloads:
            with self.subTest(payload=payload):
                self.assertEqual(signed_request(self.client, "PUT", "/queues/4", payload=payload).status_code, 422)
        self.assertEqual(signed_request(self.client, "PUT", "/queues/0", payload=queue_payload()).status_code, 422)
        self.assertEqual(signed_request(self.client, "DELETE", "/queues/abc").status_code, 422)
        self.assertEqual(self.store.list_queues("acme"), [])

    def test_queue_config_is_stored_and_range_checked(self) -> None:
        config = {"database": "liwan_acme", "ring_seconds": 20, "wrap_up_seconds": 10, "auto_unavailable_missed_calls": 3}
        applied = signed_request(self.client, "PUT", "/queues/config", payload=config)
        self.assertEqual(applied.status_code, 200)
        self.assertEqual(applied.json(), {"applied": True})
        self.assertEqual(self.store.get_queue_config("acme").wrap_up_seconds, 10)

        for key, value in (
            ("ring_seconds", 4),
            ("ring_seconds", 121),
            ("wrap_up_seconds", 601),
            ("auto_unavailable_missed_calls", 21),
        ):
            with self.subTest(key=key, value=value):
                refused = signed_request(self.client, "PUT", "/queues/config", payload={**config, key: value})
                self.assertEqual(refused.status_code, 422)

    def test_agent_status_is_stored_and_state_reports_device_registration(self) -> None:
        signed_request(self.client, "PUT", "/queues/4", payload=queue_payload())
        status = signed_request(
            self.client, "PUT", "/agents/1003/status", payload={"database": "liwan_acme", "status": "break"}
        )
        self.assertEqual(status.status_code, 200)
        self.assertEqual(status.json(), {"extension": "1003", "status": "break"})
        self.assertEqual(self.store.list_agent_statuses("acme"), {"1003": "break"})
        refused = signed_request(
            self.client, "PUT", "/agents/1003/status", payload={"database": "liwan_acme", "status": "busy"}
        )
        self.assertEqual(refused.status_code, 422)

        # The listing covers the whole cell, so the same number in another domain is not this tenant's phone.
        self.esl.answers["sofia status profile internal reg"] = registration_listing(
            "1001@acme.example.test", "1002@beta.example.test", "11003@acme.example.test"
        )
        self.esl.commands.clear()
        state = signed_request(self.client, "GET", "/agents/state")
        self.assertEqual(state.status_code, 200)
        self.assertEqual(
            state.json(),
            {
                "agents": [
                    {"extension": "1001", "device_registered": True, "engine_state": None},
                    {"extension": "1002", "device_registered": False, "engine_state": None},
                    {"extension": "1003", "device_registered": False, "engine_state": None},
                ]
            },
        )

        # One listing for every extension, however many there are.
        self.assertEqual(
            [c for c in self.esl.commands if c.startswith("sofia ")], ["sofia status profile internal reg"]
        )

        self.esl.answers["sofia status profile internal reg"] = EslError("down")
        self.assertEqual(signed_request(self.client, "GET", "/agents/state").status_code, 502)

    def test_queue_routes_answer_502_when_the_cell_database_fails(self) -> None:
        self.store.fail_on = {
            "upsert_queue",
            "delete_queue",
            "upsert_queue_config",
            "upsert_agent_status",
            "list_agent_extensions",
        }
        config = {"database": "liwan_acme", "ring_seconds": 20, "wrap_up_seconds": 10, "auto_unavailable_missed_calls": 3}
        for method, path, payload in (
            ("PUT", "/queues/4", queue_payload()),
            ("DELETE", "/queues/4", None),
            ("PUT", "/queues/config", config),
            ("PUT", "/agents/1001/status", {"database": "liwan_acme", "status": "offline"}),
            ("GET", "/agents/state", None),
        ):
            with self.subTest(method=method, path=path):
                self.assertEqual(signed_request(self.client, method, path, payload=payload).status_code, 502)

    def test_recording_config_link_stream_stop_and_delete(self) -> None:
        cfg = signed_request(
            self.client,
            "PUT",
            "/recording/config",
            payload={"database": "liwan_acme", "policy": "always", "announce": True},
        )
        self.assertEqual(cfg.status_code, 200)
        self.assertEqual(cfg.json(), {"applied": True})
        self.assertEqual(self.store.get_recording_config("acme").policy, "always")

        rec_file = self.settings.recordings_dir / "acme" / "call-1.wav"
        rec_file.write_bytes(b"RIFFWAVE-acme-data")

        link_res = signed_request(
            self.client,
            "POST",
            "/recordings/link",
            payload={"database": "liwan_acme", "linkedid": "call-1", "expires_at": NOW + 60},
        )
        self.assertEqual(link_res.status_code, 200)
        url = link_res.json()["url"]
        token = url.rsplit("/", 1)[1]
        self.assertIsNotNone(verify_recording_token(KEY, token, host="acme.example.test", tenant_id="acme", now=NOW))

        # Stream recording via Host header
        stream = self.client.get(f"/pbx/recordings/{token}", headers={"Host": "acme.example.test"})
        self.assertEqual(stream.status_code, 200)
        self.assertEqual(stream.content, b"RIFFWAVE-acme-data")

        # Unknown host -> 404
        wrong_host = self.client.get(f"/pbx/recordings/{token}", headers={"Host": "other.example.test"})
        self.assertEqual(wrong_host.status_code, 404)

        # Delete skips live calls and removes finished calls
        self.ingest.handle(
            {"Event-Name": "CHANNEL_CREATE", "Unique-ID": "u-live", "Channel-Call-UUID": "call-live", "variable_domain_name": "acme.example.test"},
            now=self.now,
        )
        (self.settings.recordings_dir / "acme" / "call-live.wav").write_bytes(b"live")
        deleted = signed_request(
            self.client,
            "POST",
            "/recordings/delete",
            payload={"database": "liwan_acme", "linkedids": ["call-1", "call-live", "call-missing"]},
        )
        self.assertEqual(deleted.status_code, 200)
        self.assertEqual(deleted.json(), {"deleted": ["call-1"], "missing": ["call-missing"], "failed": []})
        self.assertTrue((self.settings.recordings_dir / "acme" / "call-live.wav").exists())

        # Stop recordings stops tenant's live channels and answers 502 on ESL failure
        self.esl.answers["show channels as json"] = json.dumps(
            {"row_count": 1, "rows": [{"uuid": "ch-1", "call_uuid": "call-live", "domain": "acme.example.test"}]}
        )
        stopped = signed_request(self.client, "POST", "/recordings/stop", payload={"database": "liwan_acme"})
        self.assertEqual(stopped.status_code, 200)
        self.assertEqual(stopped.json(), {"stopped": ["call-live"]})
        self.assertFalse((self.settings.recordings_dir / "acme" / "call-live.wav").exists())

        self.esl.answers["show channels as json"] = EslError("esl down")
        failed_stop = signed_request(self.client, "POST", "/recordings/stop", payload={"database": "liwan_acme"})
        self.assertEqual(failed_stop.status_code, 502)

    def test_health_and_xml_curl_routes_are_mounted(self) -> None:
        health = self.client.get("/health")
        self.assertEqual(health.status_code, 200)
        body = health.json()
        self.assertEqual(body["cell_id"], "cell-1")
        self.assertTrue(body["esl"]["reachable"])
        self.assertTrue(body["cell_db"]["reachable"])
        self.assertEqual(body["tenants"]["count"], 1)
        self.assertEqual(body["recordings"]["pending_uploads"], 0)
        self.assertIn("uploads", body["workers"])
        self.assertFalse(body["workers"]["uploads"]["stale"])

        unauth = self.client.post("/fs/xml-curl", content=b"section=directory&domain=acme.example.test&user=x")
        self.assertEqual(unauth.status_code, 401)
        authed = self.client.post(
            "/fs/xml-curl",
            content=b"section=directory&domain=acme.example.test&user=missing",
            headers={"X-Liwan-FS-Secret": self.settings.xml_curl_secret},
        )
        self.assertEqual(authed.status_code, 200)
        self.assertIn('status="not found"', authed.text)

    def test_oci_recording_routes_link_stream_fallback_and_502_fail_closed(self) -> None:
        oci_root = self.root / "oci"
        oci_root.mkdir()
        bucket = make_bucket("acme")
        tenant = make_tenant("acme", reverse_key=KEY, recording_storage=bucket)
        oci_settings = make_settings(oci_root, tenants=[tenant])
        (oci_settings.recordings_dir / "acme").mkdir(parents=True, exist_ok=True)
        fake_oci = FakeObjectStore()
        fake_oci.objects[(bucket.endpoint.lower(), bucket.bucket.lower(), "call-oci")] = b"RIFF-REMOTE-WAV"
        (oci_settings.recordings_dir / "acme" / "call-local-buf.wav").write_bytes(b"RIFF-LOCAL-BUF")

        with (
            mock.patch("pbx_agent.app._upload_loop", side_effect=lambda _u, stop, _l: stop.wait()),
            contextlib.ExitStack() as stack,
        ):
            app = create_app(
                oci_settings,
                EslClient(FakeEsl()),
                cell_store=FakeCellStore(clock=lambda: self.now),
                object_store=fake_oci,
                clock=lambda: self.now,
            )
            client = stack.enter_context(TestClient(app))

            # Link + stream remote OCI object
            link_remote = signed_request(
                client,
                "POST",
                "/recordings/link",
                payload={"database": "liwan_acme", "linkedid": "call-oci", "expires_at": NOW + 60},
            )
            self.assertEqual(link_remote.status_code, 200)
            tok_remote = link_remote.json()["url"].rsplit("/", 1)[1]
            res_remote = client.get(f"/pbx/recordings/{tok_remote}", headers={"Host": "acme.example.test"})
            self.assertEqual(res_remote.status_code, 200)
            self.assertEqual(res_remote.content, b"RIFF-REMOTE-WAV")
            self.assertEqual(res_remote.headers.get("cache-control"), "no-store")
            self.assertEqual(res_remote.headers.get("content-length"), str(len(b"RIFF-REMOTE-WAV")))

            # Link + stream falls back to local file when not yet uploaded to OCI
            link_buf = signed_request(
                client,
                "POST",
                "/recordings/link",
                payload={"database": "liwan_acme", "linkedid": "call-local-buf", "expires_at": NOW + 60},
            )
            self.assertEqual(link_buf.status_code, 200)
            tok_buf = link_buf.json()["url"].rsplit("/", 1)[1]
            res_buf = client.get(f"/pbx/recordings/{tok_buf}", headers={"Host": "acme.example.test"})
            self.assertEqual(res_buf.status_code, 200)
            self.assertEqual(res_buf.content, b"RIFF-LOCAL-BUF")
            self.assertEqual(res_buf.headers.get("cache-control"), "no-store")

            # Missing in both returns 404
            link_missing = signed_request(
                client,
                "POST",
                "/recordings/link",
                payload={"database": "liwan_acme", "linkedid": "call-none", "expires_at": NOW + 60},
            )
            self.assertEqual(link_missing.status_code, 404)

            # OCI errors on exists / open_stream / delete answer 502
            fake_oci.fail_on.update({"exists", "open_stream", "delete"})
            self.assertEqual(
                signed_request(
                    client,
                    "POST",
                    "/recordings/link",
                    payload={"database": "liwan_acme", "linkedid": "call-oci", "expires_at": NOW + 60},
                ).status_code,
                502,
            )
            self.assertEqual(
                client.get(f"/pbx/recordings/{tok_remote}", headers={"Host": "acme.example.test"}).status_code,
                502,
            )
            self.assertEqual(
                signed_request(
                    client,
                    "POST",
                    "/recordings/delete",
                    payload={"database": "liwan_acme", "linkedids": ["call-oci"]},
                ).status_code,
                502,
            )


class RecordingStorageRoutesTest(unittest.TestCase):
    """Per-tenant recording usage, orphan sweep (preserving live calls & pending OCI uploads), and partial delete failure."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = mock.patch("pbx_agent.app.EslListener.run_forever", side_effect=lambda stop: stop.wait())
        patcher.start()
        self.addCleanup(patcher.stop)
        upload_patcher = mock.patch("pbx_agent.app._upload_loop", side_effect=lambda _u, stop, _l: stop.wait())
        upload_patcher.start()
        self.addCleanup(upload_patcher.stop)
        self.root = Path(self.tmp.name)
        self.tenant = make_tenant("acme", reverse_key=KEY)
        self.settings = make_settings(self.root, tenants=[self.tenant])
        (self.settings.recordings_dir / "acme").mkdir(parents=True, exist_ok=True)
        self.queue = EventQueue(self.settings.queue_path)
        self.addCleanup(self.queue.close)
        self.ingest = EslIngest(
            self.queue,
            tenants=self.settings.tenants,
            recordings_dir=self.settings.recordings_dir,
            clock=lambda: float(NOW),
        )
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        app = create_app(
            self.settings,
            EslClient(FakeEsl()),
            cell_store=FakeCellStore(clock=lambda: float(NOW)),
            ingest=self.ingest,
            clock=lambda: float(NOW),
        )
        self.client = stack.enter_context(TestClient(app))

    def record(self, name: str, *, age: int = 0, size: int = 4) -> Path:
        file = self.settings.recordings_dir / "acme" / name
        file.write_bytes(b"x" * size)
        os.utime(file, (NOW - age, NOW - age))
        return file

    def sweep(self, older_than: int):
        return signed_request(
            self.client,
            "POST",
            "/recordings/sweep",
            payload={"database": "liwan_acme", "older_than": older_than},
        )

    def test_usage_counts_the_recordings_alone(self) -> None:
        self.record("1700000000.1.wav", size=10)
        self.record("1700000000.2.wav", size=5)
        self.record("notes.txt", size=100)
        outside = self.root / "outside.wav"
        outside.write_bytes(b"x" * 100)
        (self.settings.recordings_dir / "acme" / "1700000000.3.wav").symlink_to(outside)

        answer = signed_request(self.client, "GET", "/recordings/usage")
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(answer.json(), {"bytes": 15, "files": 2})

    def test_usage_and_sweep_require_the_signature_and_the_company_database(self) -> None:
        self.assertEqual(self.client.get("/recordings/usage").status_code, 401)
        self.assertEqual(signed_request(self.client, "GET", "/recordings/usage", database="liwan_other").status_code, 403)
        payload = {"database": "liwan_acme", "older_than": NOW - 200000}
        self.assertEqual(
            signed_request(self.client, "POST", "/recordings/sweep", payload=payload, key=OTHER).status_code,
            401,
        )

    def test_sweep_deletes_old_orphans_and_preserves_live_recent_and_pending_uploads(self) -> None:
        old = self.record("1700000000.1.wav", age=300000)
        live = self.record("1700000000.2.wav", age=300000)
        recent = self.record("1700000000.3.wav", age=1000)
        pending = self.record("1700000000.4.wav", age=300000)
        other = self.record("notes.txt", age=300000)
        self.ingest.handle(
            {
                "Event-Name": "CHANNEL_CREATE",
                "Unique-ID": "u-live",
                "Channel-Call-UUID": "1700000000.2",
                "variable_domain_name": "acme.example.test",
            },
            now=float(NOW),
        )
        self.queue.enqueue_upload(
            "acme",
            "1700000000.4",
            {"database": "liwan_acme", "source": "esl", "reconciled": False, "call": {"linkedid": "1700000000.4", "state": "ended"}},
            now=NOW - 300000,
        )

        answer = self.sweep(NOW - 200000)
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(answer.json(), {"deleted": ["1700000000.1"], "failed": []})
        self.assertFalse(old.exists())
        self.assertTrue(live.exists() and recent.exists() and pending.exists() and other.exists())

    def test_sweep_reports_a_file_it_cannot_delete_and_goes_on(self) -> None:
        stuck = self.record("1700000000.1.wav", age=400000)
        old = self.record("1700000000.2.wav", age=300000)
        unlink = Path.unlink

        def refuse_one(path: Path, *args, **kwargs) -> None:
            if path.name == stuck.name:
                raise PermissionError
            unlink(path, *args, **kwargs)

        with mock.patch.object(Path, "unlink", refuse_one), self.assertLogs("pbx_agent.odoo_routes", level=logging.WARNING):
            answer = self.sweep(NOW - 200000)
        self.assertEqual(answer.json(), {"deleted": ["1700000000.2"], "failed": ["1700000000.1"]})
        self.assertTrue(stuck.exists())
        self.assertFalse(old.exists())

    def test_delete_reports_a_file_it_cannot_delete_and_goes_on(self) -> None:
        stuck = self.record("1700000000.1.wav")
        other = self.record("1700000000.2.wav")
        unlink = Path.unlink

        def refuse_one(path: Path, *args, **kwargs) -> None:
            if path.name == stuck.name:
                raise PermissionError
            unlink(path, *args, **kwargs)

        payload = {"database": "liwan_acme", "linkedids": ["1700000000.1", "1700000000.2"]}
        with mock.patch.object(Path, "unlink", refuse_one), self.assertLogs("pbx_agent.odoo_routes", level=logging.WARNING):
            answer = signed_request(self.client, "POST", "/recordings/delete", payload=payload)
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(answer.json(), {"deleted": ["1700000000.2"], "missing": [], "failed": ["1700000000.1"]})
        self.assertTrue(stuck.exists())
        self.assertFalse(other.exists())

    def test_delete_keeps_the_local_copy_and_the_pending_upload_of_a_refused_object(self) -> None:
        root = self.root / "oci-refused"
        root.mkdir()
        bucket = make_bucket("acme")
        settings = make_settings(root, tenants=[make_tenant("acme", reverse_key=KEY, recording_storage=bucket)])
        (settings.recordings_dir / "acme").mkdir(parents=True, exist_ok=True)
        queue = EventQueue(settings.queue_path)
        self.addCleanup(queue.close)
        store = FakeObjectStore()
        store.refused.add("1700000200.1")
        files = {}
        for call_id in ("1700000200.1", "1700000200.2"):
            files[call_id] = settings.recordings_dir / "acme" / f"{call_id}.wav"
            files[call_id].write_bytes(b"RIFF")
            store.objects[(bucket.endpoint.lower(), bucket.bucket.lower(), call_id)] = b"RIFF"
            queue.enqueue_upload("acme", call_id, {"call": {"linkedid": call_id, "state": "ended"}}, now=NOW)
        ingest = EslIngest(queue, tenants=settings.tenants, recordings_dir=settings.recordings_dir, clock=lambda: float(NOW))
        app = create_app(
            settings,
            EslClient(FakeEsl()),
            cell_store=FakeCellStore(clock=lambda: float(NOW)),
            ingest=ingest,
            object_store=store,
            clock=lambda: float(NOW),
        )
        with TestClient(app) as client, self.assertLogs("pbx_agent.odoo_routes", level=logging.WARNING):
            answer = signed_request(
                client, "POST", "/recordings/delete", payload={"database": "liwan_acme", "linkedids": list(files)},
            )
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(answer.json(), {"deleted": ["1700000200.2"], "missing": [], "failed": ["1700000200.1"]})
        self.assertEqual([file.exists() for file in files.values()], [True, False])
        self.assertTrue(queue.has_pending_upload("acme", "1700000200.1"))
        self.assertFalse(queue.has_pending_upload("acme", "1700000200.2"))

    def test_sweep_refuses_a_cutoff_younger_than_a_day(self) -> None:
        recent = self.record("1700000000.1.wav", age=1000)
        self.assertEqual(self.sweep(NOW).status_code, 422)
        self.assertTrue(recent.exists())

    def test_delete_with_one_call_id_purges_that_call_alone(self) -> None:
        purged = self.record("1700000000.1.wav")
        kept = self.record("1700000000.2.wav")
        answer = signed_request(
            self.client,
            "POST",
            "/recordings/delete",
            payload={"database": "liwan_acme", "linkedids": ["1700000000.1"]},
        )
        self.assertEqual(answer.json(), {"deleted": ["1700000000.1"], "missing": [], "failed": []})
        self.assertFalse(purged.exists())
        self.assertTrue(kept.exists())

    def test_oci_sweep_deletes_remote_object_before_local_file_and_fails_closed_on_oci_error(self) -> None:
        oci_root = self.root / "oci-sweep"
        oci_root.mkdir()
        bucket = make_bucket("acme")
        tenant = make_tenant("acme", reverse_key=KEY, recording_storage=bucket)
        oci_settings = make_settings(oci_root, tenants=[tenant])
        tenant_dir = oci_settings.recordings_dir / "acme"
        tenant_dir.mkdir(parents=True, exist_ok=True)
        fake_oci = FakeObjectStore()

        def stage(call_id: str, *, age: int = 300000, put_remote: bool = True) -> Path:
            file = tenant_dir / f"{call_id}.wav"
            file.write_bytes(b"RIFF-STAGED")
            os.utime(file, (NOW - age, NOW - age))
            if put_remote:
                fake_oci.objects[(bucket.endpoint.lower(), bucket.bucket.lower(), call_id)] = b"RIFF-REMOTE"
            return file

        with contextlib.ExitStack() as stack:
            app = create_app(
                oci_settings,
                EslClient(FakeEsl()),
                cell_store=FakeCellStore(clock=lambda: float(NOW)),
                object_store=fake_oci,
                clock=lambda: float(NOW),
            )
            client = stack.enter_context(TestClient(app))

            # (a) Healthy OCI sweep deletes BOTH remote OCI object and local staging file.
            old_both = stage("1700000100.1", age=300000, put_remote=True)
            res_ok = signed_request(
                client,
                "POST",
                "/recordings/sweep",
                payload={"database": "liwan_acme", "older_than": NOW - 200000},
            )
            self.assertEqual(res_ok.status_code, 200)
            self.assertEqual(res_ok.json(), {"deleted": ["1700000100.1"], "failed": []})
            self.assertFalse(old_both.exists())
            self.assertNotIn((bucket.endpoint.lower(), bucket.bucket.lower(), "1700000100.1"), fake_oci.objects)

            # (b) ObjectStorageError keeps local file untouched, reports failed, and continues the rest of the batch.
            failing = stage("1700000100.2", age=400000, put_remote=True)
            healthy = stage("1700000100.3", age=300000, put_remote=True)
            orig_delete = fake_oci.delete

            def fail_one(bucket_cfg, call_id: str) -> bool:
                if call_id == "1700000100.2":
                    from pbx_agent.object_storage import ObjectStorageError  # noqa: PLC0415

                    raise ObjectStorageError("simulated per-object delete error")
                return orig_delete(bucket_cfg, call_id)

            fake_oci.delete = fail_one  # type: ignore[method-assign]
            try:
                with self.assertLogs("pbx_agent.odoo_routes", level=logging.WARNING):
                    res_partial = signed_request(
                        client,
                        "POST",
                        "/recordings/sweep",
                        payload={"database": "liwan_acme", "older_than": NOW - 200000},
                    )
            finally:
                fake_oci.delete = orig_delete  # type: ignore[method-assign]

            self.assertEqual(res_partial.status_code, 200)
            self.assertEqual(res_partial.json(), {"deleted": ["1700000100.3"], "failed": ["1700000100.2"]})
            self.assertTrue(failing.exists())
            self.assertIn((bucket.endpoint.lower(), bucket.bucket.lower(), "1700000100.2"), fake_oci.objects)
            self.assertFalse(healthy.exists())
            self.assertNotIn((bucket.endpoint.lower(), bucket.bucket.lower(), "1700000100.3"), fake_oci.objects)


if __name__ == "__main__":
    unittest.main()
