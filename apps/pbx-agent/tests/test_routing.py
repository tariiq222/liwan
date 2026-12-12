"""Personal routing settings stay scoped, revisioned, and separate from agent status."""
from __future__ import annotations

import unittest
import xml.etree.ElementTree as ET

import test_odoo_routes as route_tests
import test_xml_curl as xml_tests
from test_odoo_routes import signed_request


def payload(**changes):
    return {"database": "liwan_acme", "company_id": 1, "revision": 1, "do_not_disturb": True,
            "ring_seconds": 20, "dnd_destination": None, "no_answer_destination": None, **changes}


class RoutingRoutesTest(unittest.TestCase):
    setUp = route_tests.OdooRoutesTest.setUp

    def seed(self):
        for extension in ("1001", "1002"):
            self.store.set_extension_active("acme", extension=extension, active=True, company_id=1)

    def put(self, **changes):
        return signed_request(self.client, "PUT", "/extensions/1001/routing", payload=payload(**changes))

    def test_signed_policy_is_idempotent_and_rejects_stale_or_changed_revision(self):
        self.seed()
        self.assertEqual(self.put().status_code, 200)
        self.assertEqual(self.put().json(), {"synced": True, "revision": 1})
        self.assertEqual(self.put(do_not_disturb=False).status_code, 409)
        self.assertEqual(self.put(revision=2).status_code, 200)
        self.assertEqual(self.put().status_code, 409)
        self.assertTrue(self.store.get_extension_routing("acme", extension="1001").do_not_disturb)
        self.assertIsNone(self.store.get_extension_routing("beta", extension="1001"))

    def test_policy_rejects_inactive_cross_company_self_external_and_cycles(self):
        self.seed()
        self.assertEqual(self.put(company_id=2).status_code, 422)
        self.assertEqual(self.put(dnd_destination={"type": "extension", "target": "1001"}).status_code, 422)
        self.assertEqual(self.put(dnd_destination={"type": "extension", "target": "1003"}).status_code, 422)
        self.assertEqual(self.put(dnd_destination={"type": "external", "target": "+966500000000"}).status_code, 422)
        self.assertEqual(self.put(dnd_destination={"type": "extension", "target": "1002"}).status_code, 200)
        other = signed_request(self.client, "PUT", "/extensions/1002/routing",
                               payload=payload(dnd_destination={"type": "extension", "target": "1001"}))
        self.assertEqual(other.status_code, 422)

    def test_ack_waits_for_switch_dnd_overlay_and_retries_same_revision(self):
        from fakes import queue_row

        from pbx_agent.esl import EslError
        self.seed()
        self.store.upsert_queue(queue_row("acme"))
        command = "callcenter_config agent set status 1001@acme.example.test 'Logged Out'"
        self.esl.answers[command] = EslError("switch unavailable")
        self.assertEqual(self.put().status_code, 502)
        self.assertTrue(self.store.get_extension_routing("acme", extension="1001").do_not_disturb)
        self.esl.answers[command] = "+OK"
        self.assertEqual(self.put().json(), {"synced": True, "revision": 1})

    def test_disable_clears_policy_but_old_revision_cannot_revive_it(self):
        self.seed()
        self.assertEqual(self.put().status_code, 200)
        self.store.set_extension_active("acme", extension="1001", active=False)
        self.store.set_extension_active("acme", extension="1001", active=True, company_id=1)
        self.assertIsNone(self.store.get_extension_routing("acme", extension="1001"))
        self.assertEqual(self.put().status_code, 409)
        self.assertEqual(self.put(revision=2, do_not_disturb=False).status_code, 200)


