"""Call-bound queue callbacks: durable consent, native queue reservation and a single guarded return call.

The original caller stays alive until a loopback member has joined mod_callcenter. The native member preserves
waiting age and reserves an agent; only its bridge to that agent permits dialing. Private continuations are HMAC
bound to the tenant, request and channel. No HTTP dial surface or caller-supplied destination exists.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import logging
import re
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING

from pbx_agent.cell_db import CellStoreError
from pbx_agent.esl import EslError
from pbx_agent.events import NO_ANSWER_PREFIX, QUEUE_NAME
from pbx_agent.ivr import DIGEST, MEDIA_GRACE_SECONDS, PromptMedia
from pbx_agent.signing import CALL_ID

if TYPE_CHECKING:
    from pathlib import Path

log = logging.getLogger(__name__)
CALLBACK_RETURN = "liwan_callback_return"
CALLBACK_MEMBER = "liwan_callback_member"
CALLBACK_DIAL = "liwan_callback_dial"
CALLBACK_REJOIN = "liwan_callback_rejoin"
CALLBACK_OFFER = "liwan_callback_offer"
CALLBACK_TIMEOUT = "liwan_callback_timeout"
PRIVATE_DESTINATIONS = frozenset({CALLBACK_RETURN, CALLBACK_MEMBER, CALLBACK_DIAL, CALLBACK_REJOIN, CALLBACK_OFFER, CALLBACK_TIMEOUT})
ORIGIN_SECONDS = 7200
RESERVATION_SECONDS = 10
COOLDOWN_SECONDS = 900
RETENTION_SECONDS = 3 * 86400
ACTIVE_STATES = ("eligible", "offered", "reserving", "waiting", "dialing", "delivering", "connected")
SAUDI_RETURN = re.compile(r"\+966(?:5[0-9]{8}|1[1-7][0-9]{7})")


def normalize_caller(raw: str) -> str | None:
    """Only unambiguous Saudi geographic/mobile identities are eligible; never international/premium/service numbers."""
    if not isinstance(raw, str):
        return None
    value = raw.strip()
    if value.startswith("00966"):
        value = "+" + value[2:]
    elif re.fullmatch(r"0(?:5[0-9]{8}|1[1-7][0-9]{7})", value):
        value = "+966" + value[1:]
    return value if SAUDI_RETURN.fullmatch(value) else None


def _sign(tenant, purpose: str, payload: dict) -> str:
    encoded = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()).decode().rstrip("=")
    signature = hmac.new(tenant.reverse_key, ("queue-callback/" + purpose + "\n" + encoded).encode(), hashlib.sha256).hexdigest()
    return encoded + "." + signature


def _verify(tenant, purpose: str, token: str) -> dict | None:
    if not isinstance(token, str) or len(token) > 2048:
        return None
    encoded, _, signature = token.partition(".")
    expected = hmac.new(tenant.reverse_key, ("queue-callback/" + purpose + "\n" + encoded).encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature):
        return None
    try:
        value = json.loads(base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)))
        return value if isinstance(value, dict) else None
    except (ValueError, TypeError, binascii.Error):
        return None


def origin_token(tenant, *, call_id: str, company_id: int, line_id: int, caller: str, now: float) -> str | None:
    """Mint only at authenticated inbound ingress, from its original caller identity."""
    caller = normalize_caller(caller)
    if caller is None or not CALL_ID.fullmatch(call_id) or company_id < 1 or line_id < 1:
        return None
    return _sign(tenant, "origin", {"tenant": tenant.tenant_id, "call": call_id, "company": company_id,
                                    "line": line_id, "caller": caller, "exp": int(now) + ORIGIN_SECONDS})


@dataclass(frozen=True)
class CallbackRequest:
    tenant_id: str
    source_uuid: str
    queue_id: int
    company_id: int
    line_id: int
    caller: str
    joined_at: int
    expires_at: int
    anchor_uuid: str
    member_uuid: str | None
    agent_uuid: str | None
    state: str
    updated_at: int
    result: str | None
    cleanup_pending: bool = False
    restore_pending: bool = False


class CallbackLedger:
    """SQLite WAL state machine. CAS claims survive process restart; ambiguous delivery is never retried."""

    def __init__(self, path: Path):
        self._lock = threading.RLock()
        self._db = sqlite3.connect(str(path), timeout=10, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.executescript("""
            PRAGMA journal_mode=WAL;
            PRAGMA synchronous=FULL;
            CREATE TABLE IF NOT EXISTS callbacks (
                tenant_id TEXT NOT NULL, source_uuid TEXT NOT NULL, queue_id INTEGER NOT NULL,
                company_id INTEGER NOT NULL, line_id INTEGER NOT NULL, caller TEXT NOT NULL,
                joined_at INTEGER NOT NULL, expires_at INTEGER NOT NULL, anchor_uuid TEXT NOT NULL UNIQUE,
                member_uuid TEXT UNIQUE, agent_uuid TEXT, state TEXT NOT NULL, updated_at INTEGER NOT NULL,
                result TEXT, cleanup_pending INTEGER NOT NULL DEFAULT 0, restore_pending INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (tenant_id, source_uuid)
            );
            CREATE INDEX IF NOT EXISTS callbacks_due ON callbacks (state, expires_at);
            CREATE INDEX IF NOT EXISTS callbacks_caller ON callbacks (tenant_id, caller, updated_at);
        """)
        columns = {row[1] for row in self._db.execute("PRAGMA table_info(callbacks)")}
        for name in ("cleanup_pending", "restore_pending"):
            if name not in columns:
                self._db.execute(f"ALTER TABLE callbacks ADD COLUMN {name} INTEGER NOT NULL DEFAULT 0")
        self._db.commit()

    def get(self, tenant_id: str, source_uuid: str) -> CallbackRequest | None:
        with self._lock:
            row = self._db.execute("SELECT * FROM callbacks WHERE tenant_id=? AND source_uuid=?", (tenant_id, source_uuid)).fetchone()
        return None if row is None else CallbackRequest(**dict(row))

    def by_channel(self, channel: str) -> CallbackRequest | None:
        with self._lock:
            row = self._db.execute("SELECT * FROM callbacks WHERE source_uuid=? OR anchor_uuid=? OR member_uuid=?",
                                   (channel, channel, channel)).fetchone()
        return None if row is None else CallbackRequest(**dict(row))

    def active(self) -> list[CallbackRequest]:
        with self._lock:
            rows = self._db.execute("SELECT * FROM callbacks WHERE state IN (" + ",".join("?" for _ in ACTIVE_STATES) + ")",
                                    ACTIVE_STATES).fetchall()
        return [CallbackRequest(**dict(row)) for row in rows]

    def insert(self, row: CallbackRequest) -> bool:
        with self._lock, self._db:
            # Bound all pending caller state, even callers that never request callback.
            count = self._db.execute("SELECT COUNT(*) FROM callbacks WHERE tenant_id=? AND state IN ('eligible','offered')",
                                     (row.tenant_id,)).fetchone()[0]
            if count >= 500:
                return False
            return self._db.execute("INSERT OR IGNORE INTO callbacks VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                                    tuple(row.__dict__.values())).rowcount == 1

    def transition(self, row: CallbackRequest, states: tuple[str, ...], target: str, *, now: int, **changes) -> bool:
        if not set(changes) <= {"member_uuid", "agent_uuid", "result", "cleanup_pending", "restore_pending"}:
            raise ValueError("invalid callback update")
        columns = ["state=?", "updated_at=?", *(key + "=?" for key in changes)]
        values = [target, now, *changes.values(), row.tenant_id, row.source_uuid, *states]
        with self._lock, self._db:
            return self._db.execute("UPDATE callbacks SET " + ",".join(columns) + " WHERE tenant_id=? AND source_uuid=? AND state IN ("
                                    + ",".join("?" for _ in states) + ")", values).rowcount == 1

    def claim(self, row: CallbackRequest, *, now: int, limit: int) -> bool:
        with self._lock, self._db:
            self._db.execute("BEGIN IMMEDIATE")
            recent = self._db.execute("SELECT 1 FROM callbacks WHERE tenant_id=? AND caller=? AND source_uuid<>? "
                                      "AND state NOT IN ('eligible','offered') AND updated_at>? LIMIT 1",
                                      (row.tenant_id, row.caller, row.source_uuid, now - COOLDOWN_SECONDS)).fetchone()
            count = self._db.execute("SELECT COUNT(*) FROM callbacks WHERE tenant_id=? "
                                     "AND state IN ('reserving','waiting','dialing','delivering','connected')",
                                     (row.tenant_id,)).fetchone()[0]
            if recent is not None or count >= min(64, limit):
                return False
            return self._db.execute("UPDATE callbacks SET state='reserving',updated_at=? WHERE tenant_id=? "
                                    "AND source_uuid=? AND state='offered' AND expires_at>?",
                                    (now, row.tenant_id, row.source_uuid, now)).rowcount == 1

    def cleanups(self) -> list[CallbackRequest]:
        with self._lock:
            rows = self._db.execute("SELECT * FROM callbacks WHERE cleanup_pending=1").fetchall()
        return [CallbackRequest(**dict(row)) for row in rows]

    def purge(self, tenant_id: str) -> None:
        with self._lock, self._db:
            self._db.execute("DELETE FROM callbacks WHERE tenant_id=?", (tenant_id,))

    def prune(self, *, now: int) -> None:
        with self._lock, self._db:
            self._db.execute("DELETE FROM callbacks WHERE cleanup_pending=0 AND updated_at<? AND state NOT IN ("
                             + ",".join("?" for _ in ACTIVE_STATES) + ")", (now - RETENTION_SECONDS, *ACTIVE_STATES))

    def close(self) -> None:
        with self._lock:
            self._db.close()


class Callbacks:
    def __init__(self, settings, store, esl, queue, *, ledger=None, clock=time.time):
        self.settings, self.store, self.esl, self.queue = settings, store, esl, queue
        self.ledger = ledger if ledger is not None else CallbackLedger(settings.queue_path.parent / "callbacks.sqlite3")
        self.clock = clock
        self._swept_at = 0
        self._source_lock = threading.RLock()

    def is_virtual(self, channel: str) -> bool:
        row = self.ledger.by_channel(channel)
        return row is not None and row.member_uuid == channel

    def token(self, tenant, row: CallbackRequest, purpose: str) -> str:
        return _sign(tenant, purpose, {"tenant": row.tenant_id, "source": row.source_uuid, "anchor": row.anchor_uuid,
                                      "queue": row.queue_id, "exp": row.expires_at})

    def _valid_token(self, tenant, row: CallbackRequest, token: str, purpose: str) -> bool:
        body = _verify(tenant, purpose, token)
        return body is not None and body == {"tenant": row.tenant_id, "source": row.source_uuid, "anchor": row.anchor_uuid,
                                             "queue": row.queue_id, "exp": row.expires_at} and (
            row.expires_at + (60 if purpose == "timeout" else 0) > self.clock())

    def _policy(self, tenant, row):
        if self.queue.is_tenant_purged(tenant.tenant_id):
            return None
        try:
            snapshot = self.store.get_callback_policy(tenant.tenant_id, queue_id=row.queue_id, line_id=row.line_id)
        except (CellStoreError, ValueError):
            return None
        if snapshot is None:
            return None
        config, inbound, outbound = snapshot
        if (config is None or not config.active or not config.callback_enabled or config.callback_prompt is None
                or config.callback_expires_at <= self.clock()
                or config.company_id != row.company_id or config.tenant_id != tenant.tenant_id
                or inbound is None or not inbound.active or inbound.company_id != row.company_id
                or outbound is None or not outbound.active or outbound.mode != "a" or not outbound.provider_host
                or outbound.company_id != row.company_id or outbound.tenant_id != tenant.tenant_id
                or normalize_caller(row.caller) != row.caller):
            return None
        # Indexed boolean only: no other tenant/company's line is exposed to the request.
        domestic = "0" + row.caller[4:]
        if self.store.is_owned_phone((row.caller, "00" + row.caller[1:], domestic)):
            return None
        return config, outbound

    def _media_path(self, row, config):
        path = PromptMedia(self.settings.callback_media_dir).tenant_dir(row.tenant_id) / config.callback_prompt.filename
        return path if path.is_file() and not path.is_symlink() else None

    def handle_event(self, event: dict[str, str]) -> None:
        with self._source_lock:
            self._handle_event(event)

    def _handle_event(self, event: dict[str, str]) -> None:
        now = int(self.clock())
        if event.get("Event-Name") == "CUSTOM" and event.get("Event-Subclass") == "callcenter::info":
            match = QUEUE_NAME.fullmatch(event.get("CC-Queue", ""))
            tenant = None if match is None else self.settings.tenants.by_domain(match.group(2))
            call_id = event.get("CC-Member-Session-UUID", "")
            if tenant is None or not CALL_ID.fullmatch(call_id) or self.queue.is_tenant_purged(tenant.tenant_id):
                return
            row = self.ledger.by_channel(call_id)
            if row is not None:
                if row.tenant_id != tenant.tenant_id or row.queue_id != int(match.group(1)):
                    return
                if row.source_uuid == call_id:
                    action = event.get("CC-Action")
                    if action == "bridge-agent-start":
                        self._retire_source(row, "source_answered", now=now)
                    elif action == "member-queue-end":
                        key_exit = (event.get("CC-Cause") == "Cancel"
                                    and event.get("CC-Cancel-Reason") == "EXIT_WITH_KEY"
                                    and event.get("variable_cc_exit_key") == "1")
                        if not key_exit:
                            self._retire_source(row, "source_left", now=now)
                    return
                if event.get("CC-Action") == "member-queue-start" and row.member_uuid == call_id:
                    self._confirm_member(tenant, row, now=now)
                elif event.get("CC-Action") == "bridge-agent-start" and row.state in {"reserving", "waiting"}:
                    if row.state == "reserving":
                        self._confirm_member(tenant, row, now=now)
                        row = self.ledger.get(row.tenant_id, row.source_uuid)
                        if row.state != "waiting":
                            return
                    agent = event.get("CC-Agent-UUID", "")
                    extension, _, domain = event.get("CC-Agent", "").partition("@")
                    config = self.store.get_queue(tenant.tenant_id, queue_id=row.queue_id)
                    if (CALL_ID.fullmatch(agent) and domain == tenant.domain and config is not None
                            and any(member.extension == extension for member in config.members)):
                        self.ledger.transition(row, ("waiting",), "waiting", now=now, agent_uuid=agent)
                elif event.get("CC-Action") == "member-queue-end" and event.get("CC-Cause") == "Cancel":
                    self._finish(row, "failed", "queue_left", now=now)
                return
            if event.get("CC-Action") != "member-queue-start":
                return
            origin = _verify(tenant, "origin", event.get("variable_liwan_callback_origin", ""))
            if (origin is None or origin.get("tenant") != tenant.tenant_id or origin.get("call") != call_id
                    or not isinstance(origin.get("exp"), int) or not now < origin["exp"] <= now + ORIGIN_SECONDS
                    or not isinstance(origin.get("company"), int) or not isinstance(origin.get("line"), int)):
                return
            row = CallbackRequest(tenant.tenant_id, call_id, int(match.group(1)), origin["company"], origin["line"],
                                  origin.get("caller", ""), now, min(origin["exp"], now + ORIGIN_SECONDS),
                                  str(uuid.uuid4()), None, None, "eligible", now, None)
            policy = self._policy(tenant, row)
            if policy is not None and self._media_path(row, policy[0]) is not None:
                row = CallbackRequest(**{**row.__dict__, "expires_at": min(row.expires_at, now + policy[0].max_wait_seconds)})
                self.ledger.insert(row)
            return
        if event.get("Event-Name") == "CHANNEL_BRIDGE":
            legs = {event.get(header, "") for header in ("Unique-ID", "Bridge-A-Unique-ID", "Bridge-B-Unique-ID")}
            for leg in legs:
                row = self.ledger.by_channel(leg)
                if row is None:
                    continue
                tenant = self.settings.tenants.by_tenant_id(row.tenant_id)
                if tenant is None:
                    continue
                if row.source_uuid in legs:
                    self._retire_source(row, "source_answered", now=now)
                    continue
                if row.member_uuid in legs and row.agent_uuid in legs and row.state == "waiting":
                    if self._policy(tenant, row) is None or row.expires_at <= now:
                        self._finish(row, "cancelled", "policy_changed", now=now)
                    elif self.ledger.transition(row, ("waiting",), "dialing", now=now):
                        self.esl.set_channel_var(row.anchor_uuid, "liwan_callback_token", self.token(tenant, row, "delivery"))
                        self.esl.run(f"sched_del liwan_callback_{row.source_uuid}")
                        self.esl.transfer(row.anchor_uuid, CALLBACK_DIAL, tenant.context)
                elif row.anchor_uuid in legs and row.state == "delivering":
                    self.ledger.transition(row, ("delivering",), "connected", now=now)
            return
        if event.get("Event-Name") == "CHANNEL_HANGUP_COMPLETE":
            call_id = event.get("Unique-ID", "")
            row = self.ledger.by_channel(call_id)
            if row is not None:
                if row.source_uuid == call_id:
                    self._retire_source(row, "source_hangup", now=now)
                    return
                result = "answered" if row.state == "connected" else event.get("Hangup-Cause", "not_answered")
                self._finish(row, "completed" if row.state == "connected" else "failed", result, now=now)

    def _clear_source_controls(self, row):
        for variable in ("cc_exit_keys", "cc_exit_key", "liwan_callback_token", "liwan_callback_offer_token", "liwan_callback_timeout_token"):
            try:
                self.esl.run(f"uuid_setvar {row.source_uuid} {variable}")
            except EslError:
                log.debug("callback source control already unavailable tenant=%s call=%s", row.tenant_id, row.source_uuid)
        self.esl.run(f"sched_del liwan_callback_source_{row.source_uuid}")

    def _retire_source(self, row, reason: str, *, now: int):
        # A confirmed/reserving request survives the caller's expected hangup. A late original pickup wins over reservation.
        if self.ledger.transition(row, ("eligible", "offered"), "cancelled", now=now, result=reason):
            self._clear_source_controls(row)
        elif reason == "source_answered":
            current = self.ledger.get(row.tenant_id, row.source_uuid)
            if current is not None and current.state == "reserving":
                self._finish(current, "cancelled", reason, now=now, restore_source=False)
            self._clear_source_controls(row)
        else:
            self.esl.run(f"sched_del liwan_callback_source_{row.source_uuid}")

    def _source_waiting(self, tenant, row, params=None) -> bool:
        from pbx_agent.callcenter import _table, queue_name
        params = params or {}
        for name in ("cc_agent_found", "cc_agent_bridged", "bridge_uuid"):
            value = params.get("variable_" + name) or self.esl.run(f"uuid_getvar {row.source_uuid} {name}")
            if value == "true" or CALL_ID.fullmatch(value):
                return False
        members = _table(self.esl.run(f"callcenter_config queue list members {queue_name(tenant, row.queue_id)}"))
        return any(member.get("session_uuid") == row.source_uuid and member.get("state") in {"Waiting", "Trying"}
                   for member in members)

    def _offer(self, tenant, row, *, now: int):
        with self._source_lock:
            current = self.ledger.get(row.tenant_id, row.source_uuid)
            if current is None or current.state != "eligible":
                return
            if not self._source_waiting(tenant, row):
                self._retire_source(row, "source_left", now=now)
                return
            if self.ledger.transition(row, ("eligible",), "offered", now=now):
                self.esl.set_channel_var(row.source_uuid, "liwan_callback_offer_token", self.token(tenant, row, "offer"))
                # FreeSWITCH's channel event-lock executes this guarded extension before any audio/DTMF is offered.
                self.esl.execute_extension(row.source_uuid, CALLBACK_OFFER, tenant.context)

    def _confirm_member(self, tenant, row, *, now: int) -> None:
        from pbx_agent.callcenter import _table, queue_name
        if row.member_uuid is None or row.state != "reserving":
            return
        if self._policy(tenant, row) is None or row.expires_at <= now:
            self._finish(row, "cancelled", "policy_changed", now=now)
            return
        members = _table(self.esl.run(f"callcenter_config queue list members {queue_name(tenant, row.queue_id)}"))
        if (any(member.get("session_uuid") == row.member_uuid and member.get("state") in {"Waiting", "Trying", "Answered"}
                for member in members) and self.ledger.transition(row, ("reserving",), "waiting", now=now)):
            self.esl.set_channel_var(row.source_uuid, "liwan_queue_outcome", "callback_requested")
            self.esl.set_channel_var(row.source_uuid, "liwan_queue_left_epoch", str(now))
            self.esl.run(f"uuid_kill {row.source_uuid} NORMAL_CLEARING")

    def _restore_source(self, row, *, now: int) -> None:
        from pbx_agent.callcenter import no_answer_destination
        tenant = self.settings.tenants.by_tenant_id(row.tenant_id)
        if tenant is None or self.queue.is_tenant_purged(row.tenant_id):
            return
        for variable in ("cc_exit_keys", "cc_exit_key", "liwan_callback_token"):
            self.esl.run(f"uuid_setvar {row.source_uuid} {variable}")
        if now < row.expires_at:
            self.esl.set_channel_var(row.source_uuid, "liwan_callback_token", self.token(tenant, row, "rejoin"))
            self.esl.transfer(row.source_uuid, CALLBACK_REJOIN, tenant.context)
        else:
            self.esl.transfer(row.source_uuid, no_answer_destination(row.queue_id), tenant.context)

    def _finish(self, row, state: str, result: str, *, now: int, restore_source: bool = True):
        current = self.ledger.get(row.tenant_id, row.source_uuid)
        restore = restore_source and current is not None and current.state == "reserving"
        if self.ledger.transition(row, ACTIVE_STATES, state, now=now, result=result,
                                  cleanup_pending=True, restore_pending=restore):
            self._cleanup(self.ledger.get(row.tenant_id, row.source_uuid), now=now)

    def _cleanup(self, row, *, now: int):
        failed = False
        if row.restore_pending:
            try:
                self._restore_source(row, now=now)
            except EslError:
                failed = True
        for channel in (row.anchor_uuid, row.member_uuid):
            if channel is not None:
                try:
                    if self.esl.run(f"uuid_exists {channel}") != "false":
                        self.esl.run(f"uuid_kill {channel} NORMAL_CLEARING")
                except EslError:
                    failed = True
        if failed:
            log.warning("callback cleanup deferred tenant=%s call=%s", row.tenant_id, row.source_uuid)
        else:
            self.ledger.transition(row, (row.state,), row.state, now=now, cleanup_pending=False, restore_pending=False)

    def tick(self):
        now = int(self.clock())
        for row in self.ledger.cleanups():
            self._cleanup(row, now=now)
        for row in self.ledger.active():
            tenant = self.settings.tenants.by_tenant_id(row.tenant_id)
            try:
                policy = None if tenant is None else self._policy(tenant, row)
                if row.state == "connected":
                    if now - row.updated_at > self.settings.outbound_max_seconds + 60:
                        self._finish(row, "completed", "duration_limit", now=now)
                    continue
                if row.expires_at <= now and row.state not in {"delivering"}:
                    self._finish(row, "expired", "expired", now=now)
                elif policy is None:
                    self._finish(row, "cancelled", "policy_changed", now=now)
                elif row.state == "eligible" and now - row.joined_at >= policy[0].callback_delay_seconds:
                    path = self._media_path(row, policy[0])
                    if path is None or not self.esl.sound_available(str(path)):
                        continue
                    self._offer(tenant, row, now=now)
                elif row.state == "reserving" and now - row.updated_at > RESERVATION_SECONDS:
                    self._finish(row, "failed", "reservation_timeout", now=now)
                elif row.state == "reserving":
                    self._confirm_member(tenant, row, now=now)
                elif row.state in {"dialing", "delivering"} and now - row.updated_at > 60:
                    self._finish(row, "failed", "delivery_timeout", now=now)
            except (CellStoreError, EslError, OSError, ValueError) as error:
                log.warning("callback pass deferred tenant=%s call=%s error=%s", row.tenant_id, row.source_uuid, type(error).__name__)
        if now - self._swept_at >= 60:
            self.ledger.prune(now=now)
            self._sweep_media(now=now)
            self._swept_at = now

    def _sweep_media(self, *, now: int):
        if not self.store.reachable():
            return
        media = PromptMedia(self.settings.callback_media_dir)
        for tenant in self.settings.tenants.all():
            if self.queue.is_tenant_purged(tenant.tenant_id):
                continue
            with media.lock(tenant.tenant_id):
                current = {row.callback_prompt.filename for row in self.store.list_queues(tenant.tenant_id)
                           if row.active and row.callback_enabled and row.callback_prompt is not None}
                directory = media.tenant_dir(tenant.tenant_id)
                if not directory.is_dir():
                    continue
                for path in directory.iterdir():
                    if (not path.is_symlink() and path.is_file() and path.name not in current
                            and (DIGEST.fullmatch(path.name) or path.name.startswith(".stage-"))
                            and path.stat().st_mtime < now - MEDIA_GRACE_SECONDS):
                        path.unlink()

    def purge_tenant(self, tenant_id: str):
        for row in self.ledger.active():
            if row.tenant_id == tenant_id:
                self._finish(row, "cancelled", "tenant_purged", now=int(self.clock()))
        if any(row.tenant_id == tenant_id for row in self.ledger.cleanups()):
            raise EslError("callback cleanup pending")
        self.ledger.purge(tenant_id)
        PromptMedia(self.settings.callback_media_dir).purge(tenant_id)

    def render(self, tenant, params):
        with self._source_lock:
            return self._render(tenant, params)

    def _render(self, tenant, params):
        # Imported lazily: ordinary dialplan rendering also mints callback origin proofs.
        from pbx_agent.callcenter import no_answer_destination, queue_name
        from pbx_agent.xml_curl import (
            NOT_FOUND_XML,
            _action,
            _dialplan_xml,
            _outbound_bridge_action,
            _outbound_line_actions,
            _recording_actions,
            _tenant_call_actions,
        )
        hunt = params.get("Hunt-Destination-Number") or ""
        dest = hunt if hunt in PRIVATE_DESTINATIONS else (params.get("Caller-Destination-Number") or hunt)
        if (dest.startswith(NO_ANSWER_PREFIX) and params.get("variable_cc_exit_key") == "1"
                and params.get("variable_liwan_callback_token")):
            dest = CALLBACK_RETURN
        if dest not in PRIVATE_DESTINATIONS:
            return None
        call_id = params.get("Unique-ID") or params.get("variable_uuid") or ""
        source = (call_id if dest in {CALLBACK_RETURN, CALLBACK_REJOIN, CALLBACK_OFFER, CALLBACK_TIMEOUT}
                  else params.get("variable_liwan_callback_id", ""))
        row = self.ledger.get(tenant.tenant_id, source)
        if row is None or not CALL_ID.fullmatch(call_id):
            return NOT_FOUND_XML
        variable = {CALLBACK_OFFER: "variable_liwan_callback_offer_token", CALLBACK_TIMEOUT: "variable_liwan_callback_timeout_token"}
        token = params.get(variable.get(dest, "variable_liwan_callback_token"), "")
        purpose = {CALLBACK_RETURN: "consent", CALLBACK_REJOIN: "rejoin", CALLBACK_MEMBER: "member", CALLBACK_DIAL: "delivery",
                   CALLBACK_OFFER: "offer", CALLBACK_TIMEOUT: "timeout"}[dest]
        if not self._valid_token(tenant, row, token, purpose):
            return NOT_FOUND_XML
        now = int(self.clock())
        if dest in {CALLBACK_OFFER, CALLBACK_TIMEOUT}:
            if not self._source_waiting(tenant, row, params):
                self._retire_source(row, "source_answered", now=now)
                return _dialplan_xml(tenant.context, "callback_source_finished", [])
            if dest == CALLBACK_TIMEOUT:
                if now < row.expires_at:
                    return _dialplan_xml(tenant.context, "callback_still_waiting", [])
                self._clear_source_controls(row)
                return _dialplan_xml(tenant.context, "callback_wait_expired", [
                    _action("set", "liwan_queue_outcome=timeout"),
                    _action("transfer", f"{no_answer_destination(row.queue_id)} XML {tenant.context}")])
            policy = self._policy(tenant, row)
            path = None if policy is None else self._media_path(row, policy[0])
            if row.state != "offered" or path is None:
                return _dialplan_xml(tenant.context, "callback_offer_withdrawn", [])
            return _dialplan_xml(tenant.context, "callback_offer", [
                _action("set", f"liwan_callback_token={self.token(tenant, row, 'consent')}"),
                _action("set", "cc_exit_keys=1"), _action("playback", str(path)),
                _action("set", "liwan_callback_offer_break=${uuid_break(${uuid})}")])
        policy = self._policy(tenant, row)
        if dest == CALLBACK_RETURN:
            if params.get("variable_liwan_queue_id") != str(row.queue_id):
                return NOT_FOUND_XML
            if params.get("variable_cc_agent_bridged") == "true":
                return _dialplan_xml(tenant.context, "callback_finished", [_action("hangup", "NORMAL_CLEARING")])
            if params.get("variable_cc_exit_key") != "1":
                return _dialplan_xml(tenant.context, "callback_not_requested", [
                    _action("transfer", f"{no_answer_destination(row.queue_id)} XML {tenant.context}")])
            if policy is None or not self.ledger.claim(row, now=now, limit=tenant.max_concurrent_calls):
                # Replayed consent cannot create another native member, nor displace the reserved member.
                current = self.ledger.get(row.tenant_id, row.source_uuid)
                if current is not None and current.state in {"reserving", "waiting", "dialing", "delivering", "connected"}:
                    return _dialplan_xml(tenant.context, "callback_pending", [_action("park", "")])
                return self._rejoin_xml(tenant, row, now=now)
            try:
                self.esl.originate_callback_member(tenant, row, self.token(tenant, row, "member"))
            except EslError:
                self._finish(row, "failed", "reservation_failed", now=now, restore_source=False)
                return self._rejoin_xml(tenant, row, now=now)
            return _dialplan_xml(tenant.context, "callback_reservation", [_action("unset", "cc_exit_keys"), _action("park", "")])
        if dest == CALLBACK_REJOIN:
            return self._rejoin_xml(tenant, row, now=now)
        if policy is None or row.expires_at <= now:
            self._finish(row, "cancelled", "policy_changed", now=now)
            return NOT_FOUND_XML
        config, line = policy
        if dest == CALLBACK_MEMBER:
            if (row.state != "reserving" or params.get("variable_other_loopback_leg_uuid") != row.anchor_uuid
                    or not params.get("Channel-Name", "").startswith("loopback/")):
                return NOT_FOUND_XML
            if row.member_uuid is not None and row.member_uuid != call_id:
                return NOT_FOUND_XML
            if not self.ledger.transition(row, ("reserving",), "reserving", now=now, member_uuid=call_id):
                return NOT_FOUND_XML
            return _dialplan_xml(tenant.context, "callback_member", [
                _action("set", f"domain_name={tenant.domain}"), _action("set", f"liwan_tenant_id={tenant.tenant_id}"),
                _action("set", f"accountcode={tenant.tenant_id}"),
                _action("set", "liwan_callback_internal=true"), _action("set", "cc_export_vars=liwan_callback_internal"),
                _action("set", f"liwan_queue_id={row.queue_id}"), _action("set", "loopback_bowout=false"),
                _action("set", f"cc_base_score={max(0, now - row.joined_at)}"),
                _action("set", "liwan_callback_expiry_task=${sched_api(+" + str(max(1, row.expires_at - now))
                        + f" liwan_callback_{row.source_uuid} uuid_kill ${{uuid}} ALLOTTED_TIMEOUT)}}"),
                _action("callcenter", queue_name(tenant, row.queue_id)), _action("hangup", "NORMAL_CLEARING")])
        if dest == CALLBACK_DIAL:
            if call_id != row.anchor_uuid or not self.ledger.transition(row, ("dialing",), "delivering", now=now):
                return NOT_FOUND_XML
            actions = [*_tenant_call_actions(tenant, direction="out", line_id=line.line_id),
                       _action("set", "liwan_callback_internal=false"), _action("set", "liwan_auto_answered=true"),
                       _action("unset", "liwan_queue_id"), _action("set", f"destination_number={row.caller}"),
                       _action("set", f"liwan_inbound_did={row.caller}"),
                       _action("export", f"nolocal:liwan_ivr_parent_uuid={row.anchor_uuid}"),
                       *_outbound_line_actions(tenant, line, row.caller, caller_key=f"callback_{row.queue_id}",
                                               rate_realm="liwan_co_rate", per_minute=min(5, tenant.max_outbound_per_minute),
                                               settings=self.settings),
                       _action("set", "call_timeout=30")]
            if config.recording == "policy":
                actions += _recording_actions(tenant, self.settings, self.store, self.esl.sound_available, caller_answered=True)
            actions += [_outbound_bridge_action(tenant, line, row.caller, pcmu=True), _action("hangup", "NORMAL_CLEARING")]
            return _dialplan_xml(tenant.context, "callback_delivery", actions)
        return NOT_FOUND_XML

    def _rejoin_xml(self, tenant, row, *, now: int):
        from pbx_agent.callcenter import no_answer_destination, queue_name
        from pbx_agent.xml_curl import _action, _dialplan_xml
        config = self.store.get_queue(tenant.tenant_id, queue_id=row.queue_id)
        if config is None or not config.active:
            return _dialplan_xml(tenant.context, "callback_unavailable", [_action("hangup", "NORMAL_TEMPORARY_FAILURE")])
        return _dialplan_xml(tenant.context, "callback_rejoin", [
            _action("unset", "cc_exit_keys"), _action("unset", "cc_exit_key"), _action("unset", "liwan_callback_token"),
            _action("set", "cc_base_score=0"),
            _action("set", f"liwan_callback_timeout_token={self.token(tenant, row, 'timeout')}"),
            _action("set", "liwan_callback_source_task=${sched_api(+" + str(max(1, row.expires_at - now))
                    + f" liwan_callback_source_{row.source_uuid} uuid_broadcast ${{uuid}} "
                    + f"'execute_extension::{CALLBACK_TIMEOUT} XML {tenant.context}' aleg)}}"),
            _action("callcenter", queue_name(tenant, row.queue_id)),
            _action("transfer", f"{no_answer_destination(row.queue_id)} XML {tenant.context}")])
