"""IVR snapshots and local ingress: tenant isolation, safe media and call continuations."""
from __future__ import annotations

import base64
import io
import os
import unittest
import wave
import xml.etree.ElementTree as ET
from unittest.mock import patch

import test_odoo_routes as route_tests
import test_xml_curl as xml_tests
from fakes import LineRouteRow
from test_hours import hours_payload
from test_odoo_routes import signed_request

CALL_ID = "12345678-1234-1234-1234-123456789abc"


def wav_bytes(*, rate=8000, channels=1, frames=800):
    target = io.BytesIO()
    with wave.open(target, "wb") as output:
        output.setnchannels(channels)
        output.setsampwidth(2)
        output.setframerate(rate)
        output.writeframes(b"\0\0" * frames * channels)
    return target.getvalue()


def ivr_payload(**changes):
    return {
        "database": "liwan_acme", "revision": 1,
        "menus": [{"key": "main", "prompt_id": 1, "timeout_seconds": 3, "attempts": 2,
                   "options": [{"digit": "1", "destination": {"type": "extension", "target": "1001"}}],
                   "fallback": {"type": "hangup", "target": None}}],
        "bindings": [{"line_id": 9, "did": "+966112223333", "menu_key": "main"}],
        "closed_prompt_id": None,
        "prompts": [{"id": 1, "content_base64": base64.b64encode(wav_bytes()).decode()}],
        **changes,
    }


def seed(store, mode="a", follow=False):
    store.set_extension_active("acme", extension="1001", active=True, company_id=1)
    store.upsert_line("acme", line_id=9, kind="sip_trunk", mode=mode, auth_method="ip", provider_host="192.0.2.5",
                      provider_port=5060, auth_username="line_9", auth_password="secret", outbound_format=None,
                      caller_id=None, max_concurrent=2, active=True, is_default_outbound=False, company_id=1,
                      routes=[LineRouteRow("+966112223333", "extension", "1001", follow)])


