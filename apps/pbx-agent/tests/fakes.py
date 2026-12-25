"""The stand-ins of the FreeSWITCH cell agent's tests: ESL command runner, CellStore, HTTP recorder and factories."""

from __future__ import annotations

import contextlib
import sys
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING

_SRC = str(Path(__file__).resolve().parents[1] / "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from pbx_agent.cell_db import (  # noqa: E402
    CellStoreError,
    ExtensionSessionRow,
    LineRouteRow,
    LineRow,
    QueueConfigRow,
    QueueMemberRow,
    QueueRevisionConflict,
    QueueRow,
    RecordingConfigRow,
    SessionOwnershipConflict,
    TenantPurgeResult,
    _select_ip_did_match,
    parse_gateway_name,
)
from pbx_agent.hours import BusinessHoursRow  # noqa: E402
from pbx_agent.object_storage import ObjectRefusedError, ObjectStorageError  # noqa: E402
from pbx_agent.settings import Settings  # noqa: E402
from pbx_agent.tenants import RecordingBucketConfig, TenantConfig, TenantRegistry  # noqa: E402

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Sequence


def registration_listing(*users: str) -> str:
    """The reply of ``sofia status profile <profile> reg`` with one registration per ``user@domain``."""
    entries = "".join(
        f"Call-ID:    \t{index}\nUser:       \t{user}\nContact:    \t\"\" <sip:{user}>\n"
        f"Auth-User:  \t{user.partition('@')[0]}\nMWI-Account:\t{user}\n\n"
        for index, user in enumerate(users)
    )
    return f"\nRegistrations:\n{'=' * 97}\n{entries}Total items returned: {len(users)}\n{'=' * 97}\n"


class FakeEsl:
    """In-memory ESL ``command(cmd) -> str`` stand-in recording every FreeSWITCH command issued."""

    def __init__(self, answers: dict[str, str | Exception] | None = None) -> None:
        self.answers: dict[str, str | Exception] = dict(answers or {})
        self.commands: list[str] = []
        self.gates: dict[str, threading.Event] = {}
        self.blocked = threading.Event()

    def hold(self, cmd: str) -> threading.Event:
        """Make ``cmd`` block, like a hung FreeSWITCH, until the returned event is set (the wait gives up after 10 s)."""
        self.gates[cmd] = threading.Event()
        return self.gates[cmd]

    def __call__(self, cmd: str) -> str:
        self.commands.append(cmd)
        if cmd in self.gates:
            self.blocked.set()
            self.gates[cmd].wait(timeout=10)
        if cmd in self.answers:
            answer = self.answers[cmd]
            if isinstance(answer, Exception):
                raise answer
            return answer
        if cmd == "status":
            return "UP 0 years, 0 days, 1 hour, 0 minutes\nFreeSWITCH (Version 1.10.12) is ready\n"
        if cmd == "show channels as json":
            return '{"row_count":0,"rows":[]}'
        if cmd.startswith("file_exists "):
            return "true"
        if cmd.startswith("uuid_record "):
            return "+OK Success\n"
        if cmd == "sofia status profile internal reg":
            return registration_listing()
        if cmd.startswith("sofia profile external "):
            return "+OK\n"
        return "+OK\n"


class Recorder:
    """Stands in for HTTP POST to Odoo: records every attempt and returns scripted answers."""

    def __init__(self, answers: list) -> None:
        self.answers = answers
        self.calls: list[dict] = []

    def __call__(self, url: str, body: bytes, headers: dict[str, str], timeout: float) -> int:
        self.calls.append({"url": url, "body": body, "headers": headers, "timeout": timeout})
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


