"""The HTTP surface and lifecycle of the Multi-Tenant FreeSWITCH Cell Agent (design D2 2026-12-08, 4.1-4.6).

Routes served:
* ``GET /pbx/recordings/<token>`` (public via Caddy edge): resolves tenant by ``Host`` header, verifies the
  ``(tenant, call, host, exp)`` token against that tenant's ``reverse_key``, and streams ``audio/wav`` from
  that tenant's object storage bucket (when configured) or ``<recordings_dir>/<tenant_id>/<linkedid>.wav``.
* ``GET /health`` (private operator surface): cell ESL reachability/stream, ``cell-db`` reachability, tenant
  count, recordings disk free space, queue depth, pending uploads, delivery freshness and background worker liveness.
* ``POST /fs/xml-curl`` (cell-internal FreeSWITCH ``mod_xml_curl``): authenticated with ``X-Liwan-FS-Secret``.
* 22 private Odoo -> cell-agent routes authenticated per tenant with reverse-direction HMAC-SHA256.
"""

from __future__ import annotations

import logging
import shutil
import socket
import sqlite3
import threading
import time
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, StreamingResponse
from starlette.background import BackgroundTask

from pbx_agent.admin_routes import register_admin_routes
from pbx_agent.callbacks import Callbacks
from pbx_agent.callcenter import TICK_SECONDS as CALLCENTER_TICK_SECONDS
from pbx_agent.callcenter import CallCenter
from pbx_agent.cell_db import CellStore, CellStoreError, PostgresCellStore
from pbx_agent.delivery import WORKER_STALE_SECONDS, Delivery
from pbx_agent.esl import ConnectionState, EslClient, EslListener, EslTransport
from pbx_agent.health import Liveness, snapshot
from pbx_agent.ingest import EslIngest
from pbx_agent.ivr import PromptMedia
from pbx_agent.object_storage import ObjectStorageError, RecordingObjectStore, S3RecordingStore
from pbx_agent.odoo_routes import register_odoo_routes
from pbx_agent.queue import EventQueue
from pbx_agent.queue_status import QueueStatus
from pbx_agent.reconcile import Reconciler
from pbx_agent.recordings import UPLOAD_STALE_SECONDS, UPLOAD_TICK_SECONDS, RecordingUploader, recording_path
from pbx_agent.sessions import REAP_STALE_SECONDS, REAP_TICK_SECONDS, SessionManager
from pbx_agent.signing import verify_recording_token
from pbx_agent.xml_curl import register_xml_curl_route

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from pbx_agent.settings import Settings

log = logging.getLogger(__name__)

DELIVERY_TICK_SECONDS = 1
# How long the agent status worker waits for work before it looks at the stop signal again.
AGENT_UPDATE_WAIT_SECONDS = 1
PRUNE_SECONDS = 3600
WORKER_JOIN_SECONDS = 10
HTTP_READY_TIMEOUT_SECONDS = 30.0
HTTP_READY_POLL_SECONDS = 0.25
RECORDING_MEDIA_TYPE = "audio/wav"