class IvrRoutesTest(unittest.TestCase):
    setUp = route_tests.OdooRoutesTest.setUp

    def put(self, payload=None, **kwargs):
        return signed_request(self.client, "PUT", "/routing/ivr/1", payload=payload or ivr_payload(), **kwargs)

    def test_binding_limit_matches_odoo_and_browser_contracts(self):
        from pydantic import ValidationError

        from pbx_agent.ivr import IvrRequest
        for count in (501, 1000):
            payload = ivr_payload(bindings=[{"line_id": 9, "did": f"+96611{index:07d}", "menu_key": "main"} for index in range(count)])
            self.assertEqual(len(IvrRequest.model_validate(payload).bindings), count)
        with self.assertRaises(ValidationError):
            bindings = [{"line_id": 9, "did": f"+96611{index:07d}", "menu_key": "main"} for index in range(1001)]
            IvrRequest.model_validate(ivr_payload(bindings=bindings))

    def test_signed_snapshot_revisions_and_withdrawal(self):
        seed(self.store)
        self.assertEqual(self.put().json(), {"applied": True, "revision": 1, "company_id": 1})
        self.assertEqual(self.put().json(), {"applied": False, "revision": 1, "company_id": 1})
        self.assertEqual(self.put(ivr_payload(revision=2, menus=[], bindings=[], prompts=[])).json(),
                         {"applied": True, "revision": 2, "company_id": 1})
        self.assertEqual(self.put().json(), {"applied": False, "revision": 2, "company_id": 1})
        self.assertEqual(self.store.get_ivr("acme", company_id=1).menus, ())
        self.assertIsNone(self.store.get_ivr("beta", company_id=1))

    def test_auth_company_and_binding_ownership(self):
        seed(self.store)
        self.assertEqual(self.put(key=b"wrong").status_code, 401)
        self.assertEqual(self.put(ivr_payload(database="liwan_beta")).status_code, 403)
        self.store.set_extension_active("acme", extension="1001", active=True, company_id=2)
        self.assertEqual(self.put().status_code, 422)
        seed(self.store)
        self.store.lines[("acme", 9)] = __import__("dataclasses").replace(self.store.lines[("acme", 9)], company_id=2)
        self.assertEqual(self.put().status_code, 422)
        seed(self.store)
        payload = ivr_payload()
        payload["bindings"][0]["did"] = "+966112223334"
        self.assertEqual(self.put(payload).status_code, 422)

    def test_bad_media_and_references_leave_previous_active_snapshot(self):
        seed(self.store)
        self.assertEqual(self.put().status_code, 200)
        for audio in (b"not audio", wav_bytes(rate=16000), wav_bytes(channels=2), wav_bytes(frames=960001)):
            with self.subTest(audio_size=len(audio)):
                response = self.put(ivr_payload(revision=2, prompts=[{"id": 1, "content_base64": base64.b64encode(audio).decode()}]))
                self.assertEqual(response.status_code, 422)
        for change in ({"prompts": []}, {"closed_prompt_id": 99}, {"menus": []},
                       {"prompts": [{"id": 2, "content_base64": base64.b64encode(wav_bytes()).decode()}]}):
            self.assertEqual(self.put(ivr_payload(revision=2, **change)).status_code, 422)
        self.assertEqual(self.store.get_ivr("acme", company_id=1).revision, 1)

    def test_body_limit_and_media_storage_failure_preserve_previous(self):
        seed(self.store)
        self.assertEqual(self.put().status_code, 200)
        response = signed_request(self.client, "PUT", "/routing/ivr/1", raw_body=b" " * (16 * 1024 * 1024 + 1))
        self.assertEqual(response.status_code, 413)
        with patch("pbx_agent.ivr.PromptMedia.stage", side_effect=OSError("disk full")):
            self.assertEqual(self.put(ivr_payload(revision=2)).status_code, 502)
        self.assertEqual(self.store.get_ivr("acme", company_id=1).revision, 1)

    def test_duplicate_options_bindings_unknown_menu_and_external_targets_rejected(self):
        seed(self.store)
        cases = []
        for field in ("menus", "bindings", "prompts"):
            payload = ivr_payload()
            payload[field] *= 2
            cases.append(payload)
        payload = ivr_payload()
        payload["menus"][0]["options"] *= 2
        cases.append(payload)
        payload = ivr_payload()
        payload["menus"][0]["fallback"] = {"type": "external", "target": "+966500000000"}
        cases.append(payload)
        payload = ivr_payload()
        payload["bindings"][0]["menu_key"] = "missing"
        cases.append(payload)
        for payload in cases:
            self.assertEqual(self.put(payload).status_code, 422)


