"""Tests for FreeSWITCH ESL transport, client commands, strict tenant channel filtering, and event listener."""

from __future__ import annotations

import json
import socket
import sys
import threading
import unittest
from pathlib import Path

from fakes import FakeEsl

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pbx_agent.esl import (  # noqa: E402
    ConnectionState,
    EslClient,
    EslError,
    EslListener,
    EslTransport,
    parse_esl_event,
)


class EslClientTest(unittest.TestCase):
    def test_reachable_checks_status_output(self) -> None:
        self.assertTrue(EslClient(FakeEsl()).reachable())
        self.assertFalse(EslClient(FakeEsl({"status": "-ERR down"})).reachable())
        self.assertFalse(EslClient(FakeEsl({"status": EslError("refused")})).reachable())

    def test_gateway_state_parses_reged_noreg_fail_wait_ip_status_and_missing(self) -> None:
        fake = FakeEsl(
            {
                "sofia status gateway t_acme_line_1": "Name    t_acme_line_1\nState   REGED\nStatus  UP\n",
                "sofia status gateway t_acme_line_2": "Name    t_acme_line_2\nState   FAIL_WAIT\nStatus  DOWN\n",
                "sofia status gateway t_acme_line_3": "Name    t_acme_line_3\nState   NOREG\nStatus  UP\n",
                "sofia status gateway t_acme_line_4": "Invalid Gateway!\n",
                "sofia status gateway t_acme_line_5": "Name    t_acme_line_5\nState   NOREG\nStatus  DOWN\n",
            }
        )
        client = EslClient(fake)
        self.assertEqual(client.gateway_state("acme", 1), "online")
        self.assertEqual(client.gateway_state("acme", 2), "offline")
        # Credentials trunk with NOREG is offline; IP-auth trunk with NOREG + Status UP is online!
        self.assertEqual(client.gateway_state("acme", 3, auth_method="credentials"), "offline")
        self.assertEqual(client.gateway_state("acme", 3, auth_method="ip"), "online")
        self.assertEqual(client.gateway_state("acme", 5, auth_method="ip"), "offline")
        self.assertIsNone(client.gateway_state("acme", 4))

    def test_user_registered_profile_rescan_reload_acl_and_kill_gateway(self) -> None:
        fake = FakeEsl(
            {
                "sofia status profile internal user line_5@acme.example.test": "Total items returned: 1\n",
                "sofia status profile external user line_5@acme.example.test": "Total items returned: 1\n",
                "sofia status profile internal user line_6@acme.example.test": "Total items returned: 0\n",
            }
        )
        client = EslClient(fake)
        self.assertTrue(client.user_registered("acme.example.test", "line_5"))
        self.assertTrue(client.user_registered("acme.example.test", "line_5", profile="external"))
        self.assertFalse(client.user_registered("acme.example.test", "line_6"))
        # ``sofia status profile <profile> reg <user>`` finds nothing on a real switch.
        self.assertEqual(fake.commands[0], "sofia status profile internal user line_5@acme.example.test")
        self.assertTrue(client.rescan_external())
        self.assertTrue(client.reload_acl())
        self.assertIn("reloadacl", fake.commands)
        self.assertTrue(client.kill_gateway("acme", 5))

    def test_registered_users_reads_every_registration_of_a_profile_in_one_listing(self) -> None:
        # Copied from a real switch with phones of two tenants.
        listing = (
            "\nRegistrations:\n=====\n"
            "Call-ID:    \t3fccfddd8bae\nUser:       \t101@acme.test\nContact:    \t\"\" <sip:101@192.168.163.3:39034>\n"
            "Agent:      \tunknown\nStatus:     \tRegistered(UDP)(unknown) EXP(2026-12-10 21:12:30) EXPSECS(3653)\n"
            "Auth-User:  \t101-a\nAuth-Realm: \tacme.test\nMWI-Account:\t101@acme.test\n\n"
            "Call-ID:    \tc24b9f76c74e\nUser:       \t103@beta.test\nContact:    \t\"\" <sip:103@192.168.163.3:57360>\n"
            "Auth-User:  \t103-a\nAuth-Realm: \tbeta.test\nMWI-Account:\t103@beta.test\n\n"
            "Total items returned: 2\n=====\n"
        )
        fake = FakeEsl({"sofia status profile internal reg": listing})
        client = EslClient(fake)
        self.assertEqual(client.registered_users(), {"101@acme.test", "103@beta.test"})
        self.assertEqual(fake.commands, ["sofia status profile internal reg"])
        for unreadable in ("Invalid Profile!\n", "-ERR no\n", EslError("down")):
            with self.subTest(reply=unreadable), self.assertRaises(EslError):
                fake.answers["sofia status profile internal reg"] = unreadable
                client.registered_users()

    def test_sound_available_asks_the_switch_about_files_only(self) -> None:
        fake = FakeEsl({"file_exists /sounds/gone.wav": "false", "file_exists /sounds/error.wav": EslError("down")})
        client = EslClient(fake)
        self.assertTrue(client.sound_available("/sounds/there.wav"))
        self.assertFalse(client.sound_available("/sounds/gone.wav"))
        self.assertFalse(client.sound_available("/sounds/error.wav"))
        fake.commands.clear()
        self.assertTrue(client.sound_available("tone_stream://%(400,200,400,450);loops=3"))
        self.assertEqual(fake.commands, [])

    def test_channels_by_call_strictly_filters_by_accountcode_and_domain(self) -> None:
        payload = json.dumps(
            {
                "row_count": 6,
                "rows": [
                    {"uuid": "u-a1", "call_uuid": "call-a", "domain": "acme.example.test", "context": "tenant_acme"},
                    {"uuid": "u-a2", "call_uuid": "call-a", "presence_id": "1001@acme.example.test"},
                    # Realistic FreeSWITCH inbound row: context=public, accountcode=acme, no domain column
                    {"uuid": "u-a3", "call_uuid": "call-a-in", "context": "public", "accountcode": "acme"},
                    # Suffix attack domain MUST NOT match acme.example.test
                    {"uuid": "u-evil", "call_uuid": "call-evil", "domain": "notacme.example.test", "context": "tenant_evil"},
                    # Different tenant B MUST NOT match
                    {"uuid": "u-b1", "call_uuid": "call-b", "context": "public", "accountcode": "beta"},
                    # Conflicting accountcode vs context MUST NOT match
                    {"uuid": "u-mix", "call_uuid": "call-mix", "accountcode": "acme", "context": "tenant_beta"},
                ],
            }
        )
        client = EslClient(FakeEsl({"show channels as json": payload}))
        self.assertEqual(
            client.channels_by_call("acme.example.test", tenant_id="acme"),
            {"call-a": ["u-a1", "u-a2"], "call-a-in": ["u-a3"]},
        )
        self.assertEqual(client.channels_by_call("beta.example.test", tenant_id="beta"), {"call-b": ["u-b1"]})

    def test_stop_recording_handles_ok_gone_channel_and_error(self) -> None:
        fake = FakeEsl(
            {
                "uuid_record ch-1 stop all": "+OK Success\n",
                "uuid_record ch-gone stop all": "-ERR No such channel!\n",
                "uuid_record ch-fail stop all": "-ERR Permission denied\n",
            }
        )
        client = EslClient(fake)
        self.assertTrue(client.stop_recording("ch-1"))
        self.assertFalse(client.stop_recording("ch-gone"))
        with self.assertRaises(EslError):
            client.stop_recording("ch-fail")

    def test_kill_gateway_treats_already_absent_as_ok_and_fails_on_other_errors(self) -> None:
        fake = FakeEsl(
            {
                "sofia profile external killgw t_acme_line_1": "+OK\n",
                "sofia profile external killgw t_acme_line_2": "-ERR no such gateway\n",
                "sofia profile external killgw t_acme_line_3": "-ERR Invalid Gateway!\n",
                "sofia profile external killgw t_acme_line_4": "-ERR profile external not running\n",
                "sofia profile external killgw t_acme_line_5": EslError("socket closed"),
            }
        )
        client = EslClient(fake)
        self.assertTrue(client.kill_gateway("acme", 1))
        self.assertTrue(client.kill_gateway("acme", 2))
        self.assertTrue(client.kill_gateway("acme", 3))
        self.assertFalse(client.kill_gateway("acme", 4))
        self.assertFalse(client.kill_gateway("acme", 5))


