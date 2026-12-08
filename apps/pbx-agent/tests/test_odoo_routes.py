"""The private routes Odoo calls on pbx-agent (design 4.1, 4.4, 12.6).

Every route requires reverse-direction HMAC-SHA256 authentication (``X-Liwan-Telephony-Timestamp``,
``X-Liwan-Telephony-Signature`` and ``X-Liwan-Telephony-Database``). Raw ``X-Liwan-Key`` is no longer accepted.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import json
import logging
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import quote

from fakes import AriRequest, FakeAri, FakePbxStore
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pbx_agent.app import create_app  # noqa: E402
from pbx_agent.ari import AriClient  # noqa: E402
from pbx_agent.ingest import LIVE_LEG_WINDOW_SECONDS, AriIngest  # noqa: E402
from pbx_agent.queue import EventQueue  # noqa: E402
from pbx_agent.settings import Settings  # noqa: E402
from pbx_agent.signing import (  # noqa: E402
    DATABASE_HEADER,
    EVENT_SIGNATURE_HEADER,
    EVENT_TIMESTAMP_HEADER,
    reverse_headers,
    verify_recording_token,
)

KEY = bytes.fromhex("cd" * 32)
OTHER = bytes.fromhex("ef" * 32)
TURN_SECRET = "t" * 32
NOW = 1700000000


def make_settings(tmp: Path) -> Settings:
    recordings = tmp / "monitor"
    recordings.mkdir(exist_ok=True)
    return Settings(
        ari_url="http://ari.test:8088/ari",
        ari_username="liwan",
        ari_password="secret",
        pbx_db_url="postgresql://pbx:secret@pbx-db:5432/telephony_pbx",
        database="liwan_acme",
        events_key=bytes.fromhex("ab" * 32),
        reverse_key=KEY,
        recordings_dir=recordings,
        recordings_min_free_bytes=0,
        odoo_events_url="http://odoo.test/api/v1/telephony/events",
        listen_host="127.0.0.1",
        listen_port=8601,
        queue_path=tmp / "queue.sqlite3",
        reconcile_seconds=300,
        public_host="acme.example.test",
        cel_path=tmp / "cel.csv",
        inbound_context="from-trunk",
        line_endpoint=None,
        public_ws_url="wss://acme.example.test/ws",
        stun_url="stun:stun.example.test:3478",
        turn_url="turns:turn.example.test:5349",
        turn_secret=TURN_SECRET,
        session_seconds=120,
        session_overlap_seconds=30,
        pjsip_transport="transport-ws",
        pjsip_context="from-extension",
        sip_host="sip.acme.example.test",
        sip_port=5062,
        static_address="192.0.2.10",
    )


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


class RoutesTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = mock.patch("pbx_agent.app.AriListener.run_forever", side_effect=lambda stop: stop.wait())
        patcher.start()
        self.addCleanup(patcher.stop)
        self.root = Path(self.tmp.name)
        self.now = float(NOW)
        self.settings = make_settings(self.root)
        self.ari = FakeAri()
        self.store = FakePbxStore()
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        app = create_app(self.settings, AriClient(self.ari), pbx_store=self.store, clock=lambda: self.now)
        self.client = stack.enter_context(TestClient(app))

    def test_unauthenticated_and_legacy_x_liwan_key_requests_are_refused(self) -> None:
        payload = {"extension": "101", "database": "liwan_acme"}
        # Missing headers -> 401
        answer = self.client.post("/registration", json=payload)
        self.assertEqual(answer.status_code, 401)
        # Legacy X-Liwan-Key -> 401 (no parallel legacy path)
        legacy = self.client.post("/registration", json=payload, headers={"X-Liwan-Key": KEY.hex()})
        self.assertEqual(legacy.status_code, 401)
        self.assertEqual(self.store.calls, [])
        self.assertEqual(self.ari.requests, [])

    def test_bad_signature_wrong_key_and_stale_or_future_timestamp_return_401(self) -> None:
        payload = {"extension": "101", "database": "liwan_acme"}
        # Wrong key
        self.assertEqual(signed_request(self.client, "POST", "/registration", payload=payload, key=OTHER).status_code, 401)
        # Bad signature
        self.assertEqual(
            signed_request(
                self.client,
                "POST",
                "/registration",
                payload=payload,
                extra_headers={EVENT_SIGNATURE_HEADER: "0" * 64},
            ).status_code,
            401,
        )
        # Stale (>300s) and future (>300s) timestamps
        self.assertEqual(signed_request(self.client, "POST", "/registration", payload=payload, timestamp=NOW - 301).status_code, 401)
        self.assertEqual(signed_request(self.client, "POST", "/registration", payload=payload, timestamp=NOW + 301).status_code, 401)
        # Missing database header -> 401
        raw = json.dumps(payload).encode("utf-8")
        headers = reverse_headers(KEY, method="POST", path="/registration", body=raw, database="liwan_acme", timestamp=NOW)
        del headers[DATABASE_HEADER]
        self.assertEqual(self.client.post("/registration", content=raw, headers=headers).status_code, 401)
        # Signed for wrong path -> 401
        wrong_path_headers = reverse_headers(KEY, method="POST", path="/extensions/101", body=raw, database="liwan_acme", timestamp=NOW)
        self.assertEqual(self.client.post("/registration", content=raw, headers=wrong_path_headers).status_code, 401)
        self.assertEqual(self.store.calls, [])

    def test_valid_signature_with_wrong_database_returns_403(self) -> None:
        # Wrong header database
        ans_header = signed_request(
            self.client,
            "POST",
            "/registration",
            payload={"extension": "101", "database": "liwan_acme"},
            database="liwan_other",
        )
        self.assertEqual(ans_header.status_code, 403)
        # Wrong body database (even when header matches)
        ans_body = signed_request(
            self.client,
            "POST",
            "/registration",
            payload={"extension": "101", "database": "liwan_other"},
            database="liwan_acme",
        )
        self.assertEqual(ans_body.status_code, 403)
        # Bodyless DELETE with wrong header database
        ans_del = signed_request(self.client, "DELETE", "/registration/101", database="liwan_other")
        self.assertEqual(ans_del.status_code, 403)
        self.assertEqual(self.store.calls, [])

    def test_extension_validation_enforced_everywhere(self) -> None:
        for bad_ext in ("1", "12345678901", "10-01", "abc", "١٠١"):
            encoded = quote(bad_ext, safe="")
            self.assertEqual(
                signed_request(self.client, "POST", "/registration", payload={"extension": bad_ext, "database": "liwan_acme"}).status_code,
                422,
            )
            self.assertEqual(
                signed_request(self.client, "DELETE", f"/registration/{encoded}").status_code,
                422,
            )
            self.assertEqual(
                signed_request(self.client, "PUT", f"/extensions/{encoded}", payload={"database": "liwan_acme", "active": True}).status_code,
                422,
            )
            self.assertEqual(
                signed_request(self.client, "DELETE", f"/extensions/{encoded}").status_code,
                422,
            )
        self.assertEqual(self.store.calls, [])

    def test_registration_rotates_with_overlap_and_returns_turn_rest_credentials(self) -> None:
        first = signed_request(self.client, "POST", "/registration", payload={"extension": "101", "database": "liwan_acme"})
        self.assertEqual(first.status_code, 200, first.text)
        body1 = first.json()
        self.assertEqual(body1["ws_url"], "wss://acme.example.test/ws")
        self.assertEqual(body1["extension"], "101")
        self.assertRegex(body1["auth_username"], r"^101-[0-9a-f]{8}$")
        self.assertEqual(body1["expires_in_seconds"], 120)
        self.assertEqual(len(body1["ice_servers"]), 2)
        self.assertEqual(body1["ice_servers"][0], {"urls": "stun:stun.example.test:3478"})
        turn = body1["ice_servers"][1]
        self.assertEqual(turn["urls"], "turns:turn.example.test:5349")
        self.assertEqual(turn["username"], f"{NOW + 300}:101")
        expected_cred = base64.b64encode(
            hmac.new(TURN_SECRET.encode("utf-8"), f"{NOW + 300}:101".encode(), hashlib.sha1).digest()
        ).decode("ascii")
        self.assertEqual(turn["credential"], expected_cred)

        # Second registration 10s later keeps both auths during overlap window.
        self.now = float(NOW + 10)
        second = signed_request(
            self.client,
            "POST",
            "/registration",
            payload={"extension": "101", "database": "liwan_acme"},
            timestamp=NOW + 10,
        )
        self.assertEqual(second.status_code, 200, second.text)
        body2 = second.json()
        self.assertNotEqual(body1["password"], body2["password"])
        self.assertNotEqual(body1["auth_username"], body2["auth_username"])
        id1 = body1["auth_username"].replace("-", "_")
        id2 = body2["auth_username"].replace("-", "_")
        self.assertEqual(self.store.endpoints["101"]["auth"], f"{id2},{id1}")
        self.assertEqual(self.store.endpoints["101"]["from_domain"], "acme.example.test")
        self.assertEqual(self.store.endpoints["101"]["callerid"], "Extension 101 <101>")
        # No ARI dynamic config writes were sent.
        self.assertEqual(self.ari.requests, [])

    def test_pbx_db_failure_returns_502_without_password(self) -> None:
        failing_store = FakePbxStore(fail_on={"upsert_extension_session", "delete_extension"})
        app = create_app(self.settings, AriClient(self.ari), pbx_store=failing_store, clock=lambda: self.now)
        with TestClient(app) as failing_client:
            answer = signed_request(failing_client, "POST", "/registration", payload={"extension": "101", "database": "liwan_acme"})
            self.assertEqual(answer.status_code, 502)
            self.assertNotIn("password", answer.text)
            self.assertEqual(signed_request(failing_client, "DELETE", "/registration/101").status_code, 502)
            self.assertEqual(
                signed_request(failing_client, "PUT", "/extensions/101", payload={"database": "liwan_acme", "active": False}).status_code,
                502,
            )
            self.assertEqual(signed_request(failing_client, "DELETE", "/extensions/101").status_code, 502)
        self.assertEqual(failing_store.auths, {})
        self.assertEqual(failing_store.endpoints, {})

    def test_delete_registration_revokes_all_sessions_and_is_idempotent(self) -> None:
        reg1 = signed_request(self.client, "POST", "/registration", payload={"extension": "101", "database": "liwan_acme"}).json()
        reg2 = signed_request(self.client, "POST", "/registration", payload={"extension": "101", "database": "liwan_acme"}).json()
        id1 = reg1["auth_username"].replace("-", "_")
        id2 = reg2["auth_username"].replace("-", "_")
        self.store.calls.clear()

        revoked = signed_request(self.client, "DELETE", "/registration/101")
        self.assertEqual(revoked.status_code, 200, revoked.text)
        self.assertEqual(revoked.json(), {"revoked": True, "extension": "101"})
        self.assertEqual(
            self.store.calls,
            [("delete_extension", {"extension": "101", "auth_ids": [id2, id1]})],
        )
        self.assertEqual(self.store.endpoints, {})
        self.assertEqual(self.store.aors, {})
        self.assertEqual(self.store.auths, {})

        # Idempotent when repeated on an already-deleted extension.
        self.store.calls.clear()
        again = signed_request(self.client, "DELETE", "/registration/101")
        self.assertEqual(again.status_code, 200)
        self.assertEqual(again.json(), {"revoked": True, "extension": "101"})
        self.assertEqual(self.store.calls, [("delete_extension", {"extension": "101", "auth_ids": []})])

    def test_put_and_delete_extensions_lifecycle(self) -> None:
        # PUT active=true validates without writing any open password to pbx-db.
        enabled = signed_request(self.client, "PUT", "/extensions/101", payload={"database": "liwan_acme", "active": True})
        self.assertEqual(enabled.status_code, 200, enabled.text)
        self.assertEqual(enabled.json(), {"extension": "101", "active": True})
        self.assertEqual(self.store.calls, [])

        # Issue a session, then PUT active=false disables and deletes PJSIP rows.
        reg = signed_request(self.client, "POST", "/registration", payload={"extension": "101", "database": "liwan_acme"}).json()
        auth_id = reg["auth_username"].replace("-", "_")
        self.store.calls.clear()

        disabled = signed_request(self.client, "PUT", "/extensions/101", payload={"database": "liwan_acme", "active": False})
        self.assertEqual(disabled.status_code, 200, disabled.text)
        self.assertEqual(disabled.json(), {"extension": "101", "active": False})
        self.assertEqual(self.store.calls, [("delete_extension", {"extension": "101", "auth_ids": [auth_id]})])
        self.assertEqual(self.store.endpoints, {})

        # DELETE /extensions/101 disables and returns {"disabled": true, "extension": "101"}.
        reg2 = signed_request(self.client, "POST", "/registration", payload={"extension": "101", "database": "liwan_acme"}).json()
        auth_id2 = reg2["auth_username"].replace("-", "_")
        self.store.calls.clear()

        deleted = signed_request(self.client, "DELETE", "/extensions/101")
        self.assertEqual(deleted.status_code, 200, deleted.text)
        self.assertEqual(deleted.json(), {"disabled": True, "extension": "101"})
        self.assertEqual(self.store.calls, [("delete_extension", {"extension": "101", "auth_ids": [auth_id2]})])
        self.assertEqual(self.store.endpoints, {})

    def test_recordings_link_clock_tolerance_and_expiry_capping(self) -> None:
        (self.settings.recordings_dir / "1764049999.1.wav").write_bytes(b"RIFFdemo")

        # Expired (<= now) -> 410
        expired = signed_request(
            self.client,
            "POST",
            "/recordings/link",
            payload={"linkedid": "1764049999.1", "database": "liwan_acme", "expires_at": NOW},
        )
        self.assertEqual(expired.status_code, 410)

        # Too far in the future (> now + 60 + 300) -> 422
        too_far = signed_request(
            self.client,
            "POST",
            "/recordings/link",
            payload={"linkedid": "1764049999.1", "database": "liwan_acme", "expires_at": NOW + 361},
        )
        self.assertEqual(too_far.status_code, 422)

        # Missing recording -> 404
        missing = signed_request(
            self.client,
            "POST",
            "/recordings/link",
            payload={"linkedid": "1764049999.999", "database": "liwan_acme", "expires_at": NOW + 60},
        )
        self.assertEqual(missing.status_code, 404)

        # Within +300s clock skew: accepted, and minted token expiry capped at now + 60.
        skewed = signed_request(
            self.client,
            "POST",
            "/recordings/link",
            payload={"linkedid": "1764049999.1", "database": "liwan_acme", "expires_at": NOW + 250},
        )
        self.assertEqual(skewed.status_code, 200, skewed.text)
        data = skewed.json()
        self.assertEqual(data["expiresInSeconds"], 60)
        token = data["url"].rsplit("/", 1)[-1]
        token_payload = verify_recording_token(KEY, token, host="acme.example.test", now=NOW)
        self.assertIsNotNone(token_payload)
        self.assertEqual(token_payload["exp"], NOW + 60)

        # Shorter requested lifetime (< 60s) is respected.
        short = signed_request(
            self.client,
            "POST",
            "/recordings/link",
            payload={"linkedid": "1764049999.1", "database": "liwan_acme", "expires_at": NOW + 25},
        )
        self.assertEqual(short.status_code, 200, short.text)
        self.assertEqual(short.json()["expiresInSeconds"], 25)

    def test_health_probes_ari_and_reports_session_reaper_worker(self) -> None:
        booted = FakeAri({("GET", "/asterisk/info"): (200, {"status": "fully booted"})})
        with TestClient(create_app(self.settings, AriClient(booted), pbx_store=FakePbxStore(), clock=lambda: self.now)) as client:
            report = client.get("/health").json()
        self.assertEqual(report["ari"], {"reachable": True, "connected": False})
        self.assertEqual(report["status"], "degraded")
        self.assertIn("sessions", report["workers"])
        self.assertIn(EVENT_TIMESTAMP_HEADER, reverse_headers(KEY, method="GET", path="/x", body=b"", database="liwan_acme", timestamp=NOW))
        self.assertEqual(booted.requests, [AriRequest("GET", "/asterisk/info", None, None)])
        silent = FakeAri()
        with TestClient(create_app(self.settings, AriClient(silent), pbx_store=FakePbxStore())) as client:
            self.assertFalse(client.get("/health").json()["ari"]["reachable"])
        self.assertEqual(silent.requests, [AriRequest("GET", "/asterisk/info", None, None)])


def channel_event(kind: str, linkedid: str) -> dict:
    """One ARI channel event of a call: the channel's own id, and the call's linkedid."""
    return {
        "type": kind,
        "timestamp": "2026-11-25T09:01:00.000+0000",
        "channel": {
            "id": f"{linkedid}.1",
            "linkedid": linkedid,
            "name": f"PJSIP/{linkedid}.1",
            "state": "Up",
            "caller": {"number": "+966500000000"},
            "connected": {"number": "1001"},
            "dialplan": {"context": "from-trunk", "exten": "1001"},
        },
    }


class RecordingRoutesTest(unittest.TestCase):
    """The recording policy push and the recording deletion Odoo calls (design 4.4)."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = mock.patch("pbx_agent.app.AriListener.run_forever", side_effect=lambda stop: stop.wait())
        patcher.start()
        self.addCleanup(patcher.stop)
        self.root = Path(self.tmp.name)
        self.now = float(NOW)
        self.settings = make_settings(self.root)
        self.store = FakePbxStore()
        ingest_queue = EventQueue(self.root / "ingest.sqlite3")
        self.addCleanup(ingest_queue.close)
        self.ingest = AriIngest(
            ingest_queue,
            database="liwan_acme",
            inbound_context="from-trunk",
            recordings_dir=self.settings.recordings_dir,
            clock=lambda: self.now,
        )
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.ari = FakeAri()
        app = create_app(self.settings, AriClient(self.ari), pbx_store=self.store, ingest=self.ingest, clock=lambda: self.now)
        self.client = stack.enter_context(TestClient(app))

    def recording(self, linkedid: str) -> Path:
        path = self.settings.recordings_dir / f"{linkedid}.wav"
        path.write_bytes(b"RIFF")
        return path

    def config(self, **overrides) -> dict:
        payload = {"database": "liwan_acme", "policy": "always", "announce": True, **overrides}
        return signed_request(self.client, "PUT", "/recording/config", payload=payload)

    def delete(self, linkedids, **kwargs):
        payload = {"database": "liwan_acme", "linkedids": list(linkedids)}
        return signed_request(self.client, "POST", "/recordings/delete", payload=payload, **kwargs)

    def stop(self, **kwargs):
        payload = {"database": "liwan_acme"}
        return signed_request(self.client, "POST", "/recordings/stop", payload=payload, **kwargs)

    def live_channels(self, *channels):
        """The channel list ARI answers with: ``(channel id, call id)`` pairs of the calls that are up."""
        self.ari.answers[("GET", "/channels")] = (
            200,
            [{"id": channel, "linkedid": linkedid, "name": channel} for channel, linkedid in channels],
        )

    def raw_request(self, method: str, path: str, payload: dict, *, signed_method: str | None = None, signed_path: str | None = None):
        """Send a body signed as if it were another method or path, keeping the sent method and path."""
        raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        headers = reverse_headers(
            KEY,
            method=signed_method or method,
            path=signed_path or path,
            body=raw,
            database="liwan_acme",
            timestamp=NOW,
        )
        headers["Content-Type"] = "application/json"
        return self.client.request(method, path, content=raw, headers=headers)

    def test_config_route_requires_a_reverse_signed_request(self) -> None:
        payload = {"database": "liwan_acme", "policy": "always", "announce": True}
        self.assertEqual(self.client.put("/recording/config", json=payload).status_code, 401)
        self.assertEqual(self.config().status_code, 200)
        self.assertEqual(signed_request(self.client, "PUT", "/recording/config", payload=payload, key=OTHER).status_code, 401)
        self.assertEqual(signed_request(self.client, "PUT", "/recording/config", payload=payload, timestamp=NOW - 301).status_code, 401)
        self.assertEqual(signed_request(self.client, "PUT", "/recording/config", payload=payload, timestamp=NOW + 301).status_code, 401)
        # The method and the path are inside the signature: a body signed as a POST or for another route is refused.
        self.assertEqual(self.raw_request("PUT", "/recording/config", payload, signed_method="POST").status_code, 401)
        self.assertEqual(self.raw_request("PUT", "/recording/config", payload, signed_path="/recordings/link").status_code, 401)

    def test_config_route_refuses_another_company_database(self) -> None:
        payload = {"database": "liwan_acme", "policy": "always", "announce": True}
        self.assertEqual(signed_request(self.client, "PUT", "/recording/config", payload=payload, database="liwan_other").status_code, 403)
        self.assertEqual(
            signed_request(self.client, "PUT", "/recording/config", payload={**payload, "database": "liwan_other"}).status_code,
            403,
        )
        self.assertEqual(self.store.calls, [])

    def test_config_body_is_strict(self) -> None:
        self.assertEqual(self.config(extra="x").status_code, 422)
        self.assertEqual(self.config(policy="sometimes").status_code, 422)
        self.assertEqual(self.config(policy=None).status_code, 422)
        self.assertEqual(self.config(announce="yes").status_code, 422)
        self.assertEqual(self.config(announce=1).status_code, 422)
        # A database that is not this company's answers 403 like every other route; a non-string is a schema error.
        self.assertEqual(self.config(database="").status_code, 403)
        self.assertEqual(self.config(database=None).status_code, 422)
        self.assertEqual(self.store.calls, [])

    def test_config_upsert_twice_keeps_the_single_row(self) -> None:
        first = self.config()
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(first.json(), {"applied": True})
        second = self.config(policy="off", announce=False)
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(second.json(), {"applied": True})
        self.assertEqual(self.store.recording_config, {1: {"policy": "off", "announce": False}})
        self.assertEqual([name for name, _ in self.store.calls], ["upsert_recording_config", "upsert_recording_config"])

    def test_config_write_failure_answers_502_without_claiming_it_applied(self) -> None:
        store = FakePbxStore(fail_on={"upsert_recording_config"})
        app = create_app(self.settings, AriClient(FakeAri()), pbx_store=store, ingest=self.ingest, clock=lambda: self.now)
        with TestClient(app) as client:
            payload = {"database": "liwan_acme", "policy": "always", "announce": True}
            answer = signed_request(client, "PUT", "/recording/config", payload=payload)
            self.assertEqual(answer.status_code, 502)
            self.assertNotIn("applied", answer.text)

    def test_delete_route_requires_a_reverse_signed_request_and_the_company_database(self) -> None:
        payload = {"database": "liwan_acme", "linkedids": ["1764049999.1"]}
        self.assertEqual(self.client.post("/recordings/delete", json=payload).status_code, 401)
        self.assertEqual(signed_request(self.client, "POST", "/recordings/delete", payload=payload, key=OTHER).status_code, 401)
        self.assertEqual(signed_request(self.client, "POST", "/recordings/delete", payload=payload, timestamp=NOW - 301).status_code, 401)
        # Signed as the other recordings route: the path is inside the signature.
        self.assertEqual(self.raw_request("POST", "/recordings/delete", payload, signed_path="/recordings/link").status_code, 401)
        self.assertEqual(signed_request(self.client, "POST", "/recordings/delete", payload=payload, database="liwan_other").status_code, 403)
        self.assertEqual(
            signed_request(self.client, "POST", "/recordings/delete", payload={**payload, "database": "liwan_other"}).status_code,
            403,
        )

    def test_delete_body_is_strict_and_capped(self) -> None:
        self.assertEqual(self.delete([]).status_code, 422)
        self.assertEqual(self.delete(["1764049999.1"] * 501).status_code, 422)
        extra_key = {"database": "liwan_acme", "linkedids": ["1764049999.1"], "extra": "x"}
        self.assertEqual(self.raw_request("POST", "/recordings/delete", extra_key).status_code, 422)
        self.assertEqual(self.delete([123]).status_code, 422)
        self.assertEqual(self.store.calls, [])

    def test_delete_removes_the_file_it_reports_and_a_second_call_reports_it_missing(self) -> None:
        first = self.recording("1764049999.1")
        second = self.recording("1764049999.2")
        with self.assertLogs("pbx_agent.odoo_routes", level=logging.INFO) as logs:
            answer = self.delete(["1764049999.1", "1764049999.2", "1764049999.3", "1764049999.1"])
        self.assertEqual(answer.status_code, 200, answer.text)
        self.assertEqual(answer.json(), {"deleted": ["1764049999.1", "1764049999.2"], "missing": ["1764049999.3"], "failed": []})
        self.assertFalse(first.exists())
        self.assertFalse(second.exists())
        # One line per deletion, carrying the call id.
        deleted_lines = [line for line in logs.output if "1764049999.1" in line or "1764049999.2" in line]
        self.assertEqual(len(deleted_lines), 2, logs.output)
        repeat = self.delete(["1764049999.1", "1764049999.2", "1764049999.3"])
        self.assertEqual(repeat.status_code, 200)
        self.assertEqual(repeat.json(), {"deleted": [], "missing": ["1764049999.1", "1764049999.2", "1764049999.3"], "failed": []})

    def test_delete_skips_a_live_call_and_keeps_its_file(self) -> None:
        file = self.recording("1764049999.1")
        self.ingest.handle(channel_event("ChannelCreated", "1764049999.1"), now=self.now)
        with self.assertLogs("pbx_agent.odoo_routes", level=logging.INFO) as logs:
            answer = self.delete(["1764049999.1"])
        self.assertEqual(answer.status_code, 200, answer.text)
        # Neither deleted nor missing: Odoo must leave the recording available.
        self.assertEqual(answer.json(), {"deleted": [], "missing": [], "failed": []})
        self.assertTrue(file.exists())
        self.assertEqual(len([line for line in logs.output if "1764049999.1" in line]), 1, logs.output)
        # Once the call has no leg left, the next request deletes the file.
        self.ingest.handle(channel_event("ChannelDestroyed", "1764049999.1"), now=self.now)
        self.assertEqual(self.delete(["1764049999.1"]).json(), {"deleted": ["1764049999.1"], "missing": [], "failed": []})
        self.assertFalse(file.exists())

    def test_delete_removes_the_recording_of_a_call_whose_leg_went_stale(self) -> None:
        """A leg whose end event was lost must not pin the recording forever; past the window the call is dead."""
        file = self.recording("1764049999.1")
        self.ingest.handle(channel_event("ChannelCreated", "1764049999.1"), now=self.now)
        self.assertEqual(self.delete(["1764049999.1"]).json(), {"deleted": [], "missing": [], "failed": []})
        self.now += LIVE_LEG_WINDOW_SECONDS
        answer = self.delete(["1764049999.1"], timestamp=int(self.now))
        self.assertEqual(answer.status_code, 200, answer.text)
        self.assertEqual(answer.json(), {"deleted": ["1764049999.1"], "missing": [], "failed": []})
        self.assertFalse(file.exists())

    def test_stop_route_requires_a_reverse_signed_request_and_the_company_database(self) -> None:
        payload = {"database": "liwan_acme"}
        self.assertEqual(self.client.post("/recordings/stop", json=payload).status_code, 401)
        self.assertEqual(signed_request(self.client, "POST", "/recordings/stop", payload=payload, key=OTHER).status_code, 401)
        self.assertEqual(signed_request(self.client, "POST", "/recordings/stop", payload=payload, timestamp=NOW - 301).status_code, 401)
        # Signed as the other recordings route: the path is inside the signature.
        self.assertEqual(self.raw_request("POST", "/recordings/stop", payload, signed_path="/recordings/delete").status_code, 401)
        self.assertEqual(signed_request(self.client, "POST", "/recordings/stop", payload=payload, database="liwan_other").status_code, 403)
        self.assertEqual(
            signed_request(self.client, "POST", "/recordings/stop", payload={**payload, "database": "liwan_other"}).status_code,
            403,
        )
        self.assertEqual(self.ari.requests, [])

    def test_stop_body_is_strict(self) -> None:
        self.assertEqual(
            self.raw_request("POST", "/recordings/stop", {"database": "liwan_acme", "linkedids": ["1764049999.1"]}).status_code,
            422,
        )
        capped = {"database": "liwan_acme", "linkedids": ["1764049999.1"] * 501}
        self.assertEqual(signed_request(self.client, "POST", "/recordings/stop", payload=capped).status_code, 422)
        self.assertEqual(signed_request(self.client, "POST", "/recordings/stop", payload={"database": ""}).status_code, 403)
        self.assertEqual(signed_request(self.client, "POST", "/recordings/stop", payload={"database": None}).status_code, 422)
        self.assertEqual(self.ari.requests, [])

    def test_stop_ends_every_live_channel_and_removes_what_each_live_call_wrote(self) -> None:
        """The policy is the database's, so the request names no call: every channel the stream sees stops, the file of
        its call goes with it, and the end event that follows can announce no recording Odoo would keep."""
        first = self.recording("1764049999.1")
        second = self.recording("1764049999.2")
        self.live_channels(
            ("1764049999.1.1", "1764049999.1"),
            ("1764049999.1.2", "1764049999.1"),
            ("1764049999.2.1", "1764049999.2"),
        )
        with self.assertLogs("pbx_agent.odoo_routes", level=logging.INFO):
            answer = self.stop()
        self.assertEqual(answer.status_code, 200, answer.text)
        self.assertEqual(answer.json(), {"stopped": ["1764049999.1", "1764049999.2"]})
        self.assertFalse(first.exists())
        self.assertFalse(second.exists())
        monitor_stops = [(method, path) for method, path, _params, _body in self.ari.requests if method == "DELETE"]
        self.assertEqual(sorted(monitor_stops), [
            ("DELETE", "/channels/1764049999.1.1/mixmonitor"),
            ("DELETE", "/channels/1764049999.1.2/mixmonitor"),
            ("DELETE", "/channels/1764049999.2.1/mixmonitor"),
        ])
        # One channel list for the whole request.
        self.assertEqual([path for method, path, _params, _body in self.ari.requests if method == "GET"], ["/channels"])

    def test_nothing_is_live_is_an_empty_stop(self) -> None:
        leftover = self.recording("1764049999.1")
        self.live_channels()
        answer = self.stop()
        self.assertEqual(answer.status_code, 200, answer.text)
        self.assertEqual(answer.json(), {"stopped": []})
        # A file with no live channel is retention's, not this request's: nothing was recording it.
        self.assertTrue(leftover.exists())
        self.assertEqual([request for request in self.ari.requests if request.method == "DELETE"], [])

    def test_an_ari_failure_answers_502_and_removes_nothing(self) -> None:
        """The channel list is how a stop is proven: without it the route claims nothing and deletes no file."""
        file = self.recording("1764049999.1")
        self.ari.answers[("GET", "/channels")] = (500, None)
        answer = self.stop()
        self.assertEqual(answer.status_code, 502)
        self.assertTrue(file.exists())
        self.assertEqual([request for request in self.ari.requests if request.method == "DELETE"], [])

    def test_a_channel_with_no_recorder_left_is_nothing_to_stop(self) -> None:
        """A channel that hung up between the list and the stop answers 404: the caller asked for no recorder."""
        file = self.recording("1764049999.1")
        self.live_channels(("1764049999.1.1", "1764049999.1"))
        self.ari.answers[("DELETE", "/channels/1764049999.1.1/mixmonitor")] = (404, None)
        answer = self.stop()
        self.assertEqual(answer.status_code, 200, answer.text)
        self.assertEqual(answer.json(), {"stopped": ["1764049999.1"]})
        self.assertFalse(file.exists())

    def test_delete_refuses_a_name_outside_the_call_id_rule(self) -> None:
        outside = self.settings.recordings_dir.parent / "secret.wav"
        outside.write_bytes(b"secret")
        for call_id in ("../secret", "../../etc/passwd", "/etc/passwd", "a/b", "a\\b", "", ".", ".."):
            self.assertEqual(self.delete([call_id]).status_code, 422, call_id)
        self.assertTrue(outside.exists())
        self.assertEqual(list(self.settings.recordings_dir.iterdir()), [])

    def test_delete_reports_a_missing_file_without_an_error(self) -> None:
        answer = self.delete(["1764049999.1"])
        self.assertEqual(answer.status_code, 200, answer.text)
        self.assertEqual(answer.json(), {"deleted": [], "missing": ["1764049999.1"], "failed": []})


