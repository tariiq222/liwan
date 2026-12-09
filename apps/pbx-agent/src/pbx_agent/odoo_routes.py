"""The 14 private routes Odoo calls on the FreeSWITCH cell agent, authenticated with per-tenant reverse HMAC-SHA256.

Every request verifies ``X-Liwan-Telephony-Timestamp``, ``X-Liwan-Telephony-Signature`` and
``X-Liwan-Telephony-Database`` over ``<timestamp>\\n<METHOD>\\n<path>\\n<raw_body>`` by resolving
``database`` in ``TenantRegistry`` and checking the signature strictly against THAT tenant's derived
``reverse_key``. Unknown databases and cross-tenant key/database mismatches are rejected immediately.
"""

from __future__ import annotations

import json
import logging
import re
import secrets
import time
from typing import TYPE_CHECKING, Literal, TypeVar

from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, ValidationError

from pbx_agent.cell_db import CellStoreError
from pbx_agent.esl import EslError
from pbx_agent.object_storage import ObjectStorageError, RecordingObjectStore, S3RecordingStore
from pbx_agent.recordings import (
    delete_tenant_recording,
    recording_available,
    recording_usage,
    stop_recordings,
    sweep_recordings,
)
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

    from pbx_agent.cell_db import CellStore
    from pbx_agent.esl import EslClient
    from pbx_agent.queue import EventQueue
    from pbx_agent.sessions import SessionManager
    from pbx_agent.settings import Settings
    from pbx_agent.tenants import TenantConfig

log = logging.getLogger(__name__)

EXTENSION_NUMBER = re.compile(r"[0-9]{2,10}")
LINK_SECONDS = 60
LINK_CLOCK_TOLERANCE_SECONDS = 300
MAX_RECORDING_DELETIONS = 500
# Odoo's shortest retention is one day: a sweep cutoff younger than that, clock drift aside, is refused.
MIN_SWEEP_AGE_SECONDS = 86400 - 300

_ModelT = TypeVar("_ModelT", bound=BaseModel)


class RegistrationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    extension: str = Field(pattern=r"^[0-9]{2,10}$")
    database: str = Field(min_length=1, max_length=64)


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

    did: str = Field(pattern=r"^\+[1-9][0-9]{1,14}$")
    extension: str = Field(pattern=r"^[0-9]{2,10}$")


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
    routes: list[LineRouteItem] = Field(default_factory=list, max_length=500)


class LineTestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    database: str = Field(min_length=1, max_length=64)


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
) -> tuple[bytes, TenantConfig]:
    """Authenticate an Odoo -> pbx-agent request strictly against the database's own ``reverse_key``."""
    raw_body = await request.body()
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


def _require_line_id(raw: str) -> int:
    if not raw.isascii() or not raw.isdigit():
        raise HTTPException(status_code=422)
    value = int(raw)
    if value < 1:
        raise HTTPException(status_code=422)
    return value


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
    request reports again instead of failing. A local file the system refuses to delete is ``failed`` and the rest of
    the request goes on; an object-storage failure propagates so the route answers 502 fail-closed.
    """
    deleted: list[str] = []
    missing: list[str] = []
    failed: list[str] = []
    for linkedid in linkedids:
        if live_call(tenant.tenant_id, linkedid):
            log.info("recording kept: tenant %s call %s is live", tenant.tenant_id, linkedid)
            continue
        try:
            removed = delete_tenant_recording(root, tenant, linkedid, object_store=object_store, queue=queue)
        except OSError:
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
    object_store: RecordingObjectStore | None = None,
    queue: EventQueue | None = None,
    clock: Callable[[], float] = time.time,
) -> None:
    """Mount all 14 private Odoo -> pbx-agent routes on ``app``."""
    rec_store = object_store if object_store is not None else S3RecordingStore(clock=clock)

    @app.post("/registration", response_model=RegistrationAnswer)
    async def registration(request: Request) -> RegistrationAnswer:
        now = clock()
        raw_body, tenant = await _verify_reverse(request, settings, now=now, queue=queue)
        body = _parse_body(raw_body, RegistrationRequest, tenant)
        extension = _require_extension(body.extension)
        try:
            issued = await run_in_threadpool(sessions.issue, tenant, extension, now=now)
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
            await run_in_threadpool(store.set_extension_active, tenant.tenant_id, extension=ext, active=body.active)
            if not body.active:
                await run_in_threadpool(sessions.revoke, tenant, ext)
        except CellStoreError as error:
            raise HTTPException(status_code=502) from error
        return {"extension": ext, "active": body.active}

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

    @app.put("/lines/{line_id}")
    async def sync_line(line_id: str, request: Request) -> dict:
        now = clock()
        raw_body, tenant = await _verify_reverse(request, settings, now=now, queue=queue)
        body = _parse_body(raw_body, LineSyncRequest, tenant)
        parsed_id = _require_line_id(line_id)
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
            await run_in_threadpool(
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
                routes=[(item.did, item.extension) for item in body.routes],
            )
        except CellStoreError as error:
            raise HTTPException(status_code=502) from error
        if body.mode == "a":
            await run_in_threadpool(esl.kill_gateway, tenant.tenant_id, parsed_id)
            await run_in_threadpool(esl.reload_acl)
            await run_in_threadpool(esl.rescan_external)
        return {
            "synced": True,
            "endpoint": tenant.gateway_name(parsed_id) if body.mode == "a" else f"line_{parsed_id}",
            "device_username": device_username,
            "device_password": device_password,
            "sip_host": tenant.sip_host,
            "sip_port": tenant.sip_port,
        }

    @app.delete("/lines/{line_id}")
    async def delete_line(line_id: str, request: Request) -> dict:
        _raw, tenant = await _verify_reverse(request, settings, now=clock(), queue=queue)
        parsed_id = _require_line_id(line_id)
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
        parsed_id = _require_line_id(line_id)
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