class FakeCellStore:
    """In-memory multi-tenant stand-in for ``PostgresCellStore`` strictly partitioned by ``tenant_id``."""

    def __init__(
        self,
        *,
        fail_on: set[str] | None = None,
        clock: Callable[[], float] = time.time,
        is_reachable: bool = True,
    ) -> None:
        self.fail_on: set[str] = set(fail_on or ())
        self._clock = clock
        self.is_reachable = is_reachable
        self.calls: list[tuple[str, dict[str, object]]] = []
        self.tenants: dict[str, dict[str, str]] = {}
        self.business_hours: dict[tuple[str, int], BusinessHoursRow] = {}
        self.ivr = {}
        self.routing = {}
        self.routing_cleared = set()
        self.extension_companies: dict[tuple[str, str], int] = {}
        self.extensions: dict[tuple[str, str], bool] = {}
        self.sessions: dict[tuple[str, str], ExtensionSessionRow] = {}
        self.lines: dict[tuple[str, int], LineRow] = {}
        self.gateway_reload_pending: set[tuple[str, int]] = set()
        self.gateway_tokens: dict[tuple[str, int], str] = {}
        self._token_counter = 0
        self.inbound_routes: dict[tuple[str, str], tuple[int, str, str]] = {}
        self.recording_config: dict[str, RecordingConfigRow] = {}
        self.queues: dict[tuple[str, int], QueueRow] = {}
        self.queue_tombstones = set()
        self.queue_config: dict[str, QueueConfigRow] = {}
        self.agent_statuses: dict[tuple[str, str], str] = {}

    def _check_failure(self, op: str) -> None:
        if op in self.fail_on:
            raise CellStoreError("cell database operation failed")

    def upsert_ivr(self, ivr):
        self._check_failure("upsert_ivr")
        current = self.ivr.get((ivr.tenant_id, ivr.company_id))
        if current is not None and current.revision >= ivr.revision:
            if current.revision == ivr.revision and current != ivr:
                from pbx_agent.ivr import IvrRevisionConflict
                raise IvrRevisionConflict("activation revision has different content")
            return False, current.revision
        self.ivr[(ivr.tenant_id, ivr.company_id)] = ivr
        return True, ivr.revision

    def get_ivr(self, tenant_id, *, company_id):
        self._check_failure("get_ivr")
        return self.ivr.get((tenant_id, company_id))

    def list_ivr(self, tenant_id):
        self._check_failure("list_ivr")
        return tuple(row for (tid, _), row in self.ivr.items() if tid == tenant_id)

    def reachable(self) -> bool:
        return self.is_reachable

    def check_schema(self) -> None:
        self._check_failure("check_schema")

    def sync_tenants(self, tenants: Sequence[TenantConfig]) -> None:
        self.calls.append(("sync_tenants", {"tenant_ids": [t.tenant_id for t in tenants]}))
        self._check_failure("sync_tenants")
        for t in tenants:
            self.tenants[t.tenant_id] = {
                "domain": t.domain,
                "database": t.database,
                "static_ip": t.static_address or "",
            }

    def upsert_extension_session(
        self,
        tenant_id: str,
        *,
        extension: str,
        auth_id: str,
        auth_username: str,
        password: str,
        expires_at: float,
        drop_auth_ids: Sequence[str] = (),
        company_id: int | None = None,
    ) -> None:
        payload: dict[str, object] = {
            "tenant_id": tenant_id,
            "extension": extension,
            "auth_id": auth_id,
            "auth_username": auth_username,
            "password": password,
            "expires_at": expires_at,
            "drop_auth_ids": list(drop_auth_ids),
        }
        self.calls.append(("upsert_extension_session", payload))
        self._check_failure("upsert_extension_session")
        existing_company = self.extension_companies.get((tenant_id, extension))
        if company_id is not None and existing_company not in (None, company_id):
            raise SessionOwnershipConflict("extension company ownership differs")
        if company_id is not None:
            self.extension_companies[(tenant_id, extension)] = company_id
        self.extensions[(tenant_id, extension)] = True
        self.sessions[(tenant_id, auth_id)] = ExtensionSessionRow(
            tenant_id=tenant_id,
            extension=extension,
            auth_id=auth_id,
            auth_username=auth_username,
            password=password,
            expires_at=expires_at,
        )
        for dropped in drop_auth_ids:
            self.sessions.pop((tenant_id, dropped), None)

    def revoke_extension_sessions(
        self,
        tenant_id: str,
        *,
        extension: str,
        auth_ids: Sequence[str] = (),
    ) -> None:
        payload: dict[str, object] = {
            "tenant_id": tenant_id,
            "extension": extension,
            "auth_ids": list(auth_ids),
        }
        self.calls.append(("revoke_extension_sessions", payload))
        self._check_failure("revoke_extension_sessions")
        if auth_ids:
            for auth_id in auth_ids:
                row = self.sessions.get((tenant_id, auth_id))
                if row is not None and row.extension == extension:
                    del self.sessions[(tenant_id, auth_id)]
        else:
            for key in [k for k, v in self.sessions.items() if k[0] == tenant_id and v.extension == extension]:
                del self.sessions[key]

    def set_extension_active(self, tenant_id: str, *, extension: str, active: bool, company_id: int | None = None) -> None:
        self.calls.append(("set_extension_active", {"tenant_id": tenant_id, "extension": extension, "active": active}))
        self._check_failure("set_extension_active")
        if not active or (company_id is not None and self.extension_companies.get((tenant_id, extension)) != company_id):
            self.routing_cleared.add((tenant_id, extension))
        self.extensions[(tenant_id, extension)] = active
        if company_id is not None:
            self.extension_companies[(tenant_id, extension)] = company_id

    def is_extension_active(self, tenant_id: str, *, extension: str) -> bool:
        return bool(self.extensions.get((tenant_id, extension), False))

    def list_active_sessions(
        self,
        tenant_id: str,
        *,
        extension: str | None = None,
        auth_username: str | None = None,
        now: float | None = None,
    ) -> list[ExtensionSessionRow]:
        moment = self._clock() if now is None else now
        rows = [
            row
            for (tid, _aid), row in self.sessions.items()
            if tid == tenant_id
            and row.expires_at > moment
            and (extension is None or row.extension == extension)
            and (auth_username is None or row.auth_username == auth_username)
        ]
        rows.sort(key=lambda r: r.expires_at, reverse=True)
        return rows

    def upsert_line(
        self,
        tenant_id: str,
        *,
        line_id: int,
        kind: str,
        mode: str,
        auth_method: str,
        provider_host: str | None,
        provider_port: int,
        auth_username: str | None,
        auth_password: str | None,
        outbound_format: str | None,
        caller_id: str | None,
        max_concurrent: int,
        active: bool,
        is_default_outbound: bool,
        routes: Sequence[LineRouteRow],
        company_id: int | None = None,
    ) -> str | None:
        payload: dict[str, object] = {
            "tenant_id": tenant_id,
            "line_id": line_id,
            "kind": kind,
            "mode": mode,
            "auth_method": auth_method,
            "provider_host": provider_host,
            "provider_port": provider_port,
            "auth_username": auth_username,
            "auth_password": auth_password,
            "outbound_format": outbound_format,
            "caller_id": caller_id,
            "max_concurrent": max_concurrent,
            "active": active,
            "is_default_outbound": is_default_outbound,
            "routes": list(routes),
        }
        self.calls.append(("upsert_line", payload))
        self._check_failure("upsert_line")
        effective_default = bool(active and is_default_outbound)
        if effective_default:
            for (tid, lid), existing_line in list(self.lines.items()):
                if (tid == tenant_id and lid != line_id and existing_line.company_id == company_id
                        and existing_line.is_default_outbound):
                    self.lines[(tid, lid)] = LineRow(
                        tenant_id=existing_line.tenant_id,
                        line_id=existing_line.line_id,
                        kind=existing_line.kind,
                        mode=existing_line.mode,
                        auth_method=existing_line.auth_method,
                        provider_host=existing_line.provider_host,
                        provider_port=existing_line.provider_port,
                        auth_username=existing_line.auth_username,
                        auth_password=existing_line.auth_password,
                        outbound_format=existing_line.outbound_format,
                        caller_id=existing_line.caller_id,
                        max_concurrent=existing_line.max_concurrent,
                        active=existing_line.active,
                        is_default_outbound=False,
                        routes=existing_line.routes,
                        company_id=existing_line.company_id,
                    )
        existing = self.lines.get((tenant_id, line_id))
        kept_pw = auth_password if auth_password is not None else (existing.auth_password if existing else None)
        route_rows = tuple(routes) if active else ()
        line = LineRow(
            tenant_id=tenant_id,
            line_id=line_id,
            kind=kind,
            mode=mode,
            auth_method=auth_method,
            provider_host=provider_host,
            provider_port=provider_port,
            auth_username=auth_username,
            auth_password=kept_pw,
            outbound_format=outbound_format,
            caller_id=caller_id,
            max_concurrent=max_concurrent,
            active=active,
            is_default_outbound=effective_default,
            routes=route_rows,
            company_id=company_id,
        )
        self.lines[(tenant_id, line_id)] = line
        for key in [k for k, v in self.inbound_routes.items() if k[0] == tenant_id and v[0] == line_id]:
            del self.inbound_routes[key]
        if active:
            for route in routes:
                self.inbound_routes[(tenant_id, route.did)] = (line_id, route.target_type, route.target_ref)
        key = (tenant_id, line_id)
        before = existing.gateway_signature if existing is not None else None
        if before != line.gateway_signature:
            self.gateway_reload_pending.add(key)
        self._token_counter += 1
        self.gateway_tokens[key] = f"token-{self._token_counter}"
        return self.gateway_tokens[key] if key in self.gateway_reload_pending else None

    def clear_gateway_reload(self, tenant_id: str, *, line_id: int, token: str) -> None:
        self.calls.append(("clear_gateway_reload", {"tenant_id": tenant_id, "line_id": line_id, "token": token}))
        self._check_failure("clear_gateway_reload")
        if self.gateway_tokens.get((tenant_id, line_id)) == token:
            self.gateway_reload_pending.discard((tenant_id, line_id))

    def close(self) -> None:
        self.calls.append(("close", {}))

    def find_tenant_database(self, tenant_id: str) -> str | None:
        self._check_failure("find_tenant_database")
        info = self.tenants.get(tenant_id)
        return None if info is None else info.get("database")

    def find_tenant_id_by_database(self, database: str) -> str | None:
        self._check_failure("find_tenant_id_by_database")
        for tid, info in self.tenants.items():
            if info.get("database") == database:
                return tid
        return None

    def get_callback_policy(self, tenant_id: str, *, queue_id: int, line_id: int):
        self._check_failure("get_callback_policy")
        if not self.is_reachable:
            raise CellStoreError("cell database unavailable")
        config = self.queues.get((tenant_id, queue_id))
        inbound = self.lines.get((tenant_id, line_id))
        outbound = self.get_default_outbound_line(tenant_id, company_id=None if config is None else config.company_id)
        return None if config is None or inbound is None or outbound is None else (config, inbound, outbound)

    def is_owned_phone(self, candidates: tuple[str, ...]) -> bool:
        self._check_failure("is_owned_phone")
        return any(line.caller_id in candidates or any(route.did in candidates for route in line.routes)
                   for line in self.lines.values())

    def list_tenant_line_ids(self, tenant_id: str) -> tuple[int, ...]:
        self._check_failure("list_tenant_line_ids")
        return tuple(sorted(lid for (tid, lid), line in self.lines.items() if tid == tenant_id and line.mode == "a"))

    def purge_tenant(self, tenant_id: str) -> TenantPurgeResult:
        self.calls.append(("purge_tenant", {"tenant_id": tenant_id}))
        self._check_failure("purge_tenant")
        line_ids = tuple(sorted(lid for (tid, lid), line in self.lines.items() if tid == tenant_id and line.mode == "a"))
        deleted = 0
        for mapping in (
            self.inbound_routes, self.lines, self.sessions, self.extensions, self.queues,
            self.agent_statuses, self.business_hours, self.extension_companies, self.ivr, self.routing,
        ):
            keys = [k for k in mapping if k[0] == tenant_id]
            for k in keys:
                del mapping[k]
                deleted += 1
        for per_tenant in (self.recording_config, self.queue_config):
            if per_tenant.pop(tenant_id, None) is not None:
                deleted += 1
        self.gateway_reload_pending = {key for key in self.gateway_reload_pending if key[0] != tenant_id}
        self.gateway_tokens = {key: token for key, token in self.gateway_tokens.items() if key[0] != tenant_id}
        tenant_existed = self.tenants.pop(tenant_id, None) is not None
        if tenant_existed:
            deleted += 1
        return TenantPurgeResult(existed=tenant_existed or deleted > 0, line_ids=line_ids, rows_deleted=deleted)

    def delete_line(self, tenant_id: str, *, line_id: int) -> None:
        self.calls.append(("delete_line", {"tenant_id": tenant_id, "line_id": line_id}))
        self._check_failure("delete_line")
        self.lines.pop((tenant_id, line_id), None)
        self.gateway_reload_pending.discard((tenant_id, line_id))
        self.gateway_tokens.pop((tenant_id, line_id), None)
        for key in [k for k, v in self.inbound_routes.items() if k[0] == tenant_id and v[0] == line_id]:
            del self.inbound_routes[key]

    def get_line(self, tenant_id: str, *, line_id: int) -> LineRow | None:
        return self.lines.get((tenant_id, line_id))

    def list_active_gateways(self) -> list[LineRow]:
        rows = [line for line in self.lines.values() if line.mode == "a" and line.active]
        rows.sort(key=lambda r: (r.tenant_id, r.line_id))
        return rows

    def get_default_outbound_line(self, tenant_id: str, *, company_id: int | None = None) -> LineRow | None:
        matches = [
            line
            for (tid, _lid), line in self.lines.items()
            if tid == tenant_id and line.active and line.is_default_outbound and line.company_id == company_id
        ]
        matches.sort(key=lambda r: r.line_id)
        return matches[0] if matches else None

    def get_extension_company(self, tenant_id: str, *, extension: str) -> int | None:
        return self.extension_companies.get((tenant_id, extension))

    def find_mode_b_line_by_username(self, tenant_id: str, auth_username: str) -> LineRow | None:
        matches = [
            line
            for (tid, _lid), line in self.lines.items()
            if tid == tenant_id and line.mode == "b" and line.active and line.auth_username == auth_username
        ]
        matches.sort(key=lambda r: r.line_id)
        return matches[0] if matches else None

    def find_inbound_route(self, tenant_id: str, did: str) -> tuple[int, str, str] | None:
        return self.inbound_routes.get((tenant_id, did))

    def find_line_by_gateway_name(self, gw_name: str) -> LineRow | None:
        parsed = parse_gateway_name(gw_name)
        if parsed is None:
            return None
        return self.get_line(parsed[0], line_id=parsed[1])

    def find_inbound_by_ip_and_did(
        self,
        source_ip: str,
        did: str,
        *,
        local_ip: str | Sequence[str] | None = None,
    ) -> tuple[str, int, str, str] | None:
        ip_clean = source_ip.strip().lower()
        candidates: list[tuple[str, int, str, str, str | None]] = []
        for (tid, route_did), (line_id, target_type, target_ref) in self.inbound_routes.items():
            if route_did != did:
                continue
            line = self.lines.get((tid, line_id))
            if (
                line is not None
                and line.active
                and line.mode == "a"
                and line.auth_method == "ip"
                and (line.provider_host or "").lower() == ip_clean
            ):
                static_ip = self.tenants.get(tid, {}).get("static_ip") or None
                candidates.append((tid, line_id, target_type, target_ref, static_ip))
        return _select_ip_did_match(candidates, local_ip)

    def upsert_extension_routing(self, row):
        from pbx_agent.routing import RoutingRevisionConflict, validate_routing
        key = row.tenant_id, row.extension
        current = self.routing.get(key)
        if current is not None and row.revision <= current.revision:
            if row == current and key not in self.routing_cleared:
                return
            raise RoutingRevisionConflict("stale routing")
        validate_routing(self, row)
        self.routing[key] = row
        self.routing_cleared.discard(key)

    def get_extension_routing(self, tenant_id, *, extension):
        key = tenant_id, extension
        row = self.routing.get(key)
        if row and key not in self.routing_cleared and self.destination_belongs_to_company(
            tenant_id, company_id=row.company_id, target_type="extension", target=extension,
        ):
            return row
        return None

    def upsert_business_hours(self, hours: BusinessHoursRow) -> tuple[bool, int]:
        self._check_failure("upsert_business_hours")
        current = self.business_hours.get((hours.tenant_id, hours.company_id))
        if current is None or hours.revision > current.revision:
            self.business_hours[(hours.tenant_id, hours.company_id)] = hours
            return True, hours.revision
        return False, current.revision

    def get_business_hours(self, tenant_id: str, *, company_id: int) -> BusinessHoursRow | None:
        return self.business_hours.get((tenant_id, company_id))

    def destination_belongs_to_company(self, tenant_id: str, *, company_id: int, target_type: str, target: str) -> bool:
        if target_type == "queue":
            queue = self.get_queue(tenant_id, queue_id=int(target))
            return queue is not None and queue.active and queue.company_id == company_id
        return self.extensions.get((tenant_id, target), False) and self.extension_companies.get((tenant_id, target)) == company_id

    def upsert_recording_config(self, tenant_id: str, *, policy: str, announce: bool) -> None:
        payload: dict[str, object] = {"tenant_id": tenant_id, "policy": policy, "announce": announce}
        self.calls.append(("upsert_recording_config", payload))
        self._check_failure("upsert_recording_config")
        self.recording_config[tenant_id] = RecordingConfigRow(tenant_id=tenant_id, policy=policy, announce=announce)

    def get_recording_config(self, tenant_id: str) -> RecordingConfigRow | None:
        return self.recording_config.get(tenant_id)

    def upsert_queue(self, queue: QueueRow) -> None:
        self.calls.append(("upsert_queue", {"tenant_id": queue.tenant_id, "queue_id": queue.queue_id}))
        self._check_failure("upsert_queue")
        current = self.queues.get((queue.tenant_id, queue.queue_id))
        if ((queue.tenant_id, queue.queue_id) in self.queue_tombstones
                or current is not None and (queue.callback_revision < current.callback_revision
                    or queue.callback_revision == current.callback_revision > 0 and queue != current)):
            raise QueueRevisionConflict("queue revision conflict")
        self.queues[(queue.tenant_id, queue.queue_id)] = queue

    def delete_queue(self, tenant_id: str, *, queue_id: int) -> None:
        self.calls.append(("delete_queue", {"tenant_id": tenant_id, "queue_id": queue_id}))
        self._check_failure("delete_queue")
        self.queues.pop((tenant_id, queue_id), None)
        self.queue_tombstones.add((tenant_id, queue_id))

    def list_queues(self, tenant_id: str) -> list[QueueRow]:
        return [self.queues[key] for key in sorted(self.queues) if key[0] == tenant_id]

    def get_queue(self, tenant_id: str, *, queue_id: int) -> QueueRow | None:
        return self.queues.get((tenant_id, queue_id))

    def find_queue_by_number(self, tenant_id: str, number: str) -> QueueRow | None:
        return next((queue for queue in self.list_queues(tenant_id) if queue.number == number), None)

    def upsert_queue_config(
        self,
        tenant_id: str,
        *,
        ring_seconds: int,
        wrap_up_seconds: int,
        auto_unavailable_missed_calls: int,
    ) -> None:
        self.calls.append(("upsert_queue_config", {"tenant_id": tenant_id}))
        self._check_failure("upsert_queue_config")
        self.queue_config[tenant_id] = QueueConfigRow(tenant_id, ring_seconds, wrap_up_seconds, auto_unavailable_missed_calls)

    def get_queue_config(self, tenant_id: str) -> QueueConfigRow | None:
        return self.queue_config.get(tenant_id)

    def upsert_agent_status(self, tenant_id: str, *, extension: str, status: str) -> None:
        self.calls.append(("upsert_agent_status", {"tenant_id": tenant_id, "extension": extension, "status": status}))
        self._check_failure("upsert_agent_status")
        self.agent_statuses[(tenant_id, extension)] = status

    def list_agent_statuses(self, tenant_id: str) -> dict[str, str]:
        return {ext: status for (tid, ext), status in self.agent_statuses.items() if tid == tenant_id}

    def list_agent_extensions(self, tenant_id: str) -> list[str]:
        self._check_failure("list_agent_extensions")
        active = {ext for (tid, ext), is_active in self.extensions.items() if tid == tenant_id and is_active}
        members = {member.extension for queue in self.list_queues(tenant_id) for member in queue.members}
        return sorted(active | members | set(self.list_agent_statuses(tenant_id)))