def create_app(
    settings: Settings,
    esl_client: EslClient | None = None,
    *,
    cell_store: CellStore | None = None,
    ingest: EslIngest | None = None,
    object_store: RecordingObjectStore | None = None,
    clock: Callable[[], float] = time.time,
) -> FastAPI:
    """Build the FastAPI application for one FreeSWITCH cell.

    ``esl_client``, ``cell_store``, ``ingest`` and ``object_store`` replace live external dependencies so
    tests can drive all routes and isolation checks without FreeSWITCH, PostgreSQL or OCI Object Storage.
    """
    queue = EventQueue(settings.queue_path)
    esl = (
        esl_client
        if esl_client is not None
        else EslClient(EslTransport(settings.esl_host, settings.esl_port, settings.esl_password))
    )
    store = cell_store if cell_store is not None else PostgresCellStore(settings.cell_db_url, clock=clock)
    rec_store = object_store if object_store is not None else S3RecordingStore(clock=clock)
    sessions = SessionManager(settings, store, clock=clock)
    state = ConnectionState()
    stream = (
        ingest
        if ingest is not None
        else EslIngest(
            queue,
            tenants=settings.tenants,
            recordings_dir=settings.recordings_dir,
            clock=clock,
        )
    )
    reconciler = Reconciler(
        queue,
        tenants=settings.tenants,
        cdr_dir=settings.cdr_dir,
        recordings_dir=settings.recordings_dir,
        clock=clock,
    )
    uploader = RecordingUploader(
        queue,
        tenants=settings.tenants,
        recordings_dir=settings.recordings_dir,
        object_store=rec_store,
        clock=clock,
    )
    delivery = Delivery(queue, tenants=settings.tenants)
    delivery_liveness = Liveness(stale_after=WORKER_STALE_SECONDS)
    reconcile_liveness = Liveness(stale_after=settings.reconcile_seconds + 60)
    reaper_liveness = Liveness(stale_after=REAP_STALE_SECONDS)
    upload_liveness = Liveness(stale_after=UPLOAD_STALE_SECONDS)

    callbacks = Callbacks(settings, store, esl, queue, clock=clock)
    callcenter = CallCenter(settings, store, esl, queue, clock=clock, is_callback_member=callbacks.is_virtual)

    # Status probes have their own short transport and worker, separate from live queue actions.
    status_esl = esl if esl_client is not None else EslClient(
        EslTransport(settings.esl_host, settings.esl_port, settings.esl_password, timeout=1.0)
    )
    queue_status = QueueStatus(store, status_esl, clock=clock)
    stop_event = threading.Event()

    def on_event(event: dict[str, str]) -> None:
        callbacks.handle_event(event)
        if event.get("Event-Name") in ("CUSTOM", "CHANNEL_BRIDGE"):
            callcenter.handle_event(event)
            if event.get("Event-Name") == "CHANNEL_BRIDGE" and event.get("variable_liwan_auto_answered") == "true":
                stream.handle(event, now=clock())
            return
        if event.get("Event-Name") == "CHANNEL_HANGUP_COMPLETE":
            callcenter.handle_event(event)
        stream.handle(event, now=clock())

    def on_esl_connect() -> None:
        stream.stream_connected()
        callcenter.stream_connected()
        # FreeSWITCH starts before this agent, so ``mod_callcenter`` could not fetch ``callcenter.conf`` at boot:
        # the rebuild loads it once the XML route is listening.
        if _sync_freeswitch_config_when_ready(
            esl,
            settings.listen_host,
            settings.listen_port,
            stop_event,
        ):
            callcenter.rebuild()

    listener = EslListener(
        host=settings.esl_host,
        port=settings.esl_port,
        password=settings.esl_password,
        on_event=on_event,
        state=state,
        on_connect=on_esl_connect,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        active_tenants = [t for t in settings.tenants.all() if not queue.is_tenant_purged(t.tenant_id)]
        for tenant in active_tenants:
            try:
                (settings.recordings_dir / tenant.tenant_id).mkdir(mode=0o750, parents=True, exist_ok=True)
            except OSError as exc:
                log.warning("tenant recordings dir creation deferred for %s: %s", tenant.tenant_id, type(exc).__name__)
        # An old schema or an unreachable ``cell-db`` ends the boot here, and the container restarts: the agent never
        # serves on a schema it has not checked.
        await run_in_threadpool(store.check_schema)
        try:
            await run_in_threadpool(store.sync_tenants, active_tenants)
        except CellStoreError as exc:
            log.warning("initial tenant sync deferred: %s", type(exc).__name__)
        workers = [
            threading.Thread(target=_ivr_media_loop, args=(settings, store, queue, stop_event), name="ivr-media", daemon=True),
            threading.Thread(
                target=_sync_freeswitch_config_when_ready,
                args=(esl, settings.listen_host, settings.listen_port, stop_event),
                name="fs-boot-sync",
                daemon=True,
            ),
            threading.Thread(target=listener.run_forever, args=(stop_event,), name="esl-events", daemon=True),
            threading.Thread(
                target=_delivery_loop,
                args=(delivery, queue, stop_event, delivery_liveness),
                name="event-delivery",
                daemon=True,
            ),
            threading.Thread(
                target=_reconcile_loop,
                args=(reconciler, stop_event, settings.reconcile_seconds, reconcile_liveness),
                name="reconcile",
                daemon=True,
            ),
            threading.Thread(
                target=_reap_loop,
                args=(sessions, stop_event, reaper_liveness),
                name="session-reaper",
                daemon=True,
            ),
            threading.Thread(
                target=_upload_loop,
                args=(uploader, stop_event, upload_liveness),
                name="recording-upload",
                daemon=True,
            ),
            threading.Thread(
                target=_callcenter_loop,
                args=(callcenter, stop_event, callbacks),
                name="callcenter",
                daemon=True,
            ),
            threading.Thread(
                target=_agent_update_loop,
                args=(callcenter, stop_event),
                name="callcenter-agents",
                daemon=True,
            ),
        ]
        workers.append(threading.Thread(target=_queue_status_loop, args=(queue_status, stop_event), name="queue-status", daemon=True))
        for worker in workers:
            worker.start()
        try:
            yield
        finally:
            stop_event.set()
            for worker in workers:
                worker.join(timeout=WORKER_JOIN_SECONDS)
            sessions.close()
            store.close()
            callbacks.ledger.close()
            queue.close()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    register_odoo_routes(
        app,
        settings,
        sessions,
        store,
        live_call=stream.live_call,
        esl=esl,
        callcenter=callcenter,
        queue_status=queue_status,
        object_store=rec_store,
        queue=queue,
        clock=clock,
    )
    register_xml_curl_route(
        app,
        settings,
        store,
        clock=clock,
        is_tenant_purged=queue.is_tenant_purged,
        waiting_count=callcenter.waiting_count,
        sound_available=esl.sound_available,
        callbacks=callbacks,
        announcements=callcenter,
    )
    register_admin_routes(
        app, settings, sessions, store, esl=esl, queue=queue, callcenter=callcenter, ingest=stream,
        queue_status=queue_status, callbacks=callbacks,
    )

    @app.get("/health")
    async def health() -> dict:
        reachable = await run_in_threadpool(esl.reachable)
        db_reachable = await run_in_threadpool(store.reachable)
        free_bytes = await run_in_threadpool(_free_bytes, settings.recordings_dir)
        depth = await run_in_threadpool(_queue_depth, queue)
        pending_uploads = await run_in_threadpool(_pending_upload_count, queue)
        now = clock()
        return snapshot(
            cell_id=settings.cell_id,
            esl_reachable=reachable,
            esl_connected=state.connected,
            cell_db_reachable=db_reachable,
            tenant_count=len(settings.tenants),
            recordings_free_bytes=free_bytes,
            recordings_min_free_bytes=settings.recordings_min_free_bytes,
            queue_depth=depth,
            delivery_last_success_at=delivery.last_success_at,
            workers={
                "delivery": delivery_liveness.report(now),
                "reconcile": reconcile_liveness.report(now),
                "sessions": reaper_liveness.report(now),
                "uploads": upload_liveness.report(now),
            },
            now=now,
            pending_uploads=pending_uploads,
        )

    @app.get("/pbx/recordings/{token}")
    async def recording(token: str, request: Request) -> Response:
        host = request.headers.get("host", "")
        tenant = settings.tenants.by_public_host(host)
        if tenant is None or await run_in_threadpool(queue.is_tenant_purged, tenant.tenant_id):
            raise HTTPException(status_code=404)
        payload = verify_recording_token(
            tenant.reverse_key,
            token,
            host=tenant.public_host,
            tenant_id=tenant.tenant_id,
            now=int(clock()),
        )
        if payload is None:
            raise HTTPException(status_code=404)
        call_id = payload["call"]
        if tenant.recording_storage is not None:
            try:
                remote = await run_in_threadpool(rec_store.open_stream, tenant.recording_storage, call_id)
            except ObjectStorageError as error:
                raise HTTPException(status_code=502) from error
            if remote is not None:
                chunks, content_length = remote
                headers = {"Cache-Control": "no-store"}
                if content_length is not None:
                    headers["Content-Length"] = str(content_length)
                closer = getattr(chunks, "close", None)
                background = BackgroundTask(closer) if callable(closer) else None
                return StreamingResponse(
                    chunks,
                    media_type=RECORDING_MEDIA_TYPE,
                    headers=headers,
                    background=background,
                )
        path = recording_path(settings.recordings_dir, tenant.tenant_id, call_id)
        if path is None:
            raise HTTPException(status_code=404)
        return FileResponse(path, media_type=RECORDING_MEDIA_TYPE, headers={"Cache-Control": "no-store"})

    return app


def _ivr_media_loop(settings: Settings, store: CellStore, queue: EventQueue, stop: threading.Event) -> None:
    media = PromptMedia(settings.ivr_media_dir)
    while not stop.is_set():
        for tenant in settings.tenants.all():
            if queue.is_tenant_purged(tenant.tenant_id):
                continue
            try:
                media.sweep(store, tenant.tenant_id, now=time.time())
            except (CellStoreError, OSError, ValueError) as error:
                log.warning("IVR media sweep skipped tenant=%s: %s", tenant.tenant_id, type(error).__name__)
        stop.wait(60)


def _delivery_loop(delivery: Delivery, queue: EventQueue, stop: threading.Event, liveness: Liveness) -> None:
    last_prune = 0.0
    while not stop.is_set():
        try:
            delivery.run_once()
            moment = time.time()
            if moment - last_prune >= PRUNE_SECONDS:
                queue.prune(now=int(moment))
                last_prune = moment
        except Exception as exc:  # noqa: BLE001 — one bad pass must not end the worker
            log.warning("queue pass skipped: %s", type(exc).__name__)
        finally:
            liveness.beat(time.time())
        stop.wait(DELIVERY_TICK_SECONDS)


def _reconcile_loop(reconciler: Reconciler, stop: threading.Event, interval: int, liveness: Liveness) -> None:
    while not stop.wait(interval):
        try:
            recovered = reconciler.run_once()
        except Exception as exc:  # noqa: BLE001 — one bad pass must not end the worker
            log.warning("reconciliation skipped: %s", type(exc).__name__)
        else:
            if recovered:
                log.info("reconciliation re-enqueued %d call leg(s)", recovered)
        finally:
            liveness.beat(time.time())


def _reap_loop(sessions: SessionManager, stop: threading.Event, liveness: Liveness) -> None:
    while not stop.is_set():
        try:
            sessions.reap()
        except Exception as exc:  # noqa: BLE001 — one bad pass must not end the worker
            log.warning("session reap skipped: %s", type(exc).__name__)
        finally:
            liveness.beat(time.time())
        stop.wait(REAP_TICK_SECONDS)


def _upload_loop(uploader: RecordingUploader, stop: threading.Event, liveness: Liveness) -> None:
    while not stop.is_set():
        try:
            uploader.run_once()
        except Exception as exc:  # noqa: BLE001 — one bad pass must not end the worker
            log.warning("recording upload pass skipped: %s", type(exc).__name__)
        finally:
            liveness.beat(time.time())
        stop.wait(UPLOAD_TICK_SECONDS)


def _callcenter_loop(callcenter: CallCenter, stop: threading.Event, callbacks=None) -> None:
    while not stop.wait(CALLCENTER_TICK_SECONDS):
        try:
            callcenter.tick()
            if callbacks is not None:
                callbacks.tick()
        except Exception as exc:  # noqa: BLE001 — one bad pass must not end the worker
            log.warning("queue engine pass skipped: %s", type(exc).__name__)


def _agent_update_loop(callcenter: CallCenter, stop: threading.Event) -> None:
    while not stop.is_set():
        try:
            callcenter.apply_agent_update(timeout=AGENT_UPDATE_WAIT_SECONDS)
        except Exception as exc:  # noqa: BLE001 — one bad update must not end the worker
            log.warning("agent status update skipped: %s", type(exc).__name__)


def _wait_http_ready(
    host: str,
    port: int,
    stop: threading.Event,
    *,
    timeout: float = HTTP_READY_TIMEOUT_SECONDS,
    poll_seconds: float = HTTP_READY_POLL_SECONDS,
    connect: Callable[[tuple[str, int], float], Any] | None = None,
) -> bool:
    """Wait until the local HTTP server accepts a TCP connection before asking FreeSWITCH to query ``mod_xml_curl``."""
    probe_host = "127.0.0.1" if host in ("", "0.0.0.0", "::") else host
    dial = connect or socket.create_connection
    deadline = time.monotonic() + timeout
    while not stop.is_set():
        try:
            with dial((probe_host, port), min(1.0, max(0.05, deadline - time.monotonic()))):
                return True
        except OSError:
            if time.monotonic() >= deadline:
                return False
            if stop.wait(poll_seconds):
                return False
    return False


def _sync_freeswitch_config(esl: EslClient) -> None:
    """Best-effort reload of FreeSWITCH ACLs and external gateways on boot / ESL reconnect."""
    try:
        if not esl.reload_acl():
            log.warning("FreeSWITCH reloadacl returned non-OK during sync")
        if not esl.rescan_external():
            log.warning("FreeSWITCH external profile rescan returned non-OK during sync")
    except Exception as exc:  # noqa: BLE001 — boot/reconnect sync is non-fatal
        log.warning("FreeSWITCH config sync skipped: %s", type(exc).__name__)


def _sync_freeswitch_config_when_ready(
    esl: EslClient,
    listen_host: str,
    listen_port: int,
    stop: threading.Event,
    *,
    wait_ready: Callable[[str, int, threading.Event], bool] = _wait_http_ready,
) -> bool:
    """Wait until ``POST /fs/xml-curl`` is actively listening before telling FreeSWITCH to reload ACLs/gateways."""
    if not wait_ready(listen_host, listen_port, stop):
        return False
    _sync_freeswitch_config(esl)
    return True


def _free_bytes(path: Path) -> int | None:
    try:
        return int(shutil.disk_usage(str(path)).free)
    except OSError:
        return None


def _queue_depth(queue: EventQueue) -> int | None:
    try:
        return queue.depth()
    except sqlite3.Error:
        return None


def _pending_upload_count(queue: EventQueue) -> int | None:
    try:
        return queue.pending_upload_count()
    except sqlite3.Error:
        return None


def _queue_status_loop(status: QueueStatus, stop: threading.Event) -> None:
    while not stop.wait(1):
        try:
            status.refresh()
        except Exception as exc:  # noqa: BLE001 — failed snapshots become stale and the next sweep retries
            log.warning("queue status pass skipped: %s", type(exc).__name__)
