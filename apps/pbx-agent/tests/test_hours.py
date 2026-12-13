"""Company business hours: signed snapshots, local-clock selection and authenticated ingress."""
from __future__ import annotations

import unittest
from datetime import datetime

import test_odoo_routes as route_tests
import test_xml_curl as xml_tests
from fakes import LineRouteRow, queue_payload
from test_odoo_routes import signed_request


def hours_payload(**overrides: object) -> dict:
    return {
        "database": "liwan_acme",
        "revision": 1,
        "timezone": "Asia/Riyadh",
        "weekly": [{"day": 0, "start_minute": 540, "end_minute": 1020}],
        "exceptions": [],
        "closed_destination": {"type": "hangup", "target": None},
        **overrides,
    }


class HoursRoutesTest(unittest.TestCase):
    setUp = route_tests.OdooRoutesTest.setUp

    def test_signed_snapshot_and_tenant_identity(self) -> None:
        response = signed_request(self.client, "PUT", "/routing/hours/1", payload=hours_payload())
        self.assertEqual(response.status_code, 200)
        saved = self.store.get_business_hours("acme", company_id=1)
        self.assertEqual(saved.timezone, "Asia/Riyadh")
        self.assertIsNone(self.store.get_business_hours("beta", company_id=1))
        response = signed_request(self.client, "PUT", "/routing/hours/1", payload=hours_payload(database="liwan_beta"))
        self.assertEqual(response.status_code, 403)
        response = signed_request(self.client, "PUT", "/routing/hours/1", payload=hours_payload(), key=b"wrong")
        self.assertEqual(response.status_code, 401)

    def test_stale_revision_does_not_replace_current_policy(self) -> None:
        self.assertEqual(signed_request(self.client, "PUT", "/routing/hours/1", payload=hours_payload(revision=2)).status_code, 200)
        self.assertEqual(signed_request(self.client, "PUT", "/routing/hours/1", payload=hours_payload(revision=1, timezone="UTC")).status_code, 200)
        self.assertEqual(self.store.get_business_hours("acme", company_id=1).timezone, "Asia/Riyadh")

    def test_answer_says_whether_the_snapshot_was_applied_and_which_revision_is_stored(self) -> None:
        def put(revision: int) -> dict:
            response = signed_request(self.client, "PUT", "/routing/hours/1", payload=hours_payload(revision=revision))
            self.assertEqual(response.status_code, 200)
            return response.json()

        microseconds = 1_786_000_000_123_456
        self.assertEqual(put(microseconds), {"applied": True, "revision": microseconds, "company_id": 1})
        self.assertEqual(put(microseconds), {"applied": False, "revision": microseconds, "company_id": 1})
        self.assertEqual(put(microseconds - 1), {"applied": False, "revision": microseconds, "company_id": 1})
        self.assertEqual(put(microseconds + 1), {"applied": True, "revision": microseconds + 1, "company_id": 1})
        self.assertEqual(self.store.get_business_hours("acme", company_id=1).revision, microseconds + 1)

    def test_newer_null_destination_clears_policy_without_reviving_old_revision(self) -> None:
        self.assertEqual(signed_request(self.client, "PUT", "/routing/hours/1", payload=hours_payload()).status_code, 200)
        cleared = hours_payload(revision=2, weekly=[], exceptions=[], closed_destination=None)
        self.assertEqual(signed_request(self.client, "PUT", "/routing/hours/1", payload=cleared).status_code, 200)
        self.assertIsNone(self.store.get_business_hours("acme", company_id=1).closed_destination)
        self.assertEqual(signed_request(self.client, "PUT", "/routing/hours/1", payload=hours_payload()).status_code, 200)
        self.assertIsNone(self.store.get_business_hours("acme", company_id=1).closed_destination)

    def test_invalid_snapshot_preserves_last_valid(self) -> None:
        self.assertEqual(signed_request(self.client, "PUT", "/routing/hours/1", payload=hours_payload()).status_code, 200)
        invalid = [
            {"timezone": "../Riyadh"},
            {"timezone": "No/Such_Zone"},
            {"timezone": "localtime"},
            {"timezone": "posix/Asia/Riyadh"},
            {"weekly": [{"day": 0, "start_minute": 600, "end_minute": 500}]},
            {"weekly": [{"day": True, "start_minute": 0, "end_minute": 20}]},
            {"weekly": [{"day": 0, "start_minute": 0, "end_minute": 60}, {"day": 0, "start_minute": 50, "end_minute": 100}]},
            {"exceptions": [{"date": "2026-02-30", "windows": []}]},
            {"exceptions": [{"date": "2026-12-14", "windows": []}, {"date": "2026-12-14", "windows": []}]},
            {"closed_destination": {"type": "external", "target": "+966500000000"}},
        ]
        for change in invalid:
            with self.subTest(change=change):
                response = signed_request(self.client, "PUT", "/routing/hours/1", payload=hours_payload(**change))
                self.assertEqual(response.status_code, 422)
        self.assertEqual(self.store.get_business_hours("acme", company_id=1).timezone, "Asia/Riyadh")

    def test_timezone_policy_rejects_pseudo_zones_and_accepts_iana_aliases(self) -> None:
        for zone in ("Factory", "localtime", "posixrules", "Asia/Riyadh ", "../Asia/Riyadh"):
            with self.subTest(zone=zone):
                response = signed_request(self.client, "PUT", "/routing/hours/1", payload=hours_payload(timezone=zone))
                self.assertEqual(response.status_code, 422)
        for revision, zone in enumerate(("UTC", "GMT", "CET", "Asia/Riyadh", "Etc/GMT+3", "America/Argentina/Buenos_Aires"), start=10):
            with self.subTest(zone=zone):
                response = signed_request(self.client, "PUT", "/routing/hours/1", payload=hours_payload(timezone=zone, revision=revision))
                self.assertEqual(response.status_code, 200)
                self.assertEqual(self.store.get_business_hours("acme", company_id=1).timezone, zone)

    def test_closed_target_requires_active_same_company_owner(self) -> None:
        for company_id in (2, None, 1):
            extension = {"database": "liwan_acme", "active": True, "company_id": company_id}
            self.assertEqual(signed_request(self.client, "PUT", "/extensions/1001", payload=extension).status_code, 200)
            response = signed_request(self.client, "PUT", "/routing/hours/1", payload=hours_payload(
                closed_destination={"type": "extension", "target": "1001"}))
            self.assertEqual(response.status_code, 200 if company_id == 1 else 422)
        for company_id in (2, 1):
            self.assertEqual(signed_request(self.client, "PUT", "/queues/4", payload=queue_payload(company_id=company_id)).status_code, 200)
            response = signed_request(self.client, "PUT", "/routing/hours/1", payload=hours_payload(
                closed_destination={"type": "queue", "target": "4"}))
            self.assertEqual(response.status_code, 200 if company_id == 1 else 422)

    def test_opt_in_line_requires_company_owned_destination(self) -> None:
        payload = {
            "database": "liwan_acme", "kind": "sip_trunk", "mode": "a", "auth_method": "ip",
            "provider_host": "192.0.2.5", "active": True, "is_default_outbound": False, "company_id": 1,
            "routes": [{"did": "+966112223333", "target_type": "extension", "target": "1001", "follow_business_hours": True}],
        }
        self.assertEqual(signed_request(self.client, "PUT", "/lines/9", payload=payload).status_code, 422)
        self.assertEqual(signed_request(self.client, "PUT", "/extensions/1001", payload={
            "database": "liwan_acme", "active": True, "company_id": 1}).status_code, 200)
        self.assertEqual(signed_request(self.client, "PUT", "/lines/9", payload=payload).status_code, 200)
        self.assertTrue(self.store.get_line("acme", line_id=9).routes[0].follow_business_hours)
        payload.pop("company_id")
        self.assertEqual(signed_request(self.client, "PUT", "/lines/9", payload=payload).status_code, 422)

    def test_local_time_boundaries_exceptions_and_dst(self) -> None:
        from pbx_agent.hours import BusinessHoursRequest
        policy = BusinessHoursRequest.model_validate(hours_payload()).snapshot("acme", 1)
        for stamp, expected in [("2026-12-14T05:59:59+00:00", False), ("2026-12-14T06:00:00+00:00", True),
                                ("2026-12-14T13:59:59+00:00", True), ("2026-12-14T14:00:00+00:00", False)]:
            self.assertEqual(policy.is_open(datetime.fromisoformat(stamp).timestamp()), expected)
        policy = BusinessHoursRequest.model_validate(hours_payload(exceptions=[
            {"date": "2026-12-14", "windows": []},
            {"date": "2026-12-15", "windows": [{"start_minute": 600, "end_minute": 660}]},
        ])).snapshot("acme", 1)
        self.assertFalse(policy.is_open(datetime.fromisoformat("2026-12-14T08:00:00+00:00").timestamp()))
        self.assertTrue(policy.is_open(datetime.fromisoformat("2026-12-15T07:00:00+00:00").timestamp()))
        policy = BusinessHoursRequest.model_validate(hours_payload(timezone="America/New_York", weekly=[
            {"day": 6, "start_minute": 60, "end_minute": 120}
        ])).snapshot("acme", 1)
        for stamp in ("2026-11-01T05:30:00+00:00", "2026-11-01T06:30:00+00:00"):
            self.assertTrue(policy.is_open(datetime.fromisoformat(stamp).timestamp()))