def queue_row(tenant_id: str) -> QueueRow:
    """A stored queue (id 4, number 700) with agent 1001."""
    return QueueRow(
        tenant_id=tenant_id,
        queue_id=4,
        name="Support",
        number="700",
        strategy="longest_idle",
        max_wait_seconds=300,
        no_answer_retries=3,
        max_waiting_callers=0,
        hold_music="default",
        position_announcement=False,
        position_announcement_seconds=45,
        recording="policy",
        no_answer_type="hangup",
        no_answer_target=None,
        active=True,
        members=(QueueMemberRow(extension="1001", position=1),),
    )


def queue_payload(database: str = "liwan_acme", **overrides: object) -> dict:
    """A valid ``PUT /queues/{queue_id}`` body as Odoo sends it."""
    return {
        "database": database,
        "name": "Support",
        "number": "700",
        "strategy": "longest_idle",
        "max_wait_seconds": 300,
        "no_answer_retries": 3,
        "max_waiting_callers": 0,
        "hold_music": "default",
        "position_announcement": False,
        "position_announcement_seconds": 45,
        "recording": "policy",
        "no_answer": {"type": "hangup", "target": None},
        "members": [{"extension": "1001", "position": 2}, {"extension": "1002", "position": 1}],
        "active": True,
        **overrides,
    }


