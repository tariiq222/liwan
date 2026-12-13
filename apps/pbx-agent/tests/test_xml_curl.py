"""Tests for FreeSWITCH ``mod_xml_curl`` XML generation, auth, escaping, outbound policy and limits."""

from __future__ import annotations

import base64
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from dataclasses import replace
from pathlib import Path

from fakes import FakeCellStore, make_settings, make_tenant, queue_row

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pbx_agent.cell_db import LineRouteRow, RecordingConfigRow  # noqa: E402
from pbx_agent.xml_curl import (  # noqa: E402
    is_outbound_destination_allowed,
    render_xml_curl,
    verify_xml_curl_secret,
)


class XmlCurlTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.now = 1700000000.0
        self.tenant_a = make_tenant(
            "acme",
            max_concurrent_calls=15,
            max_outbound_per_minute=25,
            max_recording_bytes=1000,
            international_calls=False,
        )
        self.tenant_b = make_tenant(
            "beta",
            events_key=bytes.fromhex("33" * 32),
            reverse_key=bytes.fromhex("44" * 32),
            international_calls=True,
        )
        self.settings = make_settings(self.root, tenants=[self.tenant_a, self.tenant_b])
        (self.settings.recordings_dir / "acme").mkdir(parents=True, exist_ok=True)
        (self.settings.recordings_dir / "beta").mkdir(parents=True, exist_ok=True)
        self.store = FakeCellStore(clock=lambda: self.now)

    def test_secret_verification_accepts_header_or_basic_and_rejects_wrong(self) -> None:
        secret = "xml-secret-123"
        self.assertTrue(verify_xml_curl_secret({"X-Liwan-FS-Secret": secret}, secret))
        basic = base64.b64encode(f"freeswitch:{secret}".encode()).decode("ascii")
        self.assertTrue(verify_xml_curl_secret({"Authorization": f"Basic {basic}"}, secret))
        self.assertFalse(verify_xml_curl_secret({"X-Liwan-FS-Secret": "wrong"}, secret))
        self.assertFalse(verify_xml_curl_secret({}, secret))

    def test_directory_returns_valid_escaped_xml_for_session_and_mode_b(self) -> None:
        self.store.upsert_extension_session(
            "acme",
            extension="1001",
            auth_id="1001_aaaa",
            auth_username="1001-aaaa",
            password='pw&"<>\'123',
            expires_at=self.now + 120,
        )
        xml_str = render_xml_curl(
            {"section": "directory", "domain": "acme.example.test", "user": "1001-aaaa", "action": "sip_auth"},
            settings=self.settings,
            store=self.store,
            clock=lambda: self.now,
        )
        # Must parse as strictly valid XML (no injection!)
        tree = ET.fromstring(xml_str)
        user_el = tree.find(".//user")
        self.assertIsNotNone(user_el)
        self.assertEqual(user_el.attrib["id"], "1001-aaaa")
        params = {p.attrib["name"]: p.attrib["value"] for p in tree.findall(".//param")}
        self.assertEqual(params["password"], 'pw&"<>\'123')
        variables = {v.attrib["name"]: v.attrib["value"] for v in tree.findall(".//variable")}
        self.assertEqual(variables["user_context"], "tenant_acme")
        self.assertEqual(variables["domain_name"], "acme.example.test")
        self.assertEqual(variables["liwan_tenant_id"], "acme")
        self.assertEqual(variables["accountcode"], "acme")

        # user_call resolves stable extension AoR (1001), NOT rotating auth_username (1001-aaaa)
        user_call_xml = render_xml_curl(
            {"section": "directory", "domain": "acme.example.test", "user": "1001", "action": "user_call"},
            settings=self.settings,
            store=self.store,
            clock=lambda: self.now,
        )
        uc_tree = ET.fromstring(user_call_xml)
        uc_params = {p.attrib["name"]: p.attrib["value"] for p in uc_tree.findall(".//param")}
        self.assertIn("sofia_contact(internal/1001@acme.example.test)", uc_params["dial-string"])
        self.assertNotIn("1001-aaaa", uc_params["dial-string"])
        self.assertNotIn("password", uc_params)

        # Mode-b sip_auth and user_call use external profile + liwan_mode_b_line_id + accountcode
        self.store.upsert_line(
            "acme",
            line_id=9,
            kind="analog_gateway",
            mode="b",
            auth_method="credentials",
            provider_host=None,
            provider_port=5060,
            auth_username="line_9",
            auth_password="gw-pw",
            outbound_format=None,
            caller_id="+966112223333",
            max_concurrent=4,
            active=True,
            is_default_outbound=False,
            routes=[LineRouteRow("+966112223333", "extension", "1001")],
        )
        mode_b_auth = ET.fromstring(
            render_xml_curl(
                {"section": "directory", "domain": "acme.example.test", "user": "line_9", "action": "sip_auth"},
                settings=self.settings,
                store=self.store,
                clock=lambda: self.now,
            )
        )
        mb_vars = {v.attrib["name"]: v.attrib["value"] for v in mode_b_auth.findall(".//variable")}
        mb_params = {p.attrib["name"]: p.attrib["value"] for p in mode_b_auth.findall(".//param")}
        self.assertEqual(mb_vars["liwan_mode_b_line_id"], "9")
        self.assertEqual(mb_vars["liwan_direction"], "in")
        self.assertEqual(mb_vars["accountcode"], "acme")
        self.assertIn("sofia_contact(external/line_9@acme.example.test)", mb_params["dial-string"])

        # Mode-b INVITE with arbitrary PSTN caller ID in sip_from_user MUST succeed
        mode_b_invite = render_xml_curl(
            {
                "section": "directory",
                "domain": "acme.example.test",
                "user": "line_9",
                "action": "sip_auth",
                "sip_auth_method": "INVITE",
                "sip_from_user": "+966501234567",
                "sip_to_user": "+966112223333",
            },
            settings=self.settings,
            store=self.store,
            clock=lambda: self.now,
        )
        self.assertIn("gw-pw", mode_b_invite)

        # Mode-b REGISTER hijack (user=line_9 trying to register as line_10) MUST be rejected!
        mode_b_hijack = render_xml_curl(
            {
                "section": "directory",
                "domain": "acme.example.test",
                "user": "line_9",
                "action": "sip_auth",
                "sip_auth_method": "REGISTER",
                "sip_to_user": "line_10",
            },
            settings=self.settings,
            store=self.store,
            clock=lambda: self.now,
        )
        self.assertIn('status="not found"', mode_b_hijack)
        self.assertNotIn("gw-pw", mode_b_hijack)

        mode_b_call = ET.fromstring(
            render_xml_curl(
                {"section": "directory", "domain": "acme.example.test", "user": "line_9", "action": "user_call"},
                settings=self.settings,
                store=self.store,
                clock=lambda: self.now,
            )
        )
        mb_call_vars = {v.attrib["name"]: v.attrib["value"] for v in mode_b_call.findall(".//variable")}
        mb_call_params = {p.attrib["name"]: p.attrib["value"] for p in mode_b_call.findall(".//param")}
        self.assertNotIn("liwan_direction", mb_call_vars)
        self.assertIn("sofia_contact(external/line_9@acme.example.test)", mb_call_params["dial-string"])

        # Unknown domain -> not found
        unknown = render_xml_curl(
            {"section": "directory", "domain": "unknown.example.test", "user": "1001-aaaa"},
            settings=self.settings,
            store=self.store,
            clock=lambda: self.now,
        )
        self.assertIn('status="not found"', unknown)

    def test_directory_passwordless_lookup_without_action_returns_metadata_without_password(self) -> None:
        self.store.upsert_extension_session(
            "acme",
            extension="1001",
            auth_id="1001_aaaa",
            auth_username="1001-aaaa",
            password="super-secret-sip-password",
            expires_at=self.now + 120,
        )

        # FreeSWITCH user_data / user_exists sends empty action and no sip_auth_method/sip_auth_username
        lookup_xml = render_xml_curl(
            {"section": "directory", "domain": "acme.example.test", "user": "1001"},
            settings=self.settings,
            store=self.store,
            clock=lambda: self.now,
        )
        tree = ET.fromstring(lookup_xml)
        params = {p.attrib["name"]: p.attrib["value"] for p in tree.findall(".//param")}
        variables = {v.attrib["name"]: v.attrib["value"] for v in tree.findall(".//variable")}
        self.assertNotIn("password", params)
        self.assertNotIn("super-secret-sip-password", lookup_xml)
        self.assertEqual(variables["accountcode"], "acme")
        self.assertEqual(variables["user_context"], "tenant_acme")

        # Explicit sip_auth with stable extension user=1001 (not auth_username) MUST still return not found
        bad_auth_xml = render_xml_curl(
            {"section": "directory", "domain": "acme.example.test", "user": "1001", "action": "sip_auth"},
            settings=self.settings,
            store=self.store,
            clock=lambda: self.now,
        )
        self.assertIn('status="not found"', bad_auth_xml)
        self.assertNotIn("super-secret-sip-password", bad_auth_xml)

        # Empty action WITH sip_auth_method still routes to strict sip_auth
        auth_by_method_xml = render_xml_curl(
            {
                "section": "directory",
                "domain": "acme.example.test",
                "user": "1001-aaaa",
                "sip_auth_method": "REGISTER",
                "sip_to_user": "1001",
            },
            settings=self.settings,
            store=self.store,
            clock=lambda: self.now,
        )
        self.assertIn("super-secret-sip-password", auth_by_method_xml)

        # Unknown action paired with sip_auth_username/sip_auth_method MUST fail closed (never leak password)
        unknown_action_xml = render_xml_curl(
            {
                "section": "directory",
                "domain": "acme.example.test",
                "user": "1001-aaaa",
                "action": "reverse-auth-lookup",
                "sip_auth_username": "1001-aaaa",
                "sip_auth_method": "REGISTER",
            },
            settings=self.settings,
            store=self.store,
            clock=lambda: self.now,
        )
        self.assertIn('status="not found"', unknown_action_xml)
        self.assertNotIn("super-secret-sip-password", unknown_action_xml)

    def test_outbound_allowlist_and_premium_blocking(self) -> None:
        # Domestic Saudi + emergency allowed
        for num in ("911", "997", "999", "0501234567", "+966501234567", "0112345678", "920012345", "8001234567"):
            self.assertTrue(is_outbound_destination_allowed(num, international_calls=False), num)
        # Premium codes ALWAYS blocked even when international_calls=True
        for premium in ("70012345", "070012345", "+96670012345", "925012345", "+966925012345", "+19005551234"):
            self.assertFalse(is_outbound_destination_allowed(premium, international_calls=False), premium)
            self.assertFalse(is_outbound_destination_allowed(premium, international_calls=True), premium)
        # International gated by tenant.international_calls
        self.assertFalse(is_outbound_destination_allowed("+442079460958", international_calls=False))
        self.assertTrue(is_outbound_destination_allowed("+442079460958", international_calls=True))
        # Injection / malformed rejected
        self.assertFalse(is_outbound_destination_allowed("+966501234567;evil", international_calls=True))

    def test_dialplan_outbound_enforces_noisy_neighbor_limits_and_fail_closed_recording(self) -> None:
        self.store.upsert_line(
            "acme",
            line_id=3,
            kind="sip_trunk",
            mode="a",
            auth_method="credentials",
            provider_host="sip.zain.sa",
            provider_port=5060,
            auth_username="zain_user",
            auth_password="zain_pw",
            outbound_format="00",
            caller_id="+966112223333",
            max_concurrent=10,  # min(tenant 15, line 10) = 10
            active=True,
            is_default_outbound=True,
            routes=[LineRouteRow("+966112223333", "extension", "1001")],
        )
        # Recording config missing -> fail-closed (no record_session!)
        xml_no_rec = render_xml_curl(
            {
                "section": "dialplan",
                "Caller-Context": "tenant_acme",
                "variable_domain_name": "acme.example.test",
                "Caller-Destination-Number": "+966501234567",
                "Caller-Caller-ID-Number": "9999-spoofed",
                "variable_effective_caller_id_number": "1001",
            },
            settings=self.settings,
            store=self.store,
            clock=lambda: self.now,
        )
        tree = ET.fromstring(xml_no_rec)
        actions = [(a.attrib["application"], a.attrib.get("data", "")) for a in tree.findall(".//action")]
        self.assertIn(("set", "accountcode=acme"), actions)
        self.assertIn(("export", "liwan_direction=out"), actions)
        self.assertIn(("limit", "hash liwan_co_calls acme 15 !USER_BUSY"), actions)
        self.assertIn(("limit", "hash liwan_line_calls acme_3 10 !USER_BUSY"), actions)
        self.assertIn(("limit", "hash liwan_co_rate acme 25/60 !USER_BUSY"), actions)
        self.assertIn(("limit", "hash liwan_ext_calls acme_1001 2 !USER_BUSY"), actions)
        self.assertIn(("bridge", "sofia/gateway/t_acme_line_3/00+966501234567"), actions)
        self.assertFalse(any(app == "record_session" for app, _ in actions))

        # Emergency call bypasses per-ext, outbound rate, and sched_hangup limits!
        xml_emerg = render_xml_curl(
            {
                "section": "dialplan",
                "Caller-Context": "tenant_acme",
                "variable_domain_name": "acme.example.test",
                "Caller-Destination-Number": "911",
                "variable_effective_caller_id_number": "1001",
            },
            settings=self.settings,
            store=self.store,
            clock=lambda: self.now,
        )
        emerg_actions = [(a.attrib["application"], a.attrib.get("data", "")) for a in ET.fromstring(xml_emerg).findall(".//action")]
        self.assertIn(("bridge", "sofia/gateway/t_acme_line_3/00911"), emerg_actions)
        self.assertFalse(any("liwan_co_rate" in data for _, data in emerg_actions))
        self.assertFalse(any("liwan_ext_calls" in data for _, data in emerg_actions))
        self.assertFalse(any(app == "sched_hangup" for app, _ in emerg_actions))

        # Internal extension call emits liwan_direction=internal, accountcode, and liwan_co_calls
        self.store.set_extension_active("acme", extension="1002", active=True)
        xml_int = render_xml_curl(
            {
                "section": "dialplan",
                "Caller-Context": "tenant_acme",
                "variable_domain_name": "acme.example.test",
                "Caller-Destination-Number": "1002",
                "variable_effective_caller_id_number": "1001",
            },
            settings=self.settings,
            store=self.store,
            clock=lambda: self.now,
        )
        int_actions = [(a.attrib["application"], a.attrib.get("data", "")) for a in ET.fromstring(xml_int).findall(".//action")]
        self.assertIn(("export", "liwan_direction=internal"), int_actions)
        self.assertIn(("set", "accountcode=acme"), int_actions)
        self.assertIn(("limit", "hash liwan_co_calls acme 15 !USER_BUSY"), int_actions)
        self.assertIn(("bridge", "user/1002@acme.example.test"), int_actions)

        # NULL announce with always policy -> STILL fail-closed (no silent recording!)
        self.store.recording_config["acme"] = RecordingConfigRow(tenant_id="acme", policy="always", announce=None)
        xml_null_ann = render_xml_curl(
            {
                "section": "dialplan",
                "Caller-Context": "tenant_acme",
                "variable_domain_name": "acme.example.test",
                "Caller-Destination-Number": "+966501234567",
                "Caller-Caller-ID-Number": "1001",
            },
            settings=self.settings,
            store=self.store,
            clock=lambda: self.now,
        )
        self.assertNotIn("record_session", xml_null_ann)

        # policy=always + announce=True -> records to tenant dir + plays announce on answer
        self.store.upsert_recording_config("acme", policy="always", announce=True)
        xml_rec = render_xml_curl(
            {
                "section": "dialplan",
                "Caller-Context": "tenant_acme",
                "variable_domain_name": "acme.example.test",
                "Caller-Destination-Number": "+966501234567",
                "Caller-Caller-ID-Number": "1001",
            },
            settings=self.settings,
            store=self.store,
            clock=lambda: self.now,
            sound_available=lambda _path: True,
        )
        self.assertIn("record_session", xml_rec)
        self.assertIn("/acme/${uuid}.wav", xml_rec)
        self.assertIn("nolocal:execute_on_answer=playback", xml_rec)

    def test_public_inbound_routes_by_gateway_name_or_ip_and_did(self) -> None:
        self.store.upsert_line(
            "acme",
            line_id=4,
            kind="sip_trunk",
            mode="a",
            auth_method="ip",
            provider_host="203.0.113.50",
            provider_port=5060,
            auth_username=None,
            auth_password=None,
            outbound_format=None,
            caller_id=None,
            max_concurrent=10,
            active=True,
            is_default_outbound=True,
            routes=[LineRouteRow("+966112223333", "extension", "1001")],
        )
        by_gw = render_xml_curl(
            {
                "section": "dialplan",
                "Caller-Context": "public",
                "Caller-Destination-Number": "+966112223333",
                "variable_sip_gateway_name": "t_acme_line_4",
            },
            settings=self.settings,
            store=self.store,
            clock=lambda: self.now,
        )
        self.assertIn("user/1001@acme.example.test", by_gw)
        self.assertIn(("set", "liwan_line_id=4"), self._actions(by_gw))

        by_ip = render_xml_curl(
            {
                "section": "dialplan",
                "Caller-Context": "public",
                "Caller-Destination-Number": "966112223333",
                "variable_sip_network_ip": "203.0.113.50",
            },
            settings=self.settings,
            store=self.store,
            clock=lambda: self.now,
        )
        self.assertIn("user/1001@acme.example.test", by_ip)
        self.assertIn(("set", "liwan_line_id=4"), self._actions(by_ip))
        self.assertIn("liwan_direction=in", by_ip)
        self.assertIn("accountcode=acme", by_ip)
        self.assertIn("hash liwan_co_calls acme 15 !USER_BUSY", by_ip)

        # Authenticated mode-b inbound in tenant context
        self.store.upsert_line(
            "acme",
            line_id=9,
            kind="analog_gateway",
            mode="b",
            auth_method="credentials",
            provider_host=None,
            provider_port=5060,
            auth_username="line_9",
            auth_password="pw9",
            outbound_format=None,
            caller_id=None,
            max_concurrent=4,
            active=True,
            is_default_outbound=False,
            routes=[LineRouteRow("+966114445555", "extension", "1001")],
        )
        mode_b_in = render_xml_curl(
            {
                "section": "dialplan",
                "Caller-Context": "tenant_acme",
                "variable_domain_name": "acme.example.test",
                "variable_liwan_mode_b_line_id": "9",
                "Caller-Destination-Number": "+966114445555",
            },
            settings=self.settings,
            store=self.store,
            clock=lambda: self.now,
        )
        self.assertIn("liwan_direction=in", mode_b_in)
        self.assertIn("accountcode=acme", mode_b_in)
        self.assertIn("hash liwan_co_calls acme 15 !USER_BUSY", mode_b_in)
        self.assertIn("user/1001@acme.example.test", mode_b_in)
        self.assertIn(("set", "liwan_line_id=9"), self._actions(mode_b_in))

        # Unknown caller IP rejected!
        unknown = render_xml_curl(
            {
                "section": "dialplan",
                "Caller-Context": "public",
                "Caller-Destination-Number": "+966112223333",
                "variable_sip_network_ip": "198.51.100.99",
            },
            settings=self.settings,
            store=self.store,
            clock=lambda: self.now,
        )
        self.assertIn('status="not found"', unknown)

    def _render(self, params: dict[str, str], *, waiting: int = 0, announcement: bool = True) -> str:
        return render_xml_curl(
            params,
            settings=self.settings,
            store=self.store,
            clock=lambda: self.now,
            waiting_count=lambda _tenant_id, _queue_id: waiting,
            sound_available=lambda _path: announcement,
        )

    def _records(self, actions: list[tuple[str, str]]) -> bool:
        """Whether a no-answer dialplan starts a recording when the fallback party answers."""
        return any(app == "export" and data.startswith("nolocal:api_on_answer=uuid_record ") for app, data in actions)

    def _actions(self, xml: str) -> list[tuple[str, str]]:
        return [(a.attrib["application"], a.attrib.get("data", "")) for a in ET.fromstring(xml).findall(".//action")]

    def _line(self, line_id: int, mode: str, did: str, target_type: str, target: str, *, default: bool = False) -> None:
        self.store.upsert_line(
            "acme",
            line_id=line_id,
            kind="sip_trunk",
            mode=mode,
            auth_method="ip",
            provider_host="203.0.113.50",
            provider_port=5060,
            auth_username=None,
            auth_password=None,
            outbound_format=None,
            caller_id=None,
            max_concurrent=10,
            active=True,
            is_default_outbound=default,
            routes=[LineRouteRow(did, target_type, target)],
        )

    def _no_answer(self, queue_id: int = 4, *, announcement: bool = True, **variables: str) -> str:
        params = {
            "section": "dialplan",
            "Caller-Context": "tenant_acme",
            "variable_domain_name": "acme.example.test",
            "Caller-Destination-Number": f"liwan_noanswer_{queue_id}",
            "variable_liwan_queue_id": str(queue_id),
            "variable_liwan_queue_hops": "1",
        }
        params.update({f"variable_{name}": value for name, value in variables.items()})
        return self._render(params, announcement=announcement)

    def test_callcenter_conf_renders_every_strategy_and_hold_music_of_active_queues(self) -> None:
        cases = (
            (1, "ring_all", "ring-all", "default", "local_stream://liwan_default"),
            (2, "longest_idle", "longest-idle-agent", "ringback", "tone_stream://%(2000,4000,440,480);loops=-1"),
            (3, "round_robin", "round-robin", "silence", "silence_stream://-1"),
            (4, "sequential", "sequentially-by-agent-order", "default", "local_stream://liwan_default"),
            (5, "random", "random", "default", "local_stream://liwan_default"),
            (6, "fewest_calls", "agent-with-fewest-calls", "default", "local_stream://liwan_default"),
        )
        for queue_id, strategy, _engine, hold_music, _moh in cases:
            self.store.upsert_queue(replace(queue_row("acme"), queue_id=queue_id, strategy=strategy, hold_music=hold_music))
        self.store.upsert_queue(replace(queue_row("acme"), queue_id=9, active=False))
        tree = ET.fromstring(self._render({"section": "configuration", "key_value": "callcenter.conf"}))
        queues = {q.attrib["name"]: {p.attrib["name"]: p.attrib["value"] for p in q.findall("param")} for q in tree.iter("queue")}
        self.assertEqual(sorted(queues), [f"q{queue_id}@acme.example.test" for queue_id, *_ in cases])
        for queue_id, _strategy, engine, _hold_music, moh in cases:
            params = queues[f"q{queue_id}@acme.example.test"]
            self.assertEqual((params["strategy"], params["moh-sound"], params["max-wait-time"]), (engine, moh, "300"))

    def test_queue_calls_enter_callcenter_from_did_and_internal_dial_without_recording(self) -> None:
        self.store.upsert_recording_config("acme", policy="always", announce=True)
        self.store.upsert_queue(queue_row("acme"))
        self._line(4, "a", "+966112223333", "queue", "4")
        self._line(9, "b", "+966114445555", "queue", "4")
        public = {"section": "dialplan", "Caller-Context": "public", "Caller-Destination-Number": "+966112223333"}
        inside = {"section": "dialplan", "Caller-Context": "tenant_acme", "variable_domain_name": "acme.example.test"}
        for params, direction, line_id in (
            ({**public, "variable_sip_gateway_name": "t_acme_line_4"}, "in", "4"),
            ({**public, "variable_sip_network_ip": "203.0.113.50"}, "in", "4"),
            ({**inside, "variable_liwan_mode_b_line_id": "9", "Caller-Destination-Number": "+966114445555"}, "in", "9"),
            ({**inside, "Caller-Destination-Number": "700"}, "internal", None),
        ):
            with self.subTest(params=params):
                xml = self._render(params)
                actions = self._actions(xml)
                self.assertIn(("set", "accountcode=acme"), actions)
                self.assertIn(("export", f"liwan_direction={direction}"), actions)
                self.assertIn(("limit", "hash liwan_co_calls acme 15 !USER_BUSY"), actions)
                self.assertIn(("set", "liwan_queue_id=4"), actions)
                self.assertIn(("set", "liwan_queue_joined_epoch=${strepoch()}"), actions)
                self.assertIn(("set", "liwan_queue_outcome=abandoned"), actions)
                self.assertEqual(line_id is not None, ("set", f"liwan_line_id={line_id}") in actions)
                self.assertEqual(
                    actions[-2:],
                    [("callcenter", "q4@acme.example.test"), ("transfer", "liwan_noanswer_4 XML tenant_acme")],
                )
                self.assertNotIn("record_session", xml)
                self.assertNotIn("bridge", [application for application, _data in actions])

    def test_a_full_queue_skips_callcenter_and_goes_to_the_no_answer_destination(self) -> None:
        self.store.upsert_queue(replace(queue_row("acme"), max_waiting_callers=2))
        dial = {
            "section": "dialplan",
            "Caller-Context": "tenant_acme",
            "variable_domain_name": "acme.example.test",
            "Caller-Destination-Number": "700",
        }
        self.assertIn(("callcenter", "q4@acme.example.test"), self._actions(self._render(dial, waiting=1)))
        full = self._actions(self._render(dial, waiting=2))
        self.assertNotIn("callcenter", [application for application, _data in full])
        self.assertIn(("set", "liwan_queue_outcome=overflow"), full)
        self.assertEqual(full[-1], ("transfer", "liwan_noanswer_4 XML tenant_acme"))
        # The overflow outcome survives the no-answer step; any other arrival there is a timeout.
        self.assertNotIn("liwan_queue_outcome=timeout", self._no_answer(liwan_queue_outcome="overflow"))
        self.assertIn("liwan_queue_outcome=timeout", self._no_answer(liwan_queue_outcome="abandoned"))

    def test_a_did_targeting_a_missing_or_inactive_queue_plays_unavailable(self) -> None:
        self._line(4, "a", "+966112223333", "queue", "4")
        dial = {
            "section": "dialplan",
            "Caller-Context": "public",
            "Caller-Destination-Number": "+966112223333",
            "variable_sip_gateway_name": "t_acme_line_4",
        }
        for queue in (None, replace(queue_row("acme"), active=False)):
            if queue is not None:
                self.store.upsert_queue(queue)
            with self.subTest(queue=queue):
                xml = self._render(dial)
                self.assertIn("NORMAL_TEMPORARY_FAILURE", xml)
                self.assertNotIn("callcenter", xml)
                self.assertNotIn("bridge", [application for application, _data in self._actions(xml)])

    def test_every_no_answer_destination_renders_and_only_those_ringing_a_person_record(self) -> None:
        self.store.upsert_recording_config("acme", policy="always", announce=True)
        self.store.set_extension_active("acme", extension="1005", active=True)
        self._line(4, "a", "+966112223333", "queue", "4", default=True)
        self.store.upsert_queue(replace(queue_row("acme"), queue_id=5, number="701"))
        cases = (
            ("hangup", None, ("hangup", "NORMAL_CLEARING")),
            ("announcement", "closed", ("playback", "/usr/share/freeswitch/sounds/liwan/closed.wav")),
            ("announcement", "unavailable", ("playback", self.settings.unavailable_sound)),
            ("extension", "1005", ("bridge", "user/1005@acme.example.test")),
            ("extension", "1099", ("hangup", "NORMAL_TEMPORARY_FAILURE")),
            ("external", "+966501234567", ("bridge", "sofia/gateway/t_acme_line_4/+966501234567")),
            ("external", "+447700900123", ("hangup", "CALL_REJECTED")),
            ("queue", "5", ("callcenter", "q5@acme.example.test")),
        )
        for kind, target, expected in cases:
            with self.subTest(kind=kind, target=target):
                self.store.upsert_queue(replace(queue_row("acme"), no_answer_type=kind, no_answer_target=target))
                xml = self._no_answer()
                actions = self._actions(xml)
                self.assertIn(expected, actions)
                self.assertEqual(self._records(actions), expected[0] == "bridge")
                # The queue already answered the caller, so ``record_session`` would keep the ringing.
                self.assertNotIn("record_session", [application for application, _data in actions])
        # An external destination is capped like any outbound call, but counts its rate apart from employees' calls:
        # a caller who keeps redialing cannot use theirs up.
        self.store.upsert_queue(replace(queue_row("acme"), no_answer_type="external", no_answer_target="+966501234567"))
        actions = self._actions(self._no_answer())
        self.assertIn(("limit", "hash liwan_line_calls acme_4 10 !USER_BUSY"), actions)
        self.assertIn(("limit", "hash liwan_noanswer_rate acme 5/60 !USER_BUSY"), actions)
        self.assertFalse(any("liwan_co_rate" in data for _, data in actions))
        self.assertIn(("limit", "hash liwan_ext_calls acme_queue_4 2 !USER_BUSY"), actions)
        # The forward rate never exceeds the tenant's own outbound ceiling.
        settings = self.settings
        self.settings = make_settings(self.root, tenants=[replace(self.tenant_a, max_outbound_per_minute=2)])
        self.assertIn(("limit", "hash liwan_noanswer_rate acme 2/60 !USER_BUSY"), self._actions(self._no_answer()))
        self.settings = settings
        self.store.delete_line("acme", line_id=4)
        self.assertNotIn("bridge", [application for application, _data in self._actions(self._no_answer())])

    def test_no_answer_recording_follows_the_queue_setting_and_the_fail_closed_gate(self) -> None:
        self.store.set_extension_active("acme", extension="1005", active=True)
        self._line(4, "a", "+966112223333", "queue", "4", default=True)
        for kind, target in (("extension", "1005"), ("external", "+966501234567")):
            queue = replace(queue_row("acme"), no_answer_type=kind, no_answer_target=target)
            for policy, recording, records in (("always", "policy", True), ("always", "never", False), ("never", "policy", False)):
                with self.subTest(kind=kind, policy=policy, recording=recording):
                    self.store.upsert_recording_config("acme", policy=policy, announce=True)
                    self.store.upsert_queue(replace(queue, recording=recording))
                    actions = self._actions(self._no_answer())
                    self.assertIn("bridge", [application for application, _data in actions])
                    self.assertEqual(self._records(actions), records)
            with self.subTest(kind=kind, quota="full"):
                self.store.upsert_recording_config("acme", policy="always", announce=True)
                self.store.upsert_queue(queue)
                full = self.settings.recordings_dir / "acme" / "full.wav"
                full.write_bytes(b"x" * 1000)
                self.assertNotIn("uuid_record", self._no_answer())
                full.unlink()

    def test_no_answer_recording_starts_only_when_the_fallback_party_answers(self) -> None:
        self.store.upsert_recording_config("acme", policy="always", announce=True)
        self.store.set_extension_active("acme", extension="1005", active=True)
        self.store.upsert_queue(replace(queue_row("acme"), no_answer_type="extension", no_answer_target="1005"))
        actions = self._actions(self._no_answer())
        target = f"{self.settings.recordings_dir}/acme/${{uuid}}.wav"
        start = ("export", f"nolocal:api_on_answer=uuid_record ${{uuid}} start {target}")
        bridge = ("bridge", "user/1005@acme.example.test")
        for notice in self._notice_actions():
            self.assertLess(actions.index(notice), actions.index(bridge))
        self.assertLess(actions.index(start), actions.index(bridge))
        self.assertNotIn("record_session", [application for application, _data in actions])

    def _notice_actions(self) -> list[tuple[str, str]]:
        """The announcement to the answering leg and to the caller."""
        sound = self.settings.recording_announce_sound
        return [
            ("export", f"nolocal:execute_on_answer=playback::{sound}"),
            ("export", f"nolocal:api_on_answer_notice=uuid_broadcast ${{uuid}} {sound} aleg"),
        ]

    def test_both_sides_of_a_recorded_dialplan_call_hear_the_announcement(self) -> None:
        self.store.upsert_recording_config("acme", policy="always", announce=True)
        self.store.set_extension_active("acme", extension="1005", active=True)
        self.store.upsert_queue(replace(queue_row("acme"), no_answer_type="extension", no_answer_target="1005"))
        internal = {
            "section": "dialplan",
            "Caller-Context": "tenant_acme",
            "variable_domain_name": "acme.example.test",
            "Caller-Destination-Number": "1005",
        }
        for xml in (self._render(internal), self._no_answer()):
            actions = self._actions(xml)
            for notice in self._notice_actions():
                self.assertIn(notice, actions)

    def test_a_missing_announcement_file_records_no_dialplan_call(self) -> None:
        self.store.upsert_recording_config("acme", policy="always", announce=True)
        self.store.set_extension_active("acme", extension="1005", active=True)
        self.store.upsert_queue(replace(queue_row("acme"), no_answer_type="extension", no_answer_target="1005"))
        internal = {
            "section": "dialplan",
            "Caller-Context": "tenant_acme",
            "variable_domain_name": "acme.example.test",
            "Caller-Destination-Number": "1005",
        }
        for xml in (self._render(internal, announcement=False), self._no_answer(announcement=False)):
            self.assertIn("user/1005@acme.example.test", xml)
            self.assertNotIn("record_session", xml)
            self.assertNotIn("uuid_record", xml)
        self.assertIn("record_session", self._render(internal))
        # Without an announcement to play there is no file to miss.
        self.store.upsert_recording_config("acme", policy="always", announce=False)
        self.assertIn("record_session", self._render(internal, announcement=False))

    def test_no_answer_destination_is_guarded_and_bounded(self) -> None:
        self.store.upsert_queue(replace(queue_row("acme"), no_answer_type="queue", no_answer_target="4"))
        # Dialing the destination name from a phone does nothing: the channel was never in the queue.
        self.assertIn('status="not found"', self._no_answer(liwan_queue_id=""))
        # A queue that names itself stops after the hop limit.
        self.assertIn("callcenter", self._no_answer(liwan_queue_hops="2"))
        looped = self._no_answer(liwan_queue_hops="3")
        self.assertNotIn("callcenter", looped)
        self.assertIn("NORMAL_TEMPORARY_FAILURE", looped)
        # A call an agent already answered ends instead of being sent anywhere.
        self.assertEqual(self._actions(self._no_answer(cc_agent_bridged="true")), [("hangup", "NORMAL_CLEARING")])

    def test_sofia_conf_renders_active_mode_a_gateways_only(self) -> None:
        self.store.upsert_line(
            "acme",
            line_id=1,
            kind="sip_trunk",
            mode="a",
            auth_method="credentials",
            provider_host="sip.zain.sa",
            provider_port=5060,
            auth_username="u1",
            auth_password="p&1",
            outbound_format=None,
            caller_id=None,
            max_concurrent=10,
            active=True,
            is_default_outbound=True,
            routes=[],
        )
        self.store.upsert_line(
            "beta",
            line_id=2,
            kind="sip_trunk",
            mode="a",
            auth_method="ip",
            provider_host="203.0.113.88",
            provider_port=5061,
            auth_username=None,
            auth_password=None,
            outbound_format=None,
            caller_id=None,
            max_concurrent=10,
            active=True,
            is_default_outbound=True,
            routes=[],
        )
        xml_str = render_xml_curl(
            {"section": "configuration", "key_value": "sofia.conf"},
            settings=self.settings,
            store=self.store,
            clock=lambda: self.now,
        )
        # Zero preprocessor macros ($${...}) in dynamic XML
        self.assertNotIn("$${", xml_str)
        tree = ET.fromstring(xml_str)
        profiles = {p.attrib["name"]: p for p in tree.findall(".//profile")}
        self.assertEqual(set(profiles), {"internal", "external"})

        internal_settings = {p.attrib["name"]: p.attrib["value"] for p in profiles["internal"].findall("./settings/param")}
        self.assertEqual(internal_settings["ws-binding"], ":5066")
        self.assertEqual(internal_settings["sip-port"], "5080")
        self.assertEqual(internal_settings["auth-calls"], "true")
        self.assertEqual(internal_settings["inbound-reg-force-matching-username"], "false")
        self.assertEqual(internal_settings["sip-ip"], "auto")
        self.assertEqual(internal_settings["rtp-ip"], "auto")
        self.assertEqual(internal_settings["ext-rtp-ip"], "auto-nat")
        self.assertEqual(internal_settings["ext-sip-ip"], "auto-nat")
        self.assertNotIn("force-register-domain", internal_settings)

        external_settings = {p.attrib["name"]: p.attrib["value"] for p in profiles["external"].findall("./settings/param")}
        self.assertEqual(external_settings["context"], "public")
        self.assertEqual(external_settings["sip-port"], "5060")
        self.assertEqual(external_settings["tls-sip-port"], "5061")
        self.assertEqual(external_settings["auth-calls"], "true")
        self.assertEqual(external_settings["apply-inbound-acl"], "liwan_ip_trunks")

        gateways = {
            g.attrib["name"]: {p.attrib["name"]: p.attrib["value"] for p in g.findall("param")}
            for g in profiles["external"].findall("./gateways/gateway")
        }
        self.assertEqual(set(gateways), {"t_acme_line_1", "t_beta_line_2"})
        self.assertEqual(gateways["t_acme_line_1"]["register"], "true")
        self.assertEqual(gateways["t_acme_line_1"]["password"], "p&1")
        self.assertEqual(gateways["t_acme_line_1"]["caller-id-in-from"], "true")
        self.assertEqual(gateways["t_beta_line_2"]["register"], "false")
        self.assertEqual(gateways["t_beta_line_2"]["username"], "not-used")
        self.assertEqual(gateways["t_beta_line_2"]["password"], "not-used")
        self.assertNotIn("from-user", gateways["t_beta_line_2"])
        self.assertEqual(gateways["t_beta_line_2"]["proxy"], "203.0.113.88:5061")

        # Also add a mode-b gateway (must NOT appear in liwan_ip_trunks!)
        self.store.upsert_line(
            "acme",
            line_id=9,
            kind="analog_gateway",
            mode="b",
            auth_method="credentials",
            provider_host="198.51.100.77",
            provider_port=5060,
            auth_username="line_9",
            auth_password="pw9",
            outbound_format=None,
            caller_id=None,
            max_concurrent=4,
            active=True,
            is_default_outbound=False,
            routes=[],
        )

        # acl.conf renders liwan_esl + liwan_ip_trunks with active mode-a IP AND credentials trunks (resolving hostnames), excluding mode-b
        fake_dns = {"sip.zain.sa": ["198.51.100.5", "198.51.100.6"]}
        acl_xml = render_xml_curl(
            {"section": "configuration", "key_value": "acl.conf"},
            settings=self.settings,
            store=self.store,
            clock=lambda: self.now,
            resolve_host=lambda h: fake_dns.get(h, []),
        )
        acl_tree = ET.fromstring(acl_xml)
        lists = {
            lst.attrib["name"]: [n.attrib["cidr"] for n in lst.findall("node")]
            for lst in acl_tree.findall(".//list")
        }
        self.assertIn("127.0.0.1/32", lists["liwan_esl"])
        self.assertEqual(
            lists["liwan_ip_trunks"],
            ["198.51.100.5/32", "198.51.100.6/32", "203.0.113.88/32"],
        )
        self.assertNotIn("198.51.100.77/32", lists["liwan_ip_trunks"])

    def test_sofia_conf_uses_static_address_and_custom_ports_when_configured(self) -> None:
        from dataclasses import replace

        custom = replace(self.settings, sip_port=5070, tls_port=5071, ws_port=5076, static_address="192.0.2.10")
        xml_str = render_xml_curl(
            {"section": "configuration", "key_value": "sofia.conf"},
            settings=custom,
            store=self.store,
            clock=lambda: self.now,
        )
        tree = ET.fromstring(xml_str)
        profiles = {p.attrib["name"]: p for p in tree.findall(".//profile")}
        internal = {p.attrib["name"]: p.attrib["value"] for p in profiles["internal"].findall("./settings/param")}
        external = {p.attrib["name"]: p.attrib["value"] for p in profiles["external"].findall("./settings/param")}
        self.assertEqual(internal["ws-binding"], ":5076")
        self.assertEqual(internal["ext-rtp-ip"], "192.0.2.10")
        self.assertEqual(internal["ext-sip-ip"], "192.0.2.10")
        self.assertEqual(external["sip-port"], "5070")
        self.assertEqual(external["tls"], "false")
        self.assertEqual(external["tls-sip-port"], "5071")
        self.assertNotIn("tls-only", external)
        self.assertNotIn("tls-cert-dir", external)
        self.assertNotIn("tls-version", external)
        self.assertNotIn("tls-verify-policy", external)
        self.assertEqual(external["ext-sip-ip"], "192.0.2.10")
        self.assertEqual(external["ext-rtp-ip"], "192.0.2.10")

    def test_sofia_conf_renders_sip_tls_params_when_enabled(self) -> None:
        from dataclasses import replace

        tls_settings = replace(
            self.settings,
            sip_tls=True,
            tls_port=5061,
            sip_tls_cert_dir="/etc/freeswitch/tls-certs",
        )
        xml_str = render_xml_curl(
            {"section": "configuration", "key_value": "sofia.conf"},
            settings=tls_settings,
            store=self.store,
            clock=lambda: self.now,
        )
        self.assertNotIn("$${", xml_str)
        tree = ET.fromstring(xml_str)
        profiles = {p.attrib["name"]: p for p in tree.findall(".//profile")}
        external = {p.attrib["name"]: p.attrib["value"] for p in profiles["external"].findall("./settings/param")}
        self.assertEqual(external["tls"], "true")
        self.assertEqual(external["tls-only"], "false")
        self.assertEqual(external["tls-sip-port"], "5061")
        self.assertEqual(external["tls-cert-dir"], "/etc/freeswitch/tls-certs")
        self.assertEqual(external["tls-version"], "tlsv1.2,tlsv1.3")
        self.assertEqual(external["tls-verify-policy"], "none")


if __name__ == "__main__":
    unittest.main()