class IvrIngressTest(unittest.TestCase):
    setUp = xml_tests.XmlCurlTest.setUp

    def activate(self, **changes):
        from pbx_agent.ivr import IvrRequest, PromptMedia
        body = IvrRequest.model_validate(ivr_payload(**changes))
        row = body.snapshot("acme", 1)
        PromptMedia(self.settings.ivr_media_dir).stage(row, prompts=body.prompts)
        self.store.upsert_ivr(row)

    def render(self, mode="a", **params):
        from pbx_agent.xml_curl import render_xml_curl
        identity = {"Caller-Context": "public", "variable_sip_gateway_name": "t_acme_line_9"} if mode == "a" else {
            "Caller-Context": "tenant_acme", "variable_domain_name": "acme.example.test", "variable_liwan_mode_b_line_id": "9"}
        xml = render_xml_curl({"section": "dialplan", "Caller-Destination-Number": "+966112223333",
                               "Unique-ID": CALL_ID, **identity, **params}, settings=self.settings, store=self.store,
                              clock=lambda: self.now, sound_available=lambda _: True)
        return [(action.attrib["application"], action.attrib.get("data", "")) for action in ET.fromstring(xml).findall(".//action")]

    def continuation(self, actions, digit="1", **params):
        token = next(data.split("=", 1)[1] for app, data in actions if app == "set" and data.startswith("liwan_ivr_token="))
        return self.render(mode="b", **{"Caller-Destination-Number": "liwan_ivr_choice", "variable_liwan_ivr_token": token,
                                        "variable_liwan_ivr_digit": digit, **params})

    def test_both_authenticated_modes_collect_locally_and_route_one_digit(self):
        for mode in ("a", "b"):
            seed(self.store, mode=mode)
            self.activate(revision=1 if mode == "a" else 2)
            actions = self.render(mode)
            self.assertIn(("set", "liwan_auto_answered=true"), actions)
            collect = next(data for app, data in actions if app == "play_and_get_digits")
            self.assertTrue(collect.startswith("1 1 2 3000 # "))
            self.assertIn(" liwan_ivr_digit ^[1]$", collect)
            self.assertFalse(any(app in {"bridge", "record_session"} for app, _ in actions))
            selected = self.continuation(actions)
            self.assertIn(("bridge", "user/1001@acme.example.test"), selected)
            self.assertIn(("set", "liwan_line_id=9"), selected)
            self.assertIn(("export", "liwan_direction=in"), selected)
            for digit in ("", "9", "#"):
                self.assertIn(("hangup", "NORMAL_CLEARING"), self.continuation(actions, digit))

    def test_two_queue_options_and_extension_share_authenticated_continuation(self):
        from dataclasses import replace

        from fakes import queue_row
        seed(self.store)
        self.store.upsert_queue(replace(queue_row("acme"), company_id=1))
        self.store.upsert_queue(replace(queue_row("acme"), queue_id=5, number="2002", company_id=1))
        menu = ivr_payload()["menus"][0]
        menu["options"] = [{"digit": digit, "destination": {"type": kind, "target": target}}
                           for digit, kind, target in (("1", "queue", "4"), ("2", "queue", "5"), ("3", "extension", "1001"))]
        self.activate(menus=[menu])
        actions = self.render()
        self.assertFalse(any(data.startswith("liwan_queue_joined_epoch=") for _, data in actions))
        self.assertIn(("callcenter", "q4@acme.example.test"), self.continuation(actions, "1"))
        self.assertIn(("callcenter", "q5@acme.example.test"), self.continuation(actions, "2"))
        self.assertIn(("bridge", "user/1001@acme.example.test"), self.continuation(actions, "3"))
        self.activate(revision=2, bindings=[])
        self.assertIn(("bridge", "user/1001@acme.example.test"), self.render())
        self.assertFalse(any(app == "play_and_get_digits" for app, _ in self.render()))

    def test_hours_decision_precedes_menu_and_closed_prompt(self):
        from pbx_agent.hours import BusinessHoursRequest
        seed(self.store, follow=True)
        self.activate(closed_prompt_id=1)
        self.store.upsert_business_hours(BusinessHoursRequest.model_validate(hours_payload(weekly=[])).snapshot("acme", 1))
        actions = self.render()
        self.assertTrue(any(app == "playback" and data.endswith(".wav") for app, data in actions))
        self.assertFalse(any(app == "play_and_get_digits" for app, _ in actions))
        self.assertIn(("hangup", "NORMAL_CLEARING"), actions)
        seed(self.store, follow=False)
        self.assertTrue(any(app == "play_and_get_digits" for app, _ in self.render()))

    def test_stock_closed_announcement_marks_automatic_answer_without_custom_media(self):
        from pbx_agent.hours import BusinessHoursRequest
        seed(self.store, follow=True)
        self.store.upsert_business_hours(BusinessHoursRequest.model_validate(hours_payload(
            weekly=[], closed_destination={"type": "announcement", "target": "closed"})).snapshot("acme", 1))
        actions = self.render()
        self.assertIn(("set", "liwan_auto_answered=true"), actions)
        self.assertLess(actions.index(("set", "liwan_auto_answered=true")), next(i for i, action in enumerate(actions) if action[0] == "answer"))

    def test_private_continuation_cannot_be_dialed_or_replayed_on_other_call_or_tenant(self):
        seed(self.store)
        self.activate()
        actions = self.render()
        self.assertEqual(self.render("b", **{"Caller-Destination-Number": "liwan_ivr_choice"}), [])
        self.assertEqual(self.continuation(actions, **{"Unique-ID": "different-call"}), [])
        self.assertEqual(self.continuation(actions, variable_domain_name="beta.example.test"), [])
        token = next(data for app, data in actions if data.startswith("liwan_ivr_token="))
        self.assertEqual(self.continuation(actions, variable_liwan_ivr_token=token.split("=", 1)[1] + "x"), [])

    def test_missing_media_uses_menu_fallback_and_destination_change_fails_closed(self):
        seed(self.store)
        self.activate()
        actions = self.render()
        for path in self.settings.ivr_media_dir.rglob("*.wav"):
            path.unlink()
        missing = self.render()
        self.assertIn(("hangup", "NORMAL_CLEARING"), missing)
        self.assertFalse(any(app == "play_and_get_digits" for app, _ in missing))
        self.store.set_extension_active("acme", extension="1001", active=True, company_id=2)
        self.assertFalse(any(app == "bridge" for app, _ in self.continuation(actions)))

    def test_activation_keeps_inflight_selection_and_audio_then_collects_retired_media(self):
        from pbx_agent.ivr import PromptMedia
        seed(self.store)
        self.activate()
        actions = self.render()
        old_media = next(self.settings.ivr_media_dir.rglob("*.wav"))
        os.utime(old_media, (self.now, self.now))
        self.activate(revision=2, menus=[], bindings=[], prompts=[])
        self.assertTrue(old_media.exists())
        self.assertIn(("bridge", "user/1001@acme.example.test"), self.continuation(actions))
        media = PromptMedia(self.settings.ivr_media_dir)
        media.sweep(self.store, "acme", now=self.now)
        self.assertTrue(old_media.exists())
        media.sweep(self.store, "acme", now=self.now + 3601)
        self.assertFalse(old_media.exists())