class FakeObjectStore:
    """In-memory multi-bucket S3/OCI Object Storage stand-in keyed strictly by ``(endpoint, bucket, call_id)``."""

    def __init__(self, *, fail_on: set[str] | None = None, chunk_size: int = 8) -> None:
        self.fail_on: set[str] = set(fail_on or ())
        self.refused: set[str] = set()
        self._chunk_size = chunk_size
        self.objects: dict[tuple[str, str, str], bytes] = {}
        self.calls: list[dict[str, str]] = []

    def _record(self, op: str, cfg: RecordingBucketConfig, call_id: str) -> None:
        self.calls.append(
            {
                "op": op,
                "endpoint": cfg.endpoint,
                "region": cfg.region,
                "bucket": cfg.bucket,
                "prefix": cfg.prefix,
                "call_id": call_id,
                "access_key": cfg.access_key,
                "secret_key": cfg.secret_key,
            }
        )

    def _check_fail(self, op: str, cfg: RecordingBucketConfig) -> None:
        if op in self.fail_on or f"{op}:{cfg.bucket}" in self.fail_on:
            raise ObjectStorageError(f"simulated object storage {op} failure")

    def _key(self, cfg: RecordingBucketConfig, call_id: str) -> tuple[str, str, str]:
        return (cfg.endpoint.lower(), cfg.bucket.lower(), call_id)

    def put_file(self, bucket_cfg: RecordingBucketConfig, call_id: str, local_path: Path) -> None:
        self._record("put_file", bucket_cfg, call_id)
        self._check_fail("put_file", bucket_cfg)
        self.objects[self._key(bucket_cfg, call_id)] = local_path.read_bytes()

    def exists(self, bucket_cfg: RecordingBucketConfig, call_id: str) -> bool:
        self._record("exists", bucket_cfg, call_id)
        self._check_fail("exists", bucket_cfg)
        return self._key(bucket_cfg, call_id) in self.objects

    def open_stream(
        self,
        bucket_cfg: RecordingBucketConfig,
        call_id: str,
    ) -> tuple[Iterator[bytes], int | None] | None:
        self._record("open_stream", bucket_cfg, call_id)
        self._check_fail("open_stream", bucket_cfg)
        data = self.objects.get(self._key(bucket_cfg, call_id))
        if data is None:
            return None
        size = len(data)
        chunk_size = self._chunk_size

        def _gen() -> Iterator[bytes]:
            for idx in range(0, size, chunk_size):
                yield data[idx : idx + chunk_size]

        return _gen(), size

    def delete(self, bucket_cfg: RecordingBucketConfig, call_id: str) -> bool:
        self._record("delete", bucket_cfg, call_id)
        self._check_fail("delete", bucket_cfg)
        if call_id in self.refused:
            raise ObjectRefusedError("simulated object under a retention lock")
        return self.objects.pop(self._key(bucket_cfg, call_id), None) is not None

    def deletions(self) -> contextlib.AbstractContextManager[FakeObjectStore]:
        return contextlib.nullcontext(self)


