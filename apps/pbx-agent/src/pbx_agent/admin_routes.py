"""Private control-plane administration routes for the FreeSWITCH cell agent.

Serves ``DELETE /internal/tenants/{tenant_id}`` so the control plane's 30-day workspace deletion purges all
cell-local state of a deleted tenant (``cell-db`` rows & cache, SQLite sessions/queue/pending uploads, local
recording files, live ESL call tracking, and FreeSWITCH Sofia gateways/ACLs) without touching any other tenant.

Authenticated strictly with ``X-Liwan-PBX-Admin-Token`` (constant-time comparison against ``PBX_ADMIN_TOKEN``);
when ``PBX_ADMIN_TOKEN`` is unset the route fails closed with ``403``.
"""

from __future__ import annotations

import hmac
import logging
from typing import TYPE_CHECKING

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool

from pbx_agent.cell_db import CellStoreError
from pbx_agent.esl import EslError
from pbx_agent.ivr import PromptMedia
from pbx_agent.recordings import purge_tenant_recordings, stop_recordings
from pbx_agent.tenants import DATABASE_NAME, TENANT_ID

if TYPE_CHECKING:
    from pbx_agent.callcenter import CallCenter
    from pbx_agent.cell_db import CellStore
    from pbx_agent.esl import EslClient
    from pbx_agent.ingest import EslIngest
    from pbx_agent.queue import EventQueue
    from pbx_agent.queue_status import QueueStatus
    from pbx_agent.sessions import SessionManager
    from pbx_agent.settings import Settings
    from pbx_agent.tenants import TenantConfig

log = logging.getLogger(__name__)

ADMIN_TOKEN_HEADER = "X-Liwan-PBX-Admin-Token"


def _require_admin_token(request: Request, settings: Settings) -> None:
    expected = settings.admin_token
    if not expected:
        raise HTTPException(status_code=403)
    provided = request.headers.get(ADMIN_TOKEN_HEADER)
    if not isinstance(provided, str) or not provided:
        raise HTTPException(status_code=403)
    if not hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8")):
        raise HTTPException(status_code=403)


def _resolve_target_tenant(
    tenant_id: str,
    database: str,
    settings: Settings,
    store: CellStore,
) -> tuple[str, TenantConfig | None]:
    """Verify tenant/database alignment so a purge can never target another tenant."""
    reg_tenant = settings.tenants.by_tenant_id(tenant_id)
    db_for_tenant = store.find_tenant_database(tenant_id)
    if reg_tenant is not None and reg_tenant.database != database:
        raise HTTPException(status_code=409)
    if db_for_tenant is not None and db_for_tenant != database:
        raise HTTPException(status_code=409)
    if reg_tenant is None and db_for_tenant is None:
        reg_by_db = settings.tenants.by_database(database)
        if reg_by_db is not None:
            if len(settings.tenants) != 1 or reg_by_db.tenant_id != database:
                raise HTTPException(status_code=409)
            cell_db_for_reg = store.find_tenant_database(reg_by_db.tenant_id)
            if cell_db_for_reg is not None and cell_db_for_reg != database:
                raise HTTPException(status_code=409)
            return reg_by_db.tenant_id, reg_by_db
        tid_by_db = store.find_tenant_id_by_database(database)
        if tid_by_db is not None:
            if len(settings.tenants) != 1 or tid_by_db != database:
                raise HTTPException(status_code=409)
            return tid_by_db, None
    return tenant_id, reg_tenant


def register_admin_routes(
    app: FastAPI,
    settings: Settings,
    sessions: SessionManager,
    store: CellStore,
    *,
    esl: EslClient,
    queue: EventQueue,
    callcenter: CallCenter,
    ingest: EslIngest | None = None,
    queue_status: QueueStatus | None = None,
    callbacks=None,
) -> None:
    """Mount private control-plane tenant lifecycle routes on ``app``."""

    @app.delete("/internal/tenants/{tenant_id}")
    async def purge_tenant(
        tenant_id: str,
        request: Request,
        database: str | None = Query(default=None),
    ) -> dict[str, str | int]:
        _require_admin_token(request, settings)
        clean_tid = tenant_id.strip().lower()
        if not TENANT_ID.fullmatch(clean_tid):
            raise HTTPException(status_code=400)
        if not database:
            raise HTTPException(status_code=422)
        if not DATABASE_NAME.fullmatch(database):
            raise HTTPException(status_code=400)

        try:
            effective_tid, reg_tenant = await run_in_threadpool(
                _resolve_target_tenant, clean_tid, database, settings, store
            )
            line_ids = await run_in_threadpool(store.list_tenant_line_ids, effective_tid)
        except CellStoreError as error:
            raise HTTPException(status_code=502) from error

        # Record durable purge tombstone and clear local SQLite queue (including pending_uploads) first so
        # Reconciler, EslIngest, Delivery, RecordingUploader, and mod_xml_curl immediately ignore this tenant.
        queue_rows_deleted = await run_in_threadpool(queue.purge_tenant, effective_tid)
        if queue_status is not None:
            queue_status.forget(effective_tid)

        # Fail closed on FreeSWITCH ESL errors BEFORE deleting fs_lines from cell_db so retries still know
        # which gateways must be killed and a failed ESL call never reports 200 purged.
        if reg_tenant is not None:
            try:
                await run_in_threadpool(stop_recordings, esl, settings.recordings_dir, reg_tenant, queue=queue)
            except EslError as error:
                log.warning("live recording stop failed during tenant purge for %s: %s", effective_tid, type(error).__name__)
                raise HTTPException(status_code=502) from error
            try:
                await run_in_threadpool(callcenter.purge_tenant, reg_tenant)
            except EslError as error:
                log.warning("queue removal failed during tenant purge for %s: %s", effective_tid, type(error).__name__)
                raise HTTPException(status_code=502) from error

        if line_ids:
            for line_id in line_ids:
                if not await run_in_threadpool(esl.kill_gateway, effective_tid, line_id):
                    raise HTTPException(status_code=502)
            if not await run_in_threadpool(esl.reload_acl):
                raise HTTPException(status_code=502)
            if not await run_in_threadpool(esl.rescan_external):
                raise HTTPException(status_code=502)

        sessions_deleted = await run_in_threadpool(sessions.purge_tenant, effective_tid)
        if ingest is not None:
            await run_in_threadpool(ingest.purge_tenant, effective_tid)

        try:
            recordings_deleted = await run_in_threadpool(purge_tenant_recordings, settings.recordings_dir, effective_tid)
            await run_in_threadpool(PromptMedia(settings.ivr_media_dir).purge, effective_tid)
            if callbacks is not None:
                await run_in_threadpool(callbacks.purge_tenant, effective_tid)
        except (EslError, OSError, ValueError) as error:
            raise HTTPException(status_code=502) from error

        try:
            cell_result = await run_in_threadpool(store.purge_tenant, effective_tid)
        except CellStoreError as error:
            raise HTTPException(status_code=502) from error

        purged_any = (
            cell_result.existed
            or cell_result.rows_deleted > 0
            or queue_rows_deleted > 0
            or sessions_deleted > 0
            or recordings_deleted > 0
        )
        return {
            "state": "purged" if purged_any else "absent",
            "cell_rows_deleted": cell_result.rows_deleted,
            "queue_rows_deleted": queue_rows_deleted,
            "sessions_deleted": sessions_deleted,
            "recordings_deleted": recordings_deleted,
        }