class IvrEventsTest(unittest.TestCase):
    def esl(self, name, **variables):
        from pbx_agent.events import esl_call_event
        return esl_call_event({"Event-Name": name, "Unique-ID": CALL_ID, "Caller-Context": "tenant_acme",
                               "Event-Date-Timestamp": "1700000020000000", "Caller-Destination-Number": "liwan_ivr_choice",
                               "variable_liwan_auto_answered": "true", "variable_liwan_direction": "in",
                               "variable_liwan_line_id": "9", "variable_liwan_inbound_did": "+966112223333",
                               **{"variable_" + key: value for key, value in variables.items()}},
                              database="liwan_acme", now=1700000020)

    def cdr(self, **changes):
        from pbx_agent.events import cdr_call_event
        return cdr_call_event({"variables": {"uuid": CALL_ID, "start_epoch": "1700000000", "answer_epoch": "1700000001",
                                              "end_epoch": "1700000030", "liwan_auto_answered": "true",
                                              "liwan_direction": "in", "liwan_line_id": "9",
                                              "liwan_inbound_did": "+966112223333", "destination_number": "liwan_ivr_choice",
                                              **changes}}, database="liwan_acme", now=1700000030)

    def test_auto_answer_does_not_count_as_employee_answer(self):
        self.assertIsNone(self.esl("CHANNEL_ANSWER"))
        ended = self.esl("CHANNEL_HANGUP_COMPLETE")["call"]
        self.assertIsNone(ended["answered_at"])
        self.assertEqual(ended["dialed_exten"], "+966112223333")
        recovered = self.cdr()["call"]
        self.assertIsNone(recovered["answered_at"])
        self.assertEqual(recovered["dialed_exten"], "+966112223333")

    def test_human_bridge_is_answer_in_both_live_and_cdr_paths(self):
        live = self.esl("CHANNEL_BRIDGE", bridge_uepoch="1700000020000000", bridge_epoch="1700000020",
                        liwan_ivr_extension="1001")["call"]
        recovered = self.cdr(bridge_uepoch="1700000020000000", liwan_ivr_extension="1001")["call"]
        self.assertEqual(live["answered_at"], "2023-11-14T22:13:40Z")
        self.assertEqual(recovered["answered_at"], live["answered_at"])
        self.assertEqual(recovered["connected_number"], "1001")
        self.assertEqual(live["linkedid"], CALL_ID)

    def test_extension_b_leg_does_not_create_duplicate_call(self):
        self.assertIsNone(self.esl("CHANNEL_CREATE", liwan_ivr_parent_uuid=CALL_ID))
        self.assertIsNone(self.esl("CHANNEL_ANSWER", liwan_ivr_parent_uuid=CALL_ID))
        self.assertIsNone(self.cdr(liwan_ivr_parent_uuid=CALL_ID))

    def test_queue_wait_and_answer_still_use_queue_join_and_agent_bridge(self):
        self.assertIsNone(self.esl("CHANNEL_BRIDGE", liwan_queue_id="4"))
        queued = self.cdr(liwan_queue_id="4", liwan_queue_joined_epoch="1700000010",
                          cc_queue_answered_epoch="1700000020", cc_agent_bridged="true", liwan_answered_extension="1001")["call"]
        self.assertEqual(queued["wait_seconds"], 20)
        self.assertEqual(queued["answered_at"], "2023-11-14T22:13:40Z")