def make_bucket(
    tenant_id: str = "acme",
    *,
    endpoint: str = "https://ns.compat.objectstorage.me-riyadh-1.oraclecloud.com",
    region: str = "me-riyadh-1",
    bucket: str | None = None,
    access_key: str | None = None,
    secret_key: str | None = None,
    prefix: str = "telephony/recordings",
) -> RecordingBucketConfig:
    return RecordingBucketConfig(
        endpoint=endpoint,
        region=region,
        bucket=bucket or f"liwan-{tenant_id}-recordings",
        access_key=access_key or f"ak-{tenant_id}-key",
        secret_key=secret_key or f"sk-{tenant_id}-secret-value",
        prefix=prefix,
    )


def make_tenant(
    tenant_id: str = "acme",
    *,
    domain: str | None = None,
    database: str | None = None,
    public_host: str | None = None,
    events_key: bytes | None = None,
    reverse_key: bytes | None = None,
    sip_host: str | None = None,
    sip_port: int = 5060,
    static_address: str | None = None,
    max_concurrent_calls: int = 20,
    max_outbound_per_minute: int = 30,
    max_recording_bytes: int = 5 * 1024 * 1024 * 1024,
    international_calls: bool = False,
    recording_storage: RecordingBucketConfig | None = None,
) -> TenantConfig:
    host = public_host or f"{tenant_id}.example.test"
    dom = domain or host
    db = database or f"liwan_{tenant_id}"
    return TenantConfig(
        tenant_id=tenant_id,
        domain=dom,
        database=db,
        public_host=host,
        public_ws_url=f"wss://{host}/ws",
        odoo_events_url=f"http://{tenant_id}.odoo.test/api/v1/telephony/events",
        events_key=events_key or bytes.fromhex("ab" * 32),
        reverse_key=reverse_key or bytes.fromhex("cd" * 32),
        sip_host=sip_host or f"sip.{host}",
        sip_port=sip_port,
        static_address=static_address,
        max_concurrent_calls=max_concurrent_calls,
        max_outbound_per_minute=max_outbound_per_minute,
        max_recording_bytes=max_recording_bytes,
        international_calls=international_calls,
        recording_storage=recording_storage,
    )