class RoutingDialplanTest(unittest.TestCase):
    setUp = xml_tests.XmlCurlTest.setUp

    def render(self, destination="1001", **params):
        return xml_tests.render_xml_curl({"section": "dialplan", "Caller-Context": "tenant_acme",
            "variable_domain_name": "acme.example.test", "Caller-Destination-Number": destination,
            "Unique-ID": "11111111-1111-4111-8111-111111111111", **params}, settings=self.settings,
            store=self.store, clock=lambda: self.now)

    def settings_for(self, extension="1001", **changes):
        from pbx_agent.routing import ExtensionRoutingRequest
        self.store.set_extension_active("acme", extension=extension, active=True, company_id=1)
        self.store.upsert_extension_routing(ExtensionRoutingRequest.model_validate(payload(**changes)).snapshot("acme", extension))

    def test_dnd_has_no_bridge_and_dnd_redirect_rings_only_same_company_target(self):
        self.settings_for()
        self.assertNotIn('application="bridge"', self.render())
        self.store.set_extension_active("acme", extension="1002", active=True, company_id=1)
        self.settings_for(revision=2, dnd_destination={"type": "extension", "target": "1002"})
        result = self.render()
        self.assertIn("user/1002@acme.example.test", result)
        self.assertNotIn("user/1001@", result)
        self.settings_for("1002")
        self.assertNotIn('application="bridge"', self.render())

    def test_no_answer_uses_call_bound_continuation_and_only_timeout_can_forward(self):
        from pbx_agent.routing import ROUTING_CONTINUATION
        self.store.set_extension_active("acme", extension="1002", active=True, company_id=1)
        self.settings_for(do_not_disturb=False, ring_seconds=7,
                          no_answer_destination={"type": "extension", "target": "1002"})
        tree = ET.fromstring(self.render())
        sets = [a.get("data") for a in tree.findall(".//action") if a.get("application") == "set"]
        token = next(item.split("=", 1)[1] for item in sets if item.startswith("liwan_routing_token="))
        self.assertIn("call_timeout=7", sets)
        for cause in ("USER_BUSY", "CALL_REJECTED", "NORMAL_CLEARING"):
            self.assertNotIn("user/1002@", self.render(ROUTING_CONTINUATION, variable_liwan_routing_token=token,
                                                     variable_originate_disposition=cause))
        self.assertIn("user/1002@", self.render(ROUTING_CONTINUATION, variable_liwan_routing_token=token,
                                               variable_originate_disposition="NO_ANSWER"))
        self.assertNotIn("user/1002@", self.render(ROUTING_CONTINUATION, variable_liwan_routing_token=token,
                           variable_originate_disposition="NO_ANSWER", **{"Unique-ID": "22222222-2222-4222-8222-222222222222"}))


class RoutingQueueTest(unittest.TestCase):
    """A DND change must never turn available into break or change an active call."""
    import test_callcenter as cc
    setUp = cc.CallCenterTest.setUp
    commands = cc.CallCenterTest.commands
    deliver = cc.CallCenterTest.deliver

    def configure(self, dnd, revision):
        from pbx_agent.routing import ExtensionRoutingRequest
        self.store.set_extension_active("acme", extension="1001", active=True, company_id=1)
        self.store.upsert_extension_routing(ExtensionRoutingRequest.model_validate(
            payload(do_not_disturb=dnd, revision=revision)).snapshot("acme", "1001"))
        self.engine.routing_changed(self.tenant, "1001")

    def test_dnd_survives_registration_reconnect_and_status_updates_without_changing_business_status(self):
        self.configure(True, 1)
        self.assertEqual(self.store.list_agent_statuses("acme"), {"1001": "available"})
        self.assertIn("'Logged Out'", self.commands("callcenter_config agent set status")[-1])
        self.engine.agent_status_requested(self.tenant, "1001", "available")
        self.deliver({"Event-Name": "CUSTOM", "Event-Subclass": "sofia::register",
                      "from-user": "1001", "from-host": "acme.example.test"})
        self.engine.rebuild()
        self.assertFalse(any("'Available'" in command for command in self.commands("callcenter_config agent set status")))
        self.engine.agent_status_requested(self.tenant, "1001", "break")
        self.configure(False, 2)
        self.assertIn("'On Break'", self.commands("callcenter_config agent set status")[-1])
        self.assertFalse(any("uuid_kill" in command or "uuid_transfer" in command for command in self.esl.commands))
        self.assertEqual(self.store.list_agent_statuses("acme"), {"1001": "break"})

    def test_dnd_agents_are_excluded_from_eta_even_if_engine_status_is_stale(self):
        from dataclasses import replace

        from fakes import queue_row
        self.configure(True, 1)
        queue = replace(queue_row("acme"), max_wait_seconds=1800)
        self.esl.answers["callcenter_config agent list"] = (
            "name|status|state\n1001@acme.example.test|Available|Waiting\n+OK\n")
        for index in range(3):
            caller = str(index)
            self.engine._estimates.bridged("acme", 4, caller, now=self.now - 100)
            self.engine._estimates.completed(caller, now=self.now)
        self.assertIsNone(self.engine._estimated_wait_minutes(self.tenant, queue,
                          [{"joined_epoch": str(self.now - 5)}], 1, now=self.now))