class IvrRecordingTest(unittest.TestCase):
    setUp = IvrIngressTest.setUp
    activate = IvrIngressTest.activate
    render = IvrIngressTest.render
    continuation = IvrIngressTest.continuation

    def test_ivr_extension_records_only_on_answer_and_never_records_prompt(self):
        self.store.upsert_recording_config("acme", policy="always", announce=True)
        seed(self.store)
        self.activate()
        actions = self.render()
        self.assertFalse(any(app == "record_session" for app, _ in actions))
        choice = self.continuation(actions)
        self.assertFalse(any(app == "record_session" for app, _ in choice))
        self.assertTrue(any(app == "export" and data.startswith("nolocal:api_on_answer=uuid_record ") for app, data in choice))
        self.assertIn(("export", "nolocal:liwan_ivr_parent_uuid=${uuid}"), choice)
        self.assertIn(("set", "liwan_ivr_extension=1001"), choice)


class IvrDedicatedTenantTest(unittest.TestCase):
    def test_dedicated_database_name_with_underscore_is_valid_tenant_identity(self):
        from pbx_agent.ivr import IvrRequest
        snapshot = IvrRequest.model_validate(ivr_payload(database="liwan_local")).snapshot("liwan_local", 1)
        self.assertEqual(snapshot.tenant_id, "liwan_local")