class RecordingStorageRoutesTest(unittest.TestCase):
    """What the company's recordings hold, and the sweep of the files past retention."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = mock.patch("pbx_agent.app.AriListener.run_forever", side_effect=lambda stop: stop.wait())
        patcher.start()
        self.addCleanup(patcher.stop)
        self.root = Path(self.tmp.name)
        self.settings = make_settings(self.root)
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.ingest = AriIngest(
            EventQueue(self.root / "ingest.sqlite3"),
            database=self.settings.database,
            inbound_context=self.settings.inbound_context,
            recordings_dir=self.settings.recordings_dir,
            clock=lambda: float(NOW),
        )
        app = create_app(self.settings, AriClient(FakeAri()), pbx_store=FakePbxStore(), ingest=self.ingest, clock=lambda: float(NOW))
        self.client = stack.enter_context(TestClient(app))

    def record(self, name: str, *, age: int = 0, size: int = 4) -> Path:
        file = self.settings.recordings_dir / name
        file.write_bytes(b"x" * size)
        os.utime(file, (NOW - age, NOW - age))
        return file

    def sweep(self, older_than: int):
        return signed_request(self.client, "POST", "/recordings/sweep", payload={"database": "liwan_acme", "older_than": older_than})

    def test_usage_counts_the_recordings_alone(self) -> None:
        self.record("1700000000.1.wav", size=10)
        self.record("1700000000.2.wav", size=5)
        self.record("notes.txt", size=100)
        outside = self.root / "outside.wav"
        outside.write_bytes(b"x" * 100)
        (self.settings.recordings_dir / "1700000000.3.wav").symlink_to(outside)

        answer = signed_request(self.client, "GET", "/recordings/usage")
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(answer.json(), {"bytes": 15, "files": 2})

    def test_usage_and_sweep_require_the_signature_and_the_company_database(self) -> None:
        self.assertEqual(self.client.get("/recordings/usage").status_code, 401)
        self.assertEqual(signed_request(self.client, "GET", "/recordings/usage", database="liwan_other").status_code, 403)
        payload = {"database": "liwan_acme", "older_than": NOW - 200000}
        self.assertEqual(signed_request(self.client, "POST", "/recordings/sweep", payload=payload, key=OTHER).status_code, 401)

    def test_sweep_deletes_what_was_written_before_the_cutoff(self) -> None:
        old = self.record("1700000000.1.wav", age=300000)
        live = self.record("1700000000.2.wav", age=300000)
        recent = self.record("1700000000.3.wav", age=1000)
        other = self.record("notes.txt", age=300000)
        self.ingest.handle(channel_event("ChannelCreated", "1700000000.2"), now=float(NOW))

        answer = self.sweep(NOW - 200000)
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(answer.json(), {"deleted": ["1700000000.1"], "failed": []})
        self.assertFalse(old.exists())
        self.assertTrue(live.exists() and recent.exists() and other.exists())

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

    def test_sweep_refuses_a_cutoff_younger_than_a_day(self) -> None:
        recent = self.record("1700000000.1.wav", age=1000)
        self.assertEqual(self.sweep(NOW).status_code, 422)
        self.assertTrue(recent.exists())

    def test_delete_with_one_call_id_purges_that_call_alone(self) -> None:
        purged = self.record("1700000000.1.wav")
        kept = self.record("1700000000.2.wav")
        answer = signed_request(
            self.client, "POST", "/recordings/delete", payload={"database": "liwan_acme", "linkedids": ["1700000000.1"]}
        )
        self.assertEqual(answer.json(), {"deleted": ["1700000000.1"], "missing": [], "failed": []})
        self.assertFalse(purged.exists())
        self.assertTrue(kept.exists())


class LineRoutesTest(unittest.TestCase):
    """Dynamic line sync, credential generation, deletion, info and test routes."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = mock.patch("pbx_agent.app.AriListener.run_forever", side_effect=lambda stop: stop.wait())
        patcher.start()
        self.addCleanup(patcher.stop)
        self.root = Path(self.tmp.name)
        self.now = float(NOW)
        self.settings = make_settings(self.root)
        self.ari = FakeAri()
        self.store = FakePbxStore()
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        app = create_app(self.settings, AriClient(self.ari), pbx_store=self.store, clock=lambda: self.now)
        self.client = stack.enter_context(TestClient(app))

    def base_line_payload(self, **overrides) -> dict:
        payload = {
            "database": "liwan_acme",
            "kind": "sip_trunk",
            "mode": "a",
            "auth_method": "credentials",
            "provider_host": "sip.provider.example",
            "provider_port": 5060,
            "auth_username": "acme-trunk",
            "auth_password": "secret-trunk-password",
            "outbound_format": "9",
            "caller_id": "+966112345678",
            "max_concurrent": 10,
            "active": True,
            "is_default_outbound": True,
            "generate_credentials": False,
            "routes": [{"did": "+966112345678", "extension": "101"}],
        }
        payload.update(overrides)
        return payload

    def test_lines_info_requires_reverse_auth_and_returns_sip_details(self) -> None:
        self.assertEqual(self.client.get("/lines/info").status_code, 401)
        self.assertEqual(signed_request(self.client, "GET", "/lines/info", database="liwan_other").status_code, 403)
        answer = signed_request(self.client, "GET", "/lines/info")
        self.assertEqual(answer.status_code, 200, answer.text)
        self.assertEqual(
            answer.json(),
            {
                "sip_host": "sip.acme.example.test",
                "sip_port": 5062,
                "static_address": "192.0.2.10",
            },
        )

    def test_put_line_mode_a_credentials_syncs_and_reloads_outbound_registration(self) -> None:
        payload = self.base_line_payload()
        self.assertEqual(self.client.put("/lines/7", json=payload).status_code, 401)
        self.assertEqual(signed_request(self.client, "PUT", "/lines/7", payload=payload, database="liwan_other").status_code, 403)
        self.assertEqual(
            signed_request(self.client, "PUT", "/lines/7", payload={**payload, "database": "liwan_other"}).status_code,
            403,
        )

        answer = signed_request(self.client, "PUT", "/lines/7", payload=payload)
        self.assertEqual(answer.status_code, 200, answer.text)
        self.assertEqual(
            answer.json(),
            {
                "synced": True,
                "endpoint": "line_7",
                "device_username": None,
                "device_password": None,
                "sip_host": "sip.acme.example.test",
                "sip_port": 5062,
            },
        )
        self.assertIn("line_7", self.store.endpoints)
        self.assertEqual(self.store.endpoints["line_7"]["identify_by"], "ip")
        self.assertEqual(self.store.identifies["line_7_id"], {"endpoint": "line_7", "match": "sip.provider.example"})
        self.assertIn("line_7_reg", self.store.registrations)
        self.assertEqual(self.store.inbound_routes["+966112345678"], {"line_id": 7, "target_extension": "101"})
        self.assertEqual(self.store.outbound_config[1]["endpoint"], "line_7")
        self.assertEqual(
            self.ari.requests,
            [AriRequest("PUT", "/asterisk/modules/res_pjsip_outbound_registration.so", None, None)],
        )

    def test_put_line_mode_b_generates_credentials_and_reloads_outbound_registration(self) -> None:
        payload = self.base_line_payload(
            kind="analog_gateway",
            mode="b",
            auth_method="credentials",
            provider_host=None,
            auth_username=None,
            auth_password=None,
            generate_credentials=True,
            is_default_outbound=False,
            routes=[],
        )
        answer = signed_request(self.client, "PUT", "/lines/12", payload=payload)
        self.assertEqual(answer.status_code, 200, answer.text)
        data = answer.json()
        self.assertTrue(data["synced"])
        self.assertEqual(data["endpoint"], "line_12")
        self.assertEqual(data["device_username"], "line_12")
        self.assertIsInstance(data["device_password"], str)
        self.assertGreaterEqual(len(data["device_password"]), 24)
        self.assertEqual(data["sip_host"], "sip.acme.example.test")
        self.assertEqual(data["sip_port"], 5062)
        self.assertEqual(self.store.auths["line_12_auth"]["username"], "line_12")
        self.assertEqual(self.store.auths["line_12_auth"]["password"], data["device_password"])
        self.assertEqual(
            self.ari.requests,
            [AriRequest("PUT", "/asterisk/modules/res_pjsip_outbound_registration.so", None, None)],
        )

    def test_put_line_inactive_or_mode_switch_reloads_outbound_registration(self) -> None:
        self.assertEqual(
            signed_request(self.client, "PUT", "/lines/7", payload=self.base_line_payload(active=False)).status_code,
            200,
        )
        self.assertEqual(
            signed_request(self.client, "PUT", "/lines/7", payload=self.base_line_payload(auth_method="ip")).status_code,
            200,
        )
        self.assertEqual(
            self.ari.requests,
            [
                AriRequest("PUT", "/asterisk/modules/res_pjsip_outbound_registration.so", None, None),
                AriRequest("PUT", "/asterisk/modules/res_pjsip_outbound_registration.so", None, None),
            ],
        )

    def test_put_line_validates_line_id_and_payload_strictly(self) -> None:
        valid = self.base_line_payload()
        for bad_id in ("0", "-1", "abc", "١"):
            encoded = quote(bad_id, safe="")
            self.assertEqual(signed_request(self.client, "PUT", f"/lines/{encoded}", payload=valid).status_code, 422)
            self.assertEqual(signed_request(self.client, "DELETE", f"/lines/{encoded}").status_code, 422)
            self.assertEqual(
                signed_request(self.client, "POST", f"/lines/{encoded}/test", payload={"database": "liwan_acme"}).status_code,
                422,
            )
        for bad_overrides in (
            {"kind": "unknown"},
            {"mode": "c"},
            {"auth_method": "token"},
            {"provider_port": 0},
            {"provider_port": 70000},
            {"max_concurrent": 0},
            {"max_concurrent": 1001},
            {"active": "true"},
            {"is_default_outbound": 1},
            {"generate_credentials": "yes"},
            {"routes": [{"did": "0501234567", "extension": "101"}]},
            {"routes": [{"did": "+966501234567", "extension": "1"}]},
            {"extra": "forbidden"},
        ):
            self.assertEqual(
                signed_request(self.client, "PUT", "/lines/4", payload=self.base_line_payload(**bad_overrides)).status_code,
                422,
                bad_overrides,
            )
        self.assertEqual(self.store.calls, [])

    def test_delete_line_removes_rows_and_propagates_store_failure_as_502(self) -> None:
        self.assertEqual(self.client.delete("/lines/7").status_code, 401)
        self.assertEqual(signed_request(self.client, "DELETE", "/lines/7", database="liwan_other").status_code, 403)
        signed_request(self.client, "PUT", "/lines/7", payload=self.base_line_payload())
        self.ari.requests.clear()
        answer = signed_request(self.client, "DELETE", "/lines/7")
        self.assertEqual(answer.status_code, 200, answer.text)
        self.assertEqual(answer.json(), {"deleted": True, "line_id": 7})
        self.assertNotIn("line_7", self.store.endpoints)
        self.assertEqual(self.store.inbound_routes, {})
        self.assertEqual(self.store.outbound_config, {})
        self.assertEqual(
            self.ari.requests,
            [AriRequest("PUT", "/asterisk/modules/res_pjsip_outbound_registration.so", None, None)],
        )

        failing = FakePbxStore(fail_on={"upsert_line", "delete_line"})
        app = create_app(self.settings, AriClient(self.ari), pbx_store=failing, clock=lambda: self.now)
        with TestClient(app) as client:
            self.assertEqual(signed_request(client, "PUT", "/lines/7", payload=self.base_line_payload()).status_code, 502)
            self.assertEqual(signed_request(client, "DELETE", "/lines/7").status_code, 502)

    def test_post_line_test_maps_ari_reachability_and_endpoint_states(self) -> None:
        payload = {"database": "liwan_acme"}
        self.assertEqual(self.client.post("/lines/7/test", json=payload).status_code, 401)
        self.assertEqual(signed_request(self.client, "POST", "/lines/7/test", payload=payload, database="liwan_other").status_code, 403)

        # ARI unreachable (default FakeAri returns 204 for /asterisk/info, so reachable() is False)
        unreachable = signed_request(self.client, "POST", "/lines/7/test", payload=payload)
        self.assertEqual(unreachable.status_code, 200)
        self.assertEqual(unreachable.json(), {"state": "failed", "detail": "Asterisk ARI is unreachable."})

        self.ari.answers[("GET", "/asterisk/info")] = (200, {"status": "fully booted"})

        # Missing endpoint
        missing = signed_request(self.client, "POST", "/lines/7/test", payload=payload)
        self.assertEqual(missing.json(), {"state": "failed", "detail": "Line endpoint was not found on Asterisk."})

        # Online -> connected
        self.ari.answers[("GET", "/endpoints/PJSIP/line_7")] = (200, {"state": "online"})
        online = signed_request(self.client, "POST", "/lines/7/test", payload=payload)
        self.assertEqual(online.json(), {"state": "connected", "detail": None})

        # Offline -> unregistered
        self.ari.answers[("GET", "/endpoints/PJSIP/line_7")] = (200, {"state": "offline"})
        offline = signed_request(self.client, "POST", "/lines/7/test", payload=payload)
        self.assertEqual(offline.json(), {"state": "unregistered", "detail": "Endpoint is offline or not registered yet."})

        # Unknown -> unregistered
        self.ari.answers[("GET", "/endpoints/PJSIP/line_7")] = (200, {"state": "unknown"})
        unknown = signed_request(self.client, "POST", "/lines/7/test", payload=payload)
        self.assertEqual(unknown.json(), {"state": "unregistered", "detail": "Endpoint state is unknown."})


if __name__ == "__main__":
    unittest.main()