def make_settings(
    tmp: Path,
    *,
    tenants: Sequence[TenantConfig] | None = None,
    cdr_dir: Path | None = None,
    session_seconds: int = 120,
    session_overlap_seconds: int = 30,
    stun_url: str | None = "stun:stun.example.test:3478",
    turn_url: str | None = "turns:turn.example.test:5349",
    turn_secret: str | None = "t" * 32,
    sip_tls: bool = False,
    sip_tls_cert_dir: str = "/etc/freeswitch-tls",
    admin_token: str | None = None,
) -> Settings:
    recordings = tmp / "recordings"
    recordings.mkdir(exist_ok=True)
    registry = TenantRegistry(list(tenants) if tenants is not None else [make_tenant()])
    return Settings(
        cell_id="cell-1",
        esl_host="127.0.0.1",
        esl_port=8021,
        esl_password="esl-secret-password",
        xml_curl_secret="xml-curl-shared-secret",
        cell_db_url="postgresql://cell:cellpass@cell-db:5432/telephony_cell",
        tenants=registry,
        recordings_dir=recordings,
        recordings_min_free_bytes=0,
        queue_path=tmp / "queue.sqlite3",
        reconcile_seconds=300,
        cdr_dir=cdr_dir,
        listen_host="127.0.0.1",
        listen_port=8601,
        stun_url=stun_url,
        turn_url=turn_url,
        turn_secret=turn_secret,
        session_seconds=session_seconds,
        session_overlap_seconds=session_overlap_seconds,
        sip_tls=sip_tls,
        sip_tls_cert_dir=sip_tls_cert_dir,
        admin_token=admin_token,
    )