class HoursIngressTest(unittest.TestCase):
    setUp = xml_tests.XmlCurlTest.setUp

    def seed_line(self, *, mode: str = "a", follow: bool = True, company_id: int | None = 1) -> None:
        self.store.upsert_line("acme", line_id=9, kind="sip_trunk", mode=mode, auth_method="ip",
                               provider_host="192.0.2.5", provider_port=5060, auth_username="line_9", auth_password="secret",
                               outbound_format=None, caller_id=None, max_concurrent=2, active=True, is_default_outbound=False,
                               company_id=company_id, routes=[LineRouteRow("+966112223333", "extension", "1001", follow)])

    def render(self, *, mode: str = "a", now: str = "2026-12-14T14:00:00+00:00", **params: str) -> list[tuple[str, str]]:
        import xml.etree.ElementTree as ET

        from pbx_agent.xml_curl import render_xml_curl
        identity = {"Caller-Context": "public", "variable_sip_gateway_name": "t_acme_line_9"} if mode == "a" else {
            "Caller-Context": "tenant_acme", "variable_domain_name": "acme.example.test", "variable_liwan_mode_b_line_id": "9"}
        xml = render_xml_curl({"section": "dialplan", "Caller-Destination-Number": "+966112223333", **identity, **params},
                              settings=self.settings, store=self.store, clock=lambda: datetime.fromisoformat(now).timestamp())
        return [(action.attrib["application"], action.attrib.get("data", "")) for action in ET.fromstring(xml).findall(".//action")]

    def policy(self, **changes: object) -> None:
        from pbx_agent.hours import BusinessHoursRequest
        self.store.upsert_business_hours(BusinessHoursRequest.model_validate(hours_payload(**changes)).snapshot("acme", 1))

    def test_authenticated_sip_and_gateway_share_closed_route_and_accounting(self) -> None:
        self.policy()
        for mode in ("a", "b"):
            with self.subTest(mode=mode):
                self.seed_line(mode=mode)
                actions = self.render(mode=mode)
                self.assertIn(("hangup", "NORMAL_CLEARING"), actions)
                self.assertFalse(any(application == "bridge" for application, _ in actions))
                for marker in ("liwan_tenant_id=acme", "accountcode=acme", "liwan_line_id=9"):
                    self.assertIn(("set", marker), actions)
                self.assertIn(("export", "liwan_direction=in"), actions)
                self.assertIn(("limit", "hash liwan_co_calls acme 15 !USER_BUSY"), actions)

    def test_inbound_identity_is_set_before_concurrency_can_reject(self) -> None:
        self.seed_line()
        self.policy()
        actions = self.render()
        limit_index = next(index for index, action in enumerate(actions) if action[0] == "limit")
        for marker in (("set", "liwan_line_id=9"), ("export", "liwan_direction=in")):
            self.assertLess(actions.index(marker), limit_index)

    def test_open_unconfigured_and_opt_out_keep_original_route(self) -> None:
        self.seed_line()
        self.assertIn(("bridge", "user/1001@acme.example.test"), self.render())
        self.policy()
        self.assertIn(("bridge", "user/1001@acme.example.test"), self.render(now="2026-12-14T06:00:00+00:00"))
        self.seed_line(follow=False, company_id=None)
        self.assertIn(("bridge", "user/1001@acme.example.test"), self.render())

    def test_closed_destination_dispatch_and_cross_company_change_fallback(self) -> None:
        from dataclasses import replace

        from fakes import queue_row
        self.seed_line()
        self.store.set_extension_active("acme", extension="1002", active=True, company_id=1)
        self.policy(closed_destination={"type": "extension", "target": "1002"})
        self.assertIn(("bridge", "user/1002@acme.example.test"), self.render())
        self.store.set_extension_active("acme", extension="1002", active=True, company_id=2)
        self.assertIn(("bridge", "user/1001@acme.example.test"), self.render())
        self.store.upsert_queue(replace(queue_row("acme"), company_id=1))
        self.policy(revision=2, closed_destination={"type": "queue", "target": "4"})
        self.assertIn(("callcenter", "q4@acme.example.test"), self.render())
        self.policy(revision=3, closed_destination={"type": "announcement", "target": "closed"})
        self.assertTrue(any(application == "playback" for application, _ in self.render()))

    def test_ip_ingress_and_untrusted_identity_do_not_bypass_authentication(self) -> None:
        self.seed_line()
        self.policy()
        self.assertIn(("hangup", "NORMAL_CLEARING"), self.render(variable_sip_gateway_name="", variable_sip_network_ip="192.0.2.5"))
        self.assertEqual(self.render(variable_sip_gateway_name="", variable_sip_network_ip="192.0.2.99"), [])
        self.seed_line(mode="b")
        self.assertEqual(self.render(mode="b", variable_domain_name="beta.example.test"), [])

    def test_cleared_policy_preserves_original_route(self) -> None:
        self.seed_line()
        self.policy(closed_destination=None)
        self.assertIn(("bridge", "user/1001@acme.example.test"), self.render())

    def test_same_company_id_in_other_tenant_cannot_apply_policy(self) -> None:
        from pbx_agent.hours import BusinessHoursRequest
        self.seed_line()
        self.store.upsert_business_hours(BusinessHoursRequest.model_validate(hours_payload()).snapshot("beta", 1))
        self.assertIn(("bridge", "user/1001@acme.example.test"), self.render())