class IvrLifecycleTest(unittest.TestCase):
    def test_tenant_purge_removes_prompts_and_snapshot_only_for_target(self):
        from test_admin_routes import ADMIN_TOKEN, ADMIN_TOKEN_HEADER, AdminTenantPurgeTests

        from pbx_agent.ivr import IvrRequest, PromptMedia
        helper = AdminTenantPurgeTests()
        helper.setUp()
        self.addCleanup(helper.tearDown)
        settings, store, _, _, client = helper._build()
        media = PromptMedia(settings.ivr_media_dir)
        for tenant in ("acme", "beta"):
            body = IvrRequest.model_validate(ivr_payload(database="liwan_" + tenant))
            row = body.snapshot(tenant, 1)
            store.upsert_ivr(row)
            media.stage(row, prompts=body.prompts)
        response = client.delete("/internal/tenants/acme?database=liwan_acme", headers={ADMIN_TOKEN_HEADER: ADMIN_TOKEN})
        self.assertEqual(response.status_code, 200)
        self.assertFalse((settings.ivr_media_dir / "acme").exists())
        self.assertTrue((settings.ivr_media_dir / "beta").is_dir())
        self.assertIsNone(store.get_ivr("acme", company_id=1))
        self.assertIsNotNone(store.get_ivr("beta", company_id=1))

    def test_symlink_tenant_directory_is_never_written(self):
        import tempfile
        from pathlib import Path

        from pbx_agent.ivr import IvrRequest, PromptMedia
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            (directory / "media").mkdir()
            (directory / "outside").mkdir()
            (directory / "media/acme").symlink_to(directory / "outside", target_is_directory=True)
            body = IvrRequest.model_validate(ivr_payload())
            with self.assertRaises(ValueError):
                PromptMedia(directory / "media").stage(body.snapshot("acme", 1), prompts=body.prompts)
            self.assertEqual(list((directory / "outside").iterdir()), [])


class IvrSafetyTimerTest(unittest.TestCase):
    setUp = IvrIngressTest.setUp
    activate = IvrIngressTest.activate
    render = IvrIngressTest.render
    continuation = IvrIngressTest.continuation

    def test_menu_has_bounded_transport_timeout_cancelled_before_destination(self):
        seed(self.store)
        self.activate()
        actions = self.render()
        timers = [data for app, data in actions if app == "set" and data.startswith("liwan_ivr_safety_timer=${sched_api(+")]
        self.assertEqual(len(timers), 1)
        seconds = int(timers[0].split("(+", 1)[1].split()[0])
        self.assertGreaterEqual(seconds, 2 * (3 + 0.1))
        self.assertLessEqual(seconds, 20)
        choice = self.continuation(actions)
        self.assertIn(("sched_cancel", "liwan_ivr_${uuid}"), choice)
        self.assertLess(choice.index(("sched_cancel", "liwan_ivr_${uuid}")), next(i for i, action in enumerate(choice) if action[0] == "bridge"))


class IvrPublicationTest(unittest.TestCase):
    setUp = xml_tests.XmlCurlTest.setUp

    def test_tenant_purge_started_during_staging_blocks_revision_commit(self):
        from pbx_agent.ivr import IvrRequest, IvrTenantPurged, PromptMedia
        body = IvrRequest.model_validate(ivr_payload())
        row = body.snapshot("acme", 1)
        media = PromptMedia(self.settings.ivr_media_dir)
        checks = iter((False, True))
        with self.assertRaises(IvrTenantPurged):
            media.publish(self.store, row, prompts=body.prompts, is_purged=lambda _: next(checks))
        self.assertIsNone(self.store.get_ivr("acme", company_id=1))

    def test_purge_waits_for_the_tenant_publication_lock(self):
        from concurrent.futures import ThreadPoolExecutor, TimeoutError

        from pbx_agent.ivr import IvrRequest, PromptMedia
        body = IvrRequest.model_validate(ivr_payload())
        row = body.snapshot("acme", 1)
        media = PromptMedia(self.settings.ivr_media_dir)
        media.stage(row, prompts=body.prompts)
        with ThreadPoolExecutor(max_workers=1) as executor:
            with media.lock("acme"):
                purging = executor.submit(PromptMedia(self.settings.ivr_media_dir).purge, "acme")
                with self.assertRaises(TimeoutError):
                    purging.result(timeout=0.05)
                self.assertTrue((self.settings.ivr_media_dir / "acme").is_dir())
            self.assertEqual(purging.result(timeout=1), 1)
        self.assertFalse((self.settings.ivr_media_dir / "acme").exists())