class RoutingIngressTest(unittest.TestCase):
    setUp = xml_tests.XmlCurlTest.setUp
    settings_for = RoutingDialplanTest.settings_for
    render = RoutingDialplanTest.render

    def test_dnd_applies_to_both_did_modes_and_closed_hours_destination(self):
        from test_hours import HoursIngressTest

        self.settings_for()
        for mode in ("a", "b"):
            HoursIngressTest.seed_line(self, mode=mode)
            actions = HoursIngressTest.render(self, mode=mode)
            self.assertNotIn("bridge", [application for application, _ in actions])
            self.assertIn(("hangup", "USER_BUSY"), actions)
        self.store.set_extension_active("acme", extension="1002", active=True, company_id=1)
        self.settings_for("1002")
        HoursIngressTest.policy(self, closed_destination={"type": "extension", "target": "1002"})
        self.assertIn(("hangup", "USER_BUSY"), HoursIngressTest.render(self, mode="b"))

    def test_mismatched_ingress_company_cannot_bypass_recipient_dnd(self):
        from test_hours import HoursIngressTest

        self.settings_for()
        HoursIngressTest.seed_line(self, company_id=2)
        actions = HoursIngressTest.render(self)
        self.assertFalse(any(app == "bridge" for app, _ in actions))
        self.assertIn(("hangup", "NORMAL_TEMPORARY_FAILURE"), actions)

    def test_ivr_choice_respects_dnd_and_preserves_answered_caller_recording(self):
        import test_ivr
        from test_ivr import IvrIngressTest

        test_ivr.seed(self.store)
        self.store.set_extension_active("acme", extension="1002", active=True, company_id=1)
        self.settings_for(dnd_destination={"type": "extension", "target": "1002"})
        self.store.upsert_recording_config("acme", policy="always", announce=False)
        IvrIngressTest.activate(self)
        initial = IvrIngressTest.render(self)
        token = next(data.split("=", 1)[1] for app, data in initial if app == "set" and data.startswith("liwan_ivr_token="))
        actions = IvrIngressTest.render(self, mode="b", **{"Caller-Destination-Number": "liwan_ivr_choice",
            "variable_liwan_ivr_token": token, "variable_liwan_ivr_digit": "1"})
        self.assertIn(("bridge", "user/1002@acme.example.test"), actions)
        self.assertIn(("set", "liwan_ivr_extension=1002"), actions)
        self.assertFalse(any(app == "record_session" for app, _ in actions))
        self.assertTrue(any(app == "export" and data.startswith("nolocal:api_on_answer=uuid_record ") for app, data in actions))

    def test_queue_exit_to_dnd_extension_uses_one_personal_redirect_and_denies_external_queue_exit(self):
        from dataclasses import replace

        from fakes import queue_row

        from pbx_agent.routing import ExtensionRoutingRequest
        for ext in ("1001", "1002", "1003"):
            self.store.set_extension_active("acme", extension=ext, active=True, company_id=1)
        self.settings_for(dnd_destination={"type": "extension", "target": "1002"})
        self.store.upsert_extension_routing(ExtensionRoutingRequest.model_validate(payload(do_not_disturb=False,
            no_answer_destination={"type": "extension", "target": "1003"})).snapshot("acme", "1002"))
        self.store.upsert_queue(replace(queue_row("acme"), company_id=1, no_answer_type="extension", no_answer_target="1001"))
        xml = self.render("liwan_noanswer_4", variable_liwan_queue_id="4")
        self.assertIn("user/1002@", xml)
        self.assertNotIn("user/1001@", xml)
        self.assertNotIn("liwan_personal_no_answer", xml)
        self.assertIn("liwan_personal_redirect=true", xml)
        self.store.upsert_queue(replace(queue_row("acme"), company_id=1,
                                       no_answer_type="external", no_answer_target="+966501234567"))
        xml = self.render("liwan_noanswer_4", variable_liwan_queue_id="4", variable_liwan_personal_redirect="true")
        self.assertIn("CALL_REJECTED", xml)
        self.assertNotIn('application="bridge"', xml)


class RoutingEventsTest(unittest.TestCase):
    def test_private_timeout_continuation_is_not_a_business_dialed_number(self):
        from pbx_agent.events import esl_call_event
        from pbx_agent.routing import ROUTING_CONTINUATION
        call = esl_call_event({"Event-Name": "CHANNEL_HANGUP_COMPLETE",
            "Unique-ID": "11111111-1111-4111-8111-111111111111", "Caller-Context": "tenant_acme",
            "Caller-Destination-Number": ROUTING_CONTINUATION}, database="liwan_acme", now=1700000000)["call"]
        self.assertIsNone(call["dialed_exten"])


class RoutingGraphTest(unittest.TestCase):
    def test_shared_descendants_are_validated_once_without_weakening_cycle_rejection(self):
        from fakes import FakeCellStore

        from pbx_agent.routing import ExtensionRoutingRequest

        class CountingStore(FakeCellStore):
            routing_reads = 0

            def get_extension_routing(self, tenant_id, *, extension):
                self.routing_reads += 1
                return super().get_extension_routing(tenant_id, extension=extension)

        store = CountingStore()
        for number in range(1001, 1012):
            extension = str(number)
            store.set_extension_active("acme", extension=extension, active=True, company_id=1)
            destination = None if number == 1011 else {"type": "extension", "target": str(number + 1)}
            store.routing[("acme", extension)] = ExtensionRoutingRequest.model_validate(payload(
                dnd_destination=destination, no_answer_destination=destination)).snapshot("acme", extension)
            store.routing_cleared.discard(("acme", extension))
        source = store.routing[("acme", "1001")]
        source = ExtensionRoutingRequest.model_validate({**source.policy.model_dump(), "revision": 2}).snapshot("acme", "1001")
        store.upsert_extension_routing(source)
        self.assertEqual(store.routing[("acme", "1001")], source)
        self.assertLessEqual(store.routing_reads, 11)
