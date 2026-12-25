"""The 23 private routes Odoo calls on the FreeSWITCH cell agent, authenticated with per-tenant reverse HMAC-SHA256.

Every request verifies ``X-Liwan-Telephony-Timestamp``, ``X-Liwan-Telephony-Signature`` and
``X-Liwan-Telephony-Database`` over ``<timestamp>\\n<METHOD>\\n<path>\\n<raw_body>`` by resolving
``database`` in ``TenantRegistry`` and checking the signature strictly against THAT tenant's derived
``reverse_key``. Unknown databases and cross-tenant key/database mismatches are rejected immediately.
"""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
import threading
import time
import weakref
from dataclasses import fields
from typing import TYPE_CHECKING, Literal, TypeVar

from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, ValidationError, model_validator

from pbx_agent.callcenter import agent_name
from pbx_agent.cell_db import CellStoreError, LineRouteRow, QueueMemberRow, QueueRevisionConflict, QueueRow, SessionOwnershipConflict
from pbx_agent.destinations import E164_PATTERN, EXTENSION_NUMBER, TARGET_PATTERNS
from pbx_agent.esl import EslError
from pbx_agent.hours import BusinessHoursRequest
from pbx_agent.ivr import MAX_IVR_BODY_BYTES, IvrPrompt, IvrPromptRef, IvrRequest, IvrRevisionConflict, IvrTenantPurged, PromptMedia
from pbx_agent.object_storage import ObjectRefusedError, ObjectStorageError, RecordingObjectStore, S3RecordingStore
from pbx_agent.queue_status import MAX_QUEUES, QueueStatus
from pbx_agent.recordings import (
    delete_tenant_recording,
    recording_available,
    recording_usage,
    stop_recordings,
    sweep_recordings,
)
from pbx_agent.routing import ExtensionRoutingRequest, RoutingRevisionConflict
from pbx_agent.signing import (
    CALL_ID,
    DATABASE_HEADER,
    EVENT_SIGNATURE_HEADER,
    EVENT_TIMESTAMP_HEADER,
    HEX_SIGNATURE,
    TIMESTAMP_VALUE,
    recording_token,
    verify_reverse_request,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

    from pbx_agent.callcenter import CallCenter
    from pbx_agent.cell_db import CellStore
    from pbx_agent.esl import EslClient
    from pbx_agent.queue import EventQueue
    from pbx_agent.sessions import SessionManager
    from pbx_agent.settings import Settings
    from pbx_agent.tenants import TenantConfig

log = logging.getLogger(__name__)

LINK_SECONDS = 60
LINK_CLOCK_TOLERANCE_SECONDS = 300
MAX_RECORDING_DELETIONS = 500
# Odoo's shortest retention is one day: a sweep cutoff younger than that, clock drift aside, is refused.
MIN_SWEEP_AGE_SECONDS = 86400 - 300
# Odoo waits ``AGENT_TIMEOUT_SECONDS = 5`` (liwan_telephony ``agent_client.py``) for a line sync and rolls its own save back on
# a timeout. The route therefore answers within this many seconds of arriving, counted from the start of the handler: the
# verification and the cell write use part of it and the FreeSWITCH phase after the write gets what is left. A reload still
# running then is answered as pending and finishes in the background. Only this wait is bounded: the verification and the cell
# write themselves are not (the cell database's own connect timeout is 5 s), so a slow cell can still exceed Odoo's wait.
LINE_SYNC_BUDGET_SECONDS = 3.0

_ModelT = TypeVar("_ModelT", bound=BaseModel)


class RegistrationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    extension: str = Field(pattern=r"^[0-9]{2,10}$")
    database: str = Field(min_length=1, max_length=64)
    company_id: StrictInt | None = Field(default=None, gt=0)


class RegistrationAnswer(BaseModel):
    ws_url: str
    extension: str
    auth_username: str
    password: str
    ice_servers: list[dict]
    expires_in_seconds: int


class ExtensionUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    database: str = Field(min_length=1, max_length=64)
    active: StrictBool
    company_id: StrictInt | None = Field(default=None, gt=0)


class LinkRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    linkedid: str = Field(min_length=1, max_length=128)
    database: str = Field(min_length=1, max_length=64)
    expires_at: StrictInt


class RecordingConfigRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    database: str = Field(min_length=1, max_length=64)
    policy: Literal["always", "off"]
    announce: StrictBool


class RecordingStopRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    database: str = Field(min_length=1, max_length=64)


class RecordingDeleteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    database: str = Field(min_length=1, max_length=64)
    linkedids: list[str] = Field(min_length=1, max_length=MAX_RECORDING_DELETIONS)


class RecordingSweepRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    database: str = Field(min_length=1, max_length=64)
    older_than: StrictInt


class LineRouteItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    did: str = Field(pattern=E164_PATTERN)
    target_type: Literal["extension", "queue"]
    target: str
    follow_business_hours: StrictBool = False

    @model_validator(mode="after")
    def _target_matches_type(self) -> LineRouteItem:
        if not TARGET_PATTERNS[self.target_type].fullmatch(self.target):
            raise ValueError("target does not match target_type")
        return self


class LineSyncRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    database: str = Field(min_length=1, max_length=64)
    kind: Literal["sip_trunk", "analog_gateway", "mobile_gateway"]
    mode: Literal["a", "b"]
    auth_method: Literal["ip", "credentials"]
    provider_host: str | None = Field(
        default=None, max_length=255, pattern=r"^[A-Za-z0-9](?:[A-Za-z0-9.-]{0,253}[A-Za-z0-9])?$"
    )
    provider_port: StrictInt = Field(default=5060, ge=1, le=65535)
    auth_username: str | None = Field(default=None, max_length=80, pattern=r"^[^\s;'\"@:/]+$")
    auth_password: str | None = Field(default=None, max_length=128, pattern=r"^[^\r\n]+$")
    outbound_format: str | None = Field(default=None, max_length=16, pattern=r"^[0-9+]*$")
    caller_id: str | None = Field(default=None, max_length=32, pattern=r"^\+?[0-9]{1,31}$")
    max_concurrent: StrictInt = Field(default=10, ge=1, le=1000)
    active: StrictBool
    is_default_outbound: StrictBool
    generate_credentials: StrictBool = False
    # Odoo's "Test line" asks for a reload even when nothing changed, so an admin can force the trunk to register again.
    reload_gateway: StrictBool = False
    routes: list[LineRouteItem] = Field(default_factory=list, max_length=500)
    company_id: StrictInt | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def _hours_need_company(self) -> LineSyncRequest:
        if any(route.follow_business_hours for route in self.routes) and self.company_id is None:
            raise ValueError("business hours require company identity")
        return self


class LineTestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    database: str = Field(min_length=1, max_length=64)


class QueueNoAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["extension", "queue", "announcement", "external", "hangup"]
    target: str | None

    @model_validator(mode="after")
    def _target_matches_type(self) -> QueueNoAnswer:
        pattern = TARGET_PATTERNS.get(self.type)
        if pattern is None:
            if self.target is not None:
                raise ValueError("hangup takes no target")
        elif self.target is None or not pattern.fullmatch(self.target):
            raise ValueError("target does not match type")
        return self


class QueueMemberItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    extension: str = Field(pattern=r"^[0-9]{2,10}$")
    position: StrictInt = Field(ge=1)


class QueueSyncRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    database: str = Field(min_length=1, max_length=64)
    company_id: StrictInt | None = Field(default=None, gt=0)
    name: str = Field(min_length=1, max_length=80)
    number: str = Field(pattern=r"^[0-9]{2,10}$")
    strategy: Literal["ring_all", "longest_idle", "round_robin", "sequential", "random", "fewest_calls"]
    max_wait_seconds: StrictInt = Field(ge=10, le=7200)
    no_answer_retries: StrictInt = Field(ge=0, le=20)
    max_waiting_callers: StrictInt = Field(ge=0, le=500)
    hold_music: Literal["default", "ringback", "silence"]
    position_announcement: StrictBool
    wait_time_announcement: StrictBool = False
    position_announcement_seconds: StrictInt = Field(ge=15, le=300)
    recording: Literal["policy", "never"]
    no_answer: QueueNoAnswer
    members: list[QueueMemberItem]
    active: StrictBool
    callback_revision: StrictInt = Field(default=0, ge=0)
    callback_expires_at: StrictInt = Field(default=0, ge=0)
    callback_enabled: StrictBool = False
    callback_delay_seconds: StrictInt = Field(default=30, ge=15, le=300)
    callback_prompt: IvrPrompt | None = None

    @model_validator(mode="after")
    def _members_are_unique(self) -> QueueSyncRequest:
        if self.callback_enabled and (self.callback_revision <= 0 or self.callback_expires_at <= 0
                                      or self.company_id is None or self.callback_prompt is None
                                      or self.callback_delay_seconds >= self.max_wait_seconds):
            raise ValueError("callback requires company, prompt and delay below maximum wait")
        if not self.callback_enabled and self.callback_prompt is not None:
            raise ValueError("disabled callback has no prompt")
        if len({member.extension for member in self.members}) != len(self.members):
            raise ValueError("an extension is listed twice")
        return self


class QueueStatusRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    database: str = Field(min_length=1, max_length=64)
    queue_ids: list[StrictInt] = Field(max_length=MAX_QUEUES)

    @model_validator(mode="after")
    def _ids_are_unique(self) -> QueueStatusRequest:
        if any(value <= 0 for value in self.queue_ids) or len(set(self.queue_ids)) != len(self.queue_ids):
            raise ValueError("queue IDs must be positive and unique")
        return self


class QueueConfigRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    database: str = Field(min_length=1, max_length=64)
    ring_seconds: StrictInt = Field(ge=5, le=120)
    wrap_up_seconds: StrictInt = Field(ge=0, le=600)
    auto_unavailable_missed_calls: StrictInt = Field(ge=0, le=20)


class AgentStatusRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    database: str = Field(min_length=1, max_length=64)
    status: Literal["available", "break", "offline"]


def _request_path(request: Request) -> str | None:
    """The exact ASCII wire path for HMAC verification, falling back to ``request.url.path``."""
    raw_path = request.scope.get("raw_path")
    if isinstance(raw_path, bytes) and raw_path:
        try:
            return raw_path.decode("ascii")
        except UnicodeDecodeError:
            return None
    return request.url.path


async def _verify_reverse(
    request: Request,
    settings: Settings,
    *,
    now: float,
    queue: EventQueue | None = None,
    max_body_bytes: int | None = None,
) -> tuple[bytes, TenantConfig]:
    """Authenticate an Odoo -> pbx-agent request strictly against the database's own ``reverse_key``."""
    if max_body_bytes is None:
        raw_body = await request.body()
    else:
        chunks = []
        size = 0
        async for chunk in request.stream():
            size += len(chunk)
            if size > max_body_bytes:
                raise HTTPException(status_code=413)
            chunks.append(chunk)
        raw_body = b"".join(chunks)
    path = _request_path(request)
    timestamp = request.headers.get(EVENT_TIMESTAMP_HEADER)
    signature = request.headers.get(EVENT_SIGNATURE_HEADER)
    database = request.headers.get(DATABASE_HEADER)
    if (
        path is None
        or not database
        or not isinstance(timestamp, str)
        or not TIMESTAMP_VALUE.fullmatch(timestamp)
        or not isinstance(signature, str)
        or not HEX_SIGNATURE.fullmatch(signature)
    ):
        raise HTTPException(status_code=401)
    tenant = settings.tenants.by_database(database)
    if tenant is None:
        raise HTTPException(status_code=403)
    if queue is not None and await run_in_threadpool(queue.is_tenant_purged, tenant.tenant_id):
        raise HTTPException(status_code=403)
    if not verify_reverse_request(
        tenant.reverse_key,
        timestamp=timestamp,
        signature=signature,
        method=request.method,
        path=path,
        body=raw_body,
        now=now,
    ):
        raise HTTPException(status_code=401)
    return raw_body, tenant


def _parse_body(raw_body: bytes, model_cls: type[_ModelT], tenant: TenantConfig) -> _ModelT:
    """Parse and validate a JSON body, enforcing that ``database`` matches the authenticated tenant."""
    try:
        data = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise HTTPException(status_code=422) from exc
    if not isinstance(data, dict):
        raise HTTPException(status_code=422)
    body_db = data.get("database")
    if isinstance(body_db, str) and body_db != tenant.database:
        raise HTTPException(status_code=403)
    try:
        return model_cls.model_validate(data)
    except ValidationError as exc:
        raise HTTPException(status_code=422) from exc


def _require_extension(extension: str) -> str:
    if not EXTENSION_NUMBER.fullmatch(extension):
        raise HTTPException(status_code=422)
    return extension


def _require_record_id(raw: str) -> int:
    if not raw.isascii() or not raw.isdigit():
        raise HTTPException(status_code=422)
    value = int(raw)
    if value < 1:
        raise HTTPException(status_code=422)
    return value


def _reload_gateway(esl: EslClient, tenant_id: str, line_id: int) -> bool:
    """Kill the line's gateway, reload the trunk ACL and rescan the external profile; ``False`` at the first step that fails."""
    return esl.kill_gateway(tenant_id, line_id) and esl.reload_acl() and esl.rescan_external()


class _LineLocks:
    """One lock per ``(tenant, line)``, so the FreeSWITCH phases of one line run one after another.

    A lock lives only while a phase holds or waits for it (the registry keeps weak references), so it never outgrows the
    reloads in flight.
    """

    def __init__(self) -> None:
        self._guard = threading.Lock()
        self._locks: weakref.WeakValueDictionary[tuple[str, int], threading.Lock] = weakref.WeakValueDictionary()

    def get(self, tenant_id: str, line_id: int) -> threading.Lock:
        with self._guard:
            lock = self._locks.get((tenant_id, line_id))
            if lock is None:
                lock = self._locks[(tenant_id, line_id)] = threading.Lock()
            return lock


def _remaining_budget(started: float, now: float) -> float:
    """What is left of ``LINE_SYNC_BUDGET_SECONDS`` for a request that began at ``started`` (monotonic seconds)."""
    return max(0.0, LINE_SYNC_BUDGET_SECONDS - (now - started))


def _reload_after_write(
    esl: EslClient, store: CellStore, locks: _LineLocks, tenant_id: str, line_id: int, body: LineSyncRequest,
    reload_token: str | None,
) -> bool:
    """The FreeSWITCH phase after a line write; ``True`` when a reload is still owed. Blocking: run it in a thread.

    A pending reload (``reload_token`` set: a changed or newly unrendered gateway, or one an earlier request failed to reload)
    always runs; an unchanged trunk is re-registered only when asked for, or when FreeSWITCH lost its gateway an earlier rescan
    never loaded. Only a reload with a ``reload_token`` is owed durably (the ``gateway_reload_pending`` flag): the other two
    triggers are re-derived from the request, so a repeated request or the next sync finds the gateway missing again.

    Phases of one line run one at a time, so a second reload never kills the gateway between the first one's rescan and its
    flag clear; the phase that runs last reads the line's current row.
    """
    with locks.get(tenant_id, line_id):
        try:
            reload_now = reload_token is not None
            if not reload_now and body.mode == "a" and body.active and body.provider_host:
                reload_now = body.reload_gateway or esl.gateway_state(tenant_id, line_id, auth_method=body.auth_method) is None
            if not reload_now:
                return False
            if not _reload_gateway(esl, tenant_id, line_id):
                return True
            if reload_token is not None:
                store.clear_gateway_reload(tenant_id, line_id=line_id, token=reload_token)
            return False
        except (EslError, CellStoreError):
            # An ESL step failed, or FreeSWITCH reloaded but the flag could not be cleared: either way it stays set.
            return True


def _watch_reload(tenant_id: str, line_id: int, phase: asyncio.Future[bool]) -> Callable[[], None]:
    """Log an unexpected error of ``phase`` (nobody awaits it); the returned function marks the request as answered.

    Attached as soon as the phase exists, so a request cancelled while it waits cannot orphan the phase. An error that ends
    the phase before the answer is logged as ``unexpected``, one that ends it after the answer as ``late``.
    """
    answered = False

    def log_error(done: asyncio.Future[bool]) -> None:
        if not done.cancelled() and (error := done.exception()) is not None:
            log.error(
                "%s gateway reload failed tenant=%s line=%s error=%s",
                "late" if answered else "unexpected", tenant_id, line_id, type(error).__name__,
            )

    def mark_answered() -> None:
        nonlocal answered
        answered = True

    phase.add_done_callback(log_error)
    return mark_answered


def _require_call_ids(linkedids: list[str]) -> list[str]:
    if any(CALL_ID.fullmatch(linkedid) is None for linkedid in linkedids):
        raise HTTPException(status_code=422)
    return list(dict.fromkeys(linkedids))


def _stop_recordings(
    esl: EslClient,
    root: Path,
    tenant: TenantConfig,
    queue: EventQueue | None,
) -> list[str]:
    stopped = stop_recordings(esl, root, tenant, queue=queue)
    for call_id in stopped:
        log.info("recording stopped: tenant %s call %s", tenant.tenant_id, call_id)
    return stopped


def _delete_recordings(
    root: Path,
    tenant: TenantConfig,
    linkedids: Sequence[str],
    live_call: Callable[[str, str], bool],
    object_store: RecordingObjectStore,
    queue: EventQueue | None,
) -> tuple[list[str], list[str], list[str]]:
    """Delete the recordings of the calls Odoo no longer keeps and report what happened to each.

    A call the stream still has a leg of is left alone and reported in none of the lists: its recording is still being
    written, and Odoo must keep it available. A call without a recording is ``missing``, which a repeat of the same
    request reports again instead of failing. A local file the system or an object the storage refuses to delete is
    ``failed`` and the rest of the request goes on; any other object-storage failure propagates so the route answers 502
    fail-closed.
    """
    deleted: list[str] = []
    missing: list[str] = []
    failed: list[str] = []
    with object_store.deletions() as deletions:
        for linkedid in linkedids:
            if live_call(tenant.tenant_id, linkedid):
                log.info("recording kept: tenant %s call %s is live", tenant.tenant_id, linkedid)
                continue
            try:
                removed = delete_tenant_recording(root, tenant, linkedid, object_store=deletions, queue=queue)
            except (ObjectRefusedError, OSError):
                log.warning("recording not deleted: tenant %s call %s cannot be removed", tenant.tenant_id, linkedid)
                failed.append(linkedid)
                continue
            if removed:
                log.info("recording deleted: tenant %s call %s", tenant.tenant_id, linkedid)
                deleted.append(linkedid)
            else:
                missing.append(linkedid)
    return deleted, missing, failed


def register_odoo_routes(
    app: FastAPI,
    settings: Settings,
    sessions: SessionManager,
    store: CellStore,
    *,
    live_call: Callable[[str, str], bool],
    esl: EslClient,
    callcenter: CallCenter,
    queue_status: QueueStatus | None = None,
    object_store: RecordingObjectStore | None = None,
    queue: EventQueue | None = None,
    clock: Callable[[], float] = time.time,
) -> None:
    """Mount all 23 private Odoo -> pbx-agent routes on ``app``."""
    statuses = queue_status or QueueStatus(store, esl, clock=clock)
    rec_store = object_store if object_store is not None else S3RecordingStore(clock=clock)
    line_locks = _LineLocks()

    @app.post("/registration", response_model=RegistrationAnswer)
    async def registration(request: Request) -> RegistrationAnswer:
        now = clock()
        raw_body, tenant = await _verify_reverse(request, settings, now=now, queue=queue)
        body = _parse_body(raw_body, RegistrationRequest, tenant)
        extension = _require_extension(body.extension)
        try:
            issued = await run_in_threadpool(sessions.issue, tenant, extension, company_id=body.company_id, now=now)
        except SessionOwnershipConflict as error:
            raise HTTPException(status_code=409, detail="extension_company_conflict") from error
        except CellStoreError as error:
            raise HTTPException(status_code=502) from error
        return RegistrationAnswer(
            ws_url=issued.ws_url,
            extension=issued.extension,
            auth_username=issued.auth_username,
            password=issued.password,
            ice_servers=issued.ice_servers,
            expires_in_seconds=issued.expires_in_seconds,
        )

    @app.delete("/registration/{extension}")
    async def revoke_registration(extension: str, request: Request) -> dict:
        now = clock()
        _raw, tenant = await _verify_reverse(request, settings, now=now, queue=queue)
        ext = _require_extension(extension)
        try:
            await run_in_threadpool(sessions.revoke, tenant, ext)
        except CellStoreError as error:
            raise HTTPException(status_code=502) from error
        return {"revoked": True, "extension": ext}

    @app.put("/extensions/{extension}")
    async def update_extension(extension: str, request: Request) -> dict:
        now = clock()
        raw_body, tenant = await _verify_reverse(request, settings, now=now, queue=queue)
        body = _parse_body(raw_body, ExtensionUpdateRequest, tenant)
        ext = _require_extension(extension)
        try:
            await run_in_threadpool(store.set_extension_active, tenant.tenant_id, extension=ext, active=body.active, company_id=body.company_id)
            if not body.active:
                await run_in_threadpool(sessions.revoke, tenant, ext)
        except CellStoreError as error:
            raise HTTPException(status_code=502) from error
        return {"extension": ext, "active": body.active}

    @app.put("/extensions/{extension}/routing")
    async def sync_extension_routing(extension: str, request: Request) -> dict:
        raw_body, tenant = await _verify_reverse(request, settings, now=clock(), queue=queue)
        ext = _require_extension(extension)
        body = _parse_body(raw_body, ExtensionRoutingRequest, tenant)
        try:
            await run_in_threadpool(store.upsert_extension_routing, body.snapshot(tenant.tenant_id, ext))
            if callcenter is not None:
                await run_in_threadpool(callcenter.routing_changed, tenant, ext)
        except RoutingRevisionConflict as error:
            raise HTTPException(status_code=409) from error
        except EslError as error:
            raise HTTPException(status_code=502) from error
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        except CellStoreError as error:
            raise HTTPException(status_code=502) from error
        return {"synced": True, "revision": body.revision}

    @app.delete("/extensions/{extension}")
    async def delete_extension(extension: str, request: Request) -> dict:
        now = clock()
        _raw, tenant = await _verify_reverse(request, settings, now=now, queue=queue)
        ext = _require_extension(extension)
        try:
            await run_in_threadpool(store.set_extension_active, tenant.tenant_id, extension=ext, active=False)
            await run_in_threadpool(sessions.revoke, tenant, ext)
        except CellStoreError as error:
            raise HTTPException(status_code=502) from error
        return {"disabled": True, "extension": ext}

    @app.post("/recordings/link")
    async def link(request: Request) -> dict:
        now = clock()
        raw_body, tenant = await _verify_reverse(request, settings, now=now, queue=queue)
        body = _parse_body(raw_body, LinkRequest, tenant)
        now_int = int(now)
        if body.expires_at <= now_int:
            raise HTTPException(status_code=410)
        if body.expires_at > now_int + LINK_SECONDS + LINK_CLOCK_TOLERANCE_SECONDS:
            raise HTTPException(status_code=422)
        try:
            available = await run_in_threadpool(
                recording_available,
                settings.recordings_dir,
                tenant,
                body.linkedid,
                rec_store,
            )
        except ObjectStorageError as error:
            raise HTTPException(status_code=502) from error
        if not available:
            raise HTTPException(status_code=404)
        token_exp = min(body.expires_at, now_int + LINK_SECONDS)
        token = recording_token(
            tenant.reverse_key,
            tenant_id=tenant.tenant_id,
            call_id=body.linkedid,
            host=tenant.public_host,
            expires_at=token_exp,
        )
        return {
            "url": f"https://{tenant.public_host}/pbx/recordings/{token}",
            "expiresInSeconds": token_exp - now_int,
        }

    @app.put("/recording/config")
    async def set_recording_config(request: Request) -> dict:
        now = clock()
        raw_body, tenant = await _verify_reverse(request, settings, now=now, queue=queue)
        body = _parse_body(raw_body, RecordingConfigRequest, tenant)
        try:
            await run_in_threadpool(
                store.upsert_recording_config,
                tenant.tenant_id,
                policy=body.policy,
                announce=body.announce,
            )
        except CellStoreError as error:
            raise HTTPException(status_code=502) from error
        return {"applied": True}

    @app.post("/recordings/stop")
    async def stop_calls(request: Request) -> dict:
        now = clock()
        raw_body, tenant = await _verify_reverse(request, settings, now=now, queue=queue)
        _parse_body(raw_body, RecordingStopRequest, tenant)
        try:
            stopped = await run_in_threadpool(_stop_recordings, esl, settings.recordings_dir, tenant, queue)
        except EslError as error:
            raise HTTPException(status_code=502) from error
        return {"stopped": stopped}

    @app.post("/recordings/delete")
    async def delete_recordings(request: Request) -> dict:
        now = clock()
        raw_body, tenant = await _verify_reverse(request, settings, now=now, queue=queue)
        body = _parse_body(raw_body, RecordingDeleteRequest, tenant)
        linkedids = _require_call_ids(body.linkedids)
        try:
            deleted, missing, failed = await run_in_threadpool(
                _delete_recordings,
                settings.recordings_dir,
                tenant,
                linkedids,
                live_call,
                rec_store,
                queue,
            )
        except ObjectStorageError as error:
            raise HTTPException(status_code=502) from error
        return {"deleted": deleted, "missing": missing, "failed": failed}

    @app.post("/recordings/sweep")
    async def sweep(request: Request) -> dict:
        now = clock()
        raw_body, tenant = await _verify_reverse(request, settings, now=now, queue=queue)
        body = _parse_body(raw_body, RecordingSweepRequest, tenant)
        if body.older_than > int(now) - MIN_SWEEP_AGE_SECONDS:
            raise HTTPException(status_code=422)
        deleted, failed = await run_in_threadpool(
            sweep_recordings,
            settings.recordings_dir,
            tenant,
            older_than=body.older_than,
            live_call=live_call,
            limit=MAX_RECORDING_DELETIONS,
            object_store=rec_store,
            queue=queue,
        )
        for linkedid in deleted:
            log.info("recording swept: tenant %s call %s", tenant.tenant_id, linkedid)
        for linkedid in failed:
            log.warning("recording not swept: tenant %s call %s cannot be deleted", tenant.tenant_id, linkedid)
        return {"deleted": deleted, "failed": failed}

    @app.get("/recordings/usage")
    async def usage(request: Request) -> dict:
        _raw, tenant = await _verify_reverse(request, settings, now=clock(), queue=queue)
        total, files = await run_in_threadpool(recording_usage, settings.recordings_dir, tenant.tenant_id)
        return {"bytes": total, "files": files}

    @app.get("/lines/info")
    async def lines_info(request: Request) -> dict:
        _raw, tenant = await _verify_reverse(request, settings, now=clock(), queue=queue)
        return {
            "sip_host": tenant.sip_host,
            "sip_port": tenant.sip_port,
            "static_address": tenant.static_address,
        }

    @app.put("/routing/ivr/{company_id}")
    async def sync_ivr(company_id: str, request: Request) -> dict:
        raw_body, tenant = await _verify_reverse(request, settings, now=clock(), queue=queue, max_body_bytes=MAX_IVR_BODY_BYTES)
        body = _parse_body(raw_body, IvrRequest, tenant)
        parsed_id = _require_record_id(company_id)
        snapshot = body.snapshot(tenant.tenant_id, parsed_id)
        try:
            for destination in snapshot.destinations():
                if destination.type != "hangup" and not await run_in_threadpool(
                    store.destination_belongs_to_company, tenant.tenant_id, company_id=parsed_id,
                    target_type=destination.type, target=destination.target,
                ):
                    raise HTTPException(status_code=422, detail="IVR destination must be active in the same company")
            for binding in snapshot.bindings:
                line = await run_in_threadpool(store.get_line, tenant.tenant_id, line_id=binding.line_id)
                if (line is None or not line.active or line.company_id != parsed_id
                        or not any(route.did == binding.did for route in line.routes)):
                    raise HTTPException(status_code=422, detail="IVR binding must be an active company line DID")
            applied, revision = await run_in_threadpool(
                PromptMedia(settings.ivr_media_dir).publish, store, snapshot, prompts=body.prompts,
                is_purged=queue.is_tenant_purged,
            )
        except IvrTenantPurged as error:
            raise HTTPException(status_code=403) from error
        except IvrRevisionConflict as error:
            raise HTTPException(status_code=409) from error
        except (CellStoreError, OSError, ValueError) as error:
            raise HTTPException(status_code=502) from error
        return {"applied": applied, "revision": revision, "company_id": parsed_id}

    @app.put("/routing/hours/{company_id}")
    async def sync_hours(company_id: str, request: Request) -> dict:
        raw_body, tenant = await _verify_reverse(request, settings, now=clock(), queue=queue)
        body = _parse_body(raw_body, BusinessHoursRequest, tenant)
        parsed_id = _require_record_id(company_id)
        destination = body.closed_destination
        try:
            if destination is not None and destination.type in {"extension", "queue"} and not await run_in_threadpool(
                store.destination_belongs_to_company, tenant.tenant_id, company_id=parsed_id,
                target_type=destination.type, target=destination.target,
            ):
                raise HTTPException(status_code=422, detail="closed destination must be active in the same company")
            applied, revision = await run_in_threadpool(
                store.upsert_business_hours, body.snapshot(tenant.tenant_id, parsed_id),
            )
        except CellStoreError as error:
            raise HTTPException(status_code=502) from error
        return {"applied": applied, "revision": revision, "company_id": parsed_id}

    @app.put("/lines/{line_id}")
    async def sync_line(line_id: str, request: Request) -> dict:
        started = time.monotonic()
        now = clock()
        raw_body, tenant = await _verify_reverse(request, settings, now=now, queue=queue)
        body = _parse_body(raw_body, LineSyncRequest, tenant)
        parsed_id = _require_record_id(line_id)
        device_username: str | None = None
        device_password: str | None = None
        effective_username = body.auth_username
        effective_password = body.auth_password
        if body.mode == "b" and body.generate_credentials:
            device_username = f"line_{parsed_id}"
            device_password = secrets.token_urlsafe(24)
            effective_username = device_username
            effective_password = device_password
        try:
            for item in body.routes:
                if item.follow_business_hours and not await run_in_threadpool(
                    store.destination_belongs_to_company, tenant.tenant_id, company_id=body.company_id,
                    target_type=item.target_type, target=item.target,
                ):
                    raise HTTPException(status_code=422, detail="hours route must target an active destination in the same company")
            reload_token = await run_in_threadpool(
                store.upsert_line,
                tenant.tenant_id,
                line_id=parsed_id,
                kind=body.kind,
                mode=body.mode,
                auth_method=body.auth_method,
                provider_host=body.provider_host,
                provider_port=body.provider_port,
                auth_username=effective_username,
                auth_password=effective_password,
                outbound_format=body.outbound_format or None,
                caller_id=body.caller_id,
                max_concurrent=body.max_concurrent,
                active=body.active,
                is_default_outbound=body.is_default_outbound,
                routes=[LineRouteRow(item.did, item.target_type, item.target, item.follow_business_hours) for item in body.routes],
                company_id=body.company_id,
            )
        except CellStoreError as error:
            raise HTTPException(status_code=502) from error
        # The line is stored: whatever happens to FreeSWITCH from here, Odoo must see a success within its own timeout, or it
        # rolls back its save and the cell keeps a line Odoo does not have. A reload that did not complete stays owed.
        phase = asyncio.ensure_future(run_in_threadpool(
            _reload_after_write, esl, store, line_locks, tenant.tenant_id, parsed_id, body, reload_token,
        ))
        mark_answered = _watch_reload(tenant.tenant_id, parsed_id, phase)
        await asyncio.wait({phase}, timeout=_remaining_budget(started, time.monotonic()))
        if phase.done():
            # An unexpected error was logged by the watcher; the line is stored all the same, so the reload is still owed.
            reload_pending = phase.exception() is not None or phase.result()
            if reload_pending:
                log.warning("gateway reload still pending tenant=%s line=%s", tenant.tenant_id, parsed_id)
        else:
            # A thread cannot be cancelled: it finishes on its own. Its late clear carries the write's token, so it never
            # clears the flag of a newer write, and a second reload of the line waits for it on the line's lock.
            reload_pending = True
            log.warning("gateway reload passed its deadline tenant=%s line=%s", tenant.tenant_id, parsed_id)
        mark_answered()
        return {
            "synced": True,
            "endpoint": tenant.gateway_name(parsed_id) if body.mode == "a" else f"line_{parsed_id}",
            "device_username": device_username,
            "device_password": device_password,
            "sip_host": tenant.sip_host,
            "sip_port": tenant.sip_port,
            "gateway_reload_pending": reload_pending,
        }

    @app.delete("/lines/{line_id}")
    async def delete_line(line_id: str, request: Request) -> dict:
        _raw, tenant = await _verify_reverse(request, settings, now=clock(), queue=queue)
        parsed_id = _require_record_id(line_id)
        try:
            await run_in_threadpool(store.delete_line, tenant.tenant_id, line_id=parsed_id)
        except CellStoreError as error:
            raise HTTPException(status_code=502) from error
        await run_in_threadpool(esl.kill_gateway, tenant.tenant_id, parsed_id)
        await run_in_threadpool(esl.reload_acl)
        await run_in_threadpool(esl.rescan_external)
        return {"deleted": True, "line_id": parsed_id}

    @app.post("/lines/{line_id}/test")
    async def test_line(line_id: str, request: Request) -> dict:
        now = clock()
        raw_body, tenant = await _verify_reverse(request, settings, now=now, queue=queue)
        _parse_body(raw_body, LineTestRequest, tenant)
        parsed_id = _require_record_id(line_id)
        if not await run_in_threadpool(esl.reachable):
            return {"state": "failed", "detail": "FreeSWITCH ESL is unreachable."}
        try:
            line = await run_in_threadpool(store.get_line, tenant.tenant_id, line_id=parsed_id)
        except CellStoreError as error:
            raise HTTPException(status_code=502) from error
        if line is not None and line.mode == "b":
            username = line.auth_username or f"line_{parsed_id}"
            if await run_in_threadpool(esl.user_registered, tenant.domain, username, profile="external"):
                return {"state": "connected", "detail": None}
            return {"state": "unregistered", "detail": "Gateway device is not registered yet."}
        auth_method = line.auth_method if line is not None else "credentials"
        state = await run_in_threadpool(esl.gateway_state, tenant.tenant_id, parsed_id, auth_method=auth_method)
        if state == "online":
            return {"state": "connected", "detail": None}
        if state == "offline":
            return {"state": "unregistered", "detail": "Gateway is offline or not registered yet."}
        if state == "unknown":
            return {"state": "unregistered", "detail": "Gateway state is unknown."}
        return {"state": "failed", "detail": "Line gateway was not found on FreeSWITCH."}

    @app.post("/queues/status")
    async def read_queue_status(request: Request) -> dict:
        raw_body, tenant = await _verify_reverse(request, settings, now=clock(), queue=queue)
        body = _parse_body(raw_body, QueueStatusRequest, tenant)
        try:
            return await run_in_threadpool(statuses.read, tenant, body.queue_ids)
        except ValueError as error:
            raise HTTPException(status_code=403) from error
        except CellStoreError as error:
            raise HTTPException(status_code=502) from error

    # Registered before ``/queues/{queue_id}`` so ``config`` is never read as a queue id.
    @app.put("/queues/config")
    async def set_queue_config(request: Request) -> dict:
        now = clock()
        raw_body, tenant = await _verify_reverse(request, settings, now=now, queue=queue)
        body = _parse_body(raw_body, QueueConfigRequest, tenant)
        try:
            await run_in_threadpool(
                store.upsert_queue_config,
                tenant.tenant_id,
                ring_seconds=body.ring_seconds,
                wrap_up_seconds=body.wrap_up_seconds,
                auto_unavailable_missed_calls=body.auto_unavailable_missed_calls,
            )
        except CellStoreError as error:
            raise HTTPException(status_code=502) from error
        await run_in_threadpool(callcenter.sync_tenant, tenant)
        return {"applied": True}

    @app.put("/queues/{queue_id}")
    async def sync_queue(queue_id: str, request: Request) -> dict:
        now = clock()
        raw_body, tenant = await _verify_reverse(request, settings, now=now, queue=queue)
        body = _parse_body(raw_body, QueueSyncRequest, tenant)
        if body.callback_enabled and not now < body.callback_expires_at <= now + 300:
            raise HTTPException(status_code=422, detail="invalid_callback_lease")
        parsed_id = _require_record_id(queue_id)
        members = sorted(body.members, key=lambda item: (item.position, item.extension))
        row = QueueRow(
            tenant_id=tenant.tenant_id,
            queue_id=parsed_id,
            company_id=body.company_id,
            name=body.name,
            number=body.number,
            strategy=body.strategy,
            max_wait_seconds=body.max_wait_seconds,
            no_answer_retries=body.no_answer_retries,
            max_waiting_callers=body.max_waiting_callers,
            hold_music=body.hold_music,
            position_announcement=body.position_announcement,
            wait_time_announcement=body.wait_time_announcement,
            position_announcement_seconds=body.position_announcement_seconds,
            recording=body.recording,
            no_answer_type=body.no_answer.type,
            no_answer_target=body.no_answer.target,
            active=body.active,
            members=tuple(QueueMemberRow(extension=item.extension, position=item.position) for item in members),
            callback_revision=body.callback_revision,
            callback_expires_at=body.callback_expires_at,
            callback_enabled=body.callback_enabled,
            callback_delay_seconds=body.callback_delay_seconds,
            callback_prompt=None if body.callback_prompt is None else IvrPromptRef(
                id=body.callback_prompt.id, filename=body.callback_prompt.filename, duration_ms=body.callback_prompt.duration_ms),
        )
        try:
            def publish_queue():
                media = PromptMedia(settings.callback_media_dir)
                with media.lock(tenant.tenant_id):
                    if queue.is_tenant_purged(tenant.tenant_id):
                        raise IvrTenantPurged("tenant was purged")
                    previous = store.get_queue(tenant.tenant_id, queue_id=parsed_id)
                    if body.callback_prompt is not None:
                        media.stage_tenant(tenant.tenant_id, prompts=(body.callback_prompt,))
                    store.upsert_queue(row)
                    # Lease renewals change no native queue setting, member, agent status or waiting priority.
                    return previous is None or any(getattr(previous, item.name) != getattr(row, item.name)
                                                   for item in fields(QueueRow) if not item.name.startswith("callback_"))
            native_changed = await run_in_threadpool(publish_queue)
        except QueueRevisionConflict as error:
            raise HTTPException(status_code=409, detail="stale_or_conflicting_queue") from error
        except IvrTenantPurged as error:
            raise HTTPException(status_code=410) from error
        except (OSError, ValueError) as error:
            raise HTTPException(status_code=422) from error
        except CellStoreError as error:
            raise HTTPException(status_code=502) from error
        if native_changed:
            await run_in_threadpool(callcenter.sync_tenant, tenant, reload_ids=(parsed_id,))
        return {"synced": True, "queue_id": parsed_id}

    @app.delete("/queues/{queue_id}")
    async def delete_queue(queue_id: str, request: Request) -> dict:
        _raw, tenant = await _verify_reverse(request, settings, now=clock(), queue=queue)
        parsed_id = _require_record_id(queue_id)
        try:
            await run_in_threadpool(store.delete_queue, tenant.tenant_id, queue_id=parsed_id)
        except CellStoreError as error:
            raise HTTPException(status_code=502) from error
        await run_in_threadpool(callcenter.sync_tenant, tenant)
        return {"deleted": True, "queue_id": parsed_id}

    @app.put("/agents/{extension}/status")
    async def set_agent_status(extension: str, request: Request) -> dict:
        now = clock()
        raw_body, tenant = await _verify_reverse(request, settings, now=now, queue=queue)
        body = _parse_body(raw_body, AgentStatusRequest, tenant)
        ext = _require_extension(extension)
        try:
            await run_in_threadpool(callcenter.agent_status_requested, tenant, ext, body.status)
        except CellStoreError as error:
            raise HTTPException(status_code=502) from error
        return {"extension": ext, "status": body.status}

    @app.get("/agents/state")
    async def agents_state(request: Request) -> dict:
        _raw, tenant = await _verify_reverse(request, settings, now=clock(), queue=queue)
        try:
            extensions = await run_in_threadpool(store.list_agent_extensions, tenant.tenant_id)
        except CellStoreError as error:
            raise HTTPException(status_code=502) from error
        # An unreachable switch is unknown presence, never "every device is unregistered".
        try:
            registered = await run_in_threadpool(esl.registered_users)
        except EslError as error:
            raise HTTPException(status_code=502) from error
        # ``engine_state`` is null for an extension that is no agent of the queue engine.
        states = await run_in_threadpool(callcenter.agent_states, tenant)
        return {
            "agents": [
                {
                    "extension": ext,
                    "device_registered": agent_name(tenant, ext) in registered,
                    "engine_state": states.get(ext),
                }
                for ext in extensions
            ]
        }