class EslWireProtocolTest(unittest.TestCase):
    def test_transport_authenticates_and_reads_content_length_reply_over_socket(self) -> None:
        client_sock, server_sock = socket.socketpair()
        received: list[str] = []

        def fake_server() -> None:
            with server_sock:
                server_sock.sendall(b"Content-Type: auth/request\n\n")
                received.append(server_sock.recv(1024).decode())
                server_sock.sendall(b"Content-Type: command/reply\nReply-Text: +OK accepted\n\n")
                received.append(server_sock.recv(1024).decode())
                body = b"UP 0 years\nFreeSWITCH is ready\n"
                server_sock.sendall(
                    f"Content-Type: api/response\nContent-Length: {len(body)}\n\n".encode() + body
                )

        t = threading.Thread(target=fake_server, daemon=True)
        t.start()
        transport = EslTransport("127.0.0.1", 8021, "top-secret-pw", connect=lambda _addr, _to: client_sock)
        reply = transport("status")
        t.join(timeout=2)
        self.assertIn("FreeSWITCH is ready", reply)
        self.assertEqual(received[0], "auth top-secret-pw\n\n")
        self.assertEqual(received[1], "api status\n\n")
        self.assertNotIn("top-secret-pw", repr(transport))

    def test_transport_auth_failure_never_leaks_password(self) -> None:
        client_sock, server_sock = socket.socketpair()

        def fake_server() -> None:
            with server_sock:
                server_sock.sendall(b"Content-Type: auth/request\n\n")
                server_sock.recv(1024)
                server_sock.sendall(b"Content-Type: command/reply\nReply-Text: -ERR invalid\n\n")

        t = threading.Thread(target=fake_server, daemon=True)
        t.start()
        transport = EslTransport("127.0.0.1", 8021, "never-leak-this-pw", connect=lambda _addr, _to: client_sock)
        with self.assertRaises(EslError) as ctx:
            transport("status")
        t.join(timeout=2)
        self.assertNotIn("never-leak-this-pw", str(ctx.exception))

    def test_listener_subscribes_parses_events_and_tracks_connection_state(self) -> None:
        client_sock, server_sock = socket.socketpair()
        stop = threading.Event()
        events: list[dict[str, str]] = []
        connected_calls = [0]
        state = ConnectionState()

        def fake_server() -> None:
            with server_sock:
                server_sock.sendall(b"Content-Type: auth/request\n\n")
                server_sock.recv(1024)
                server_sock.sendall(b"Content-Type: command/reply\nReply-Text: +OK accepted\n\n")
                server_sock.recv(1024)
                server_sock.sendall(b"Content-Type: command/reply\nReply-Text: +OK event listener enabled plain\n\n")
                ev = (
                    b"Event-Name: CHANNEL_CREATE\n"
                    b"Unique-ID: uuid-123\n"
                    b"Caller-Caller-ID-Number: %2B966501234567\n"
                    b"variable_domain_name: acme.example.test\n\n"
                )
                server_sock.sendall(
                    f"Content-Length: {len(ev)}\nContent-Type: text/event-plain\n\n".encode() + ev
                )
                stop.wait(2)

        def on_event(ev: dict[str, str]) -> None:
            events.append(ev)
            stop.set()

        srv = threading.Thread(target=fake_server, daemon=True)
        srv.start()
        listener = EslListener(
            host="127.0.0.1",
            port=8021,
            password="esl-pw",
            on_event=on_event,
            state=state,
            connect=lambda _addr, _to: client_sock,
            on_connect=lambda: connected_calls.__setitem__(0, connected_calls[0] + 1),
        )
        listener.run_forever(stop)
        srv.join(timeout=2)

        self.assertEqual(connected_calls[0], 1)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["Event-Name"], "CHANNEL_CREATE")
        self.assertEqual(events[0]["Caller-Caller-ID-Number"], "+966501234567")
        self.assertFalse(state.connected)

    def test_listener_survives_transient_mid_body_timeout_without_corrupting_framing(self) -> None:
        ev = b"Event-Name: CHANNEL_CREATE\nUnique-ID: uuid-split\nvariable_domain_name: acme.example.test\n\n"
        header = f"Content-Length: {len(ev)}\nContent-Type: text/event-plain\n\n".encode()
        half = len(ev) // 2

        class _ChunkedSocket:
            def __init__(self) -> None:
                self._chunks: list[bytes | Exception] = [
                    b"Content-Type: auth/request\n\n",
                    b"Content-Type: command/reply\nReply-Text: +OK accepted\n\n",
                    b"Content-Type: command/reply\nReply-Text: +OK event listener enabled plain\n\n",
                    socket.timeout("idle boundary"),
                    header + ev[:half],
                    socket.timeout("mid-body pause"),
                    ev[half:],
                ]

            def __enter__(self):
                return self

            def __exit__(self, *_a):
                return None

            def settimeout(self, _t: float) -> None:
                return None

            def sendall(self, _data: bytes) -> None:
                return None

            def recv(self, _n: int) -> bytes:
                item = self._chunks.pop(0) if self._chunks else b""
                if isinstance(item, Exception):
                    raise item
                return item

        stop = threading.Event()
        events: list[dict[str, str]] = []

        def on_event(parsed: dict[str, str]) -> None:
            events.append(parsed)
            stop.set()

        listener = EslListener(
            host="127.0.0.1",
            port=8021,
            password="pw",
            on_event=on_event,
            state=ConnectionState(),
            connect=lambda _addr, _to: _ChunkedSocket(),
            frame_timeout=2.0,
        )
        listener.run_forever(stop)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["Unique-ID"], "uuid-split")

    def test_listener_disconnects_and_raises_on_mid_body_stall_past_deadline(self) -> None:
        ev = b"Event-Name: CHANNEL_CREATE\nUnique-ID: stalled\n\n"
        header = f"Content-Length: {len(ev)}\nContent-Type: text/event-plain\n\n".encode()
        connects = [0]

        class _StalledSocket:
            def __init__(self) -> None:
                self._step = 0

            def __enter__(self):
                return self

            def __exit__(self, *_a):
                return None

            def settimeout(self, _t: float) -> None:
                return None

            def sendall(self, _data: bytes) -> None:
                return None

            def recv(self, _n: int) -> bytes:
                self._step += 1
                if self._step == 1:
                    return b"Content-Type: auth/request\n\n"
                if self._step == 2:
                    return b"Content-Type: command/reply\nReply-Text: +OK accepted\n\n"
                if self._step == 3:
                    return b"Content-Type: command/reply\nReply-Text: +OK event listener enabled plain\n\n"
                if self._step == 4:
                    return header + ev[:5]
                raise socket.timeout("stalled mid-body")

        stop = threading.Event()

        def connect(_addr, _to):
            connects[0] += 1
            if connects[0] >= 2:
                stop.set()
                raise OSError("stop after reconnect attempt")
            return _StalledSocket()

        listener = EslListener(
            host="127.0.0.1",
            port=8021,
            password="pw",
            on_event=lambda _e: None,
            state=ConnectionState(),
            connect=connect,
            frame_timeout=0.02,
        )
        listener.run_forever(stop)
        self.assertGreaterEqual(connects[0], 1)

    def test_parse_esl_event_unquotes_values(self) -> None:
        parsed = parse_esl_event("Event-Name: CHANNEL_ANSWER\nChannel-Name: sofia/internal/1001%40acme.test\n\n")
        self.assertEqual(parsed["Channel-Name"], "sofia/internal/1001@acme.test")


if __name__ == "__main__":
    unittest.main()
