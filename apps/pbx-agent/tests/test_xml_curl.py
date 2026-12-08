"""Tests for FreeSWITCH ``mod_xml_curl`` XML generation, auth, escaping, outbound policy and limits."""

from __future__ import annotations

import base64
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from fakes import FakeCellStore, make_settings, make_tenant

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pbx_agent.cell_db import RecordingConfigRow  # noqa: E402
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
            routes=[("+966112223333", "1001")],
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
            routes=[("+966112223333", "1001")],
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
            routes=[("+966112223333", "1001")],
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
            routes=[("+966114445555", "1001")],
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
