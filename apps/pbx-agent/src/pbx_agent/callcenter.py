"""The call queue engine of the cell: ``mod_callcenter`` driven over ESL from ``cell-db``.

``mod_callcenter`` does the queueing and ringing. This module names every object inside the tenant's own domain
(queue ``q<id>@<domain>``, agent ``<ext>@<domain>``, contact ``user/<ext>@<domain>``), keeps queues, agents and tiers
equal to ``cell-db``, and reacts to the engine's events: waiting counts, retry and missed-call limits, effective agent
status, recording on agent answer and position prompts. Nothing here asks Odoo anything, so queues keep working while
it is unreachable.
"""

from __future__ import annotations

import logging
import re
import secrets
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from functools import partial
from typing import TYPE_CHECKING

from pbx_agent.cell_db import CellStoreError, QueueConfigRow
from pbx_agent.esl import EslError
from pbx_agent.events import NO_ANSWER_PREFIX, QUEUE_NAME, agent_break_event
from pbx_agent.recordings import recording_gate, recording_target
from pbx_agent.signing import CALL_ID
from pbx_agent.wait_estimate import MAX_ACTIVE_CALLS, WaitEstimates

if TYPE_CHECKING:
    from collections.abc import Callable, Collection

    from pbx_agent.cell_db import CellStore, QueueRow
    from pbx_agent.esl import EslClient
    from pbx_agent.queue import EventQueue
    from pbx_agent.settings import Settings
    from pbx_agent.tenants import TenantConfig

log = logging.getLogger(__name__)

MODULE = "mod_callcenter"
EVENT_SUBCLASS = "callcenter::info"
REGISTER_SUBCLASS = "sofia::register"
UNREGISTER_SUBCLASSES = frozenset({"sofia::unregister", "sofia::expire"})

STRATEGIES = {
    "ring_all": "ring-all",
    "longest_idle": "longest-idle-agent",
    "round_robin": "round-robin",
    "sequential": "sequentially-by-agent-order",
    "random": "random",
    "fewest_calls": "agent-with-fewest-calls",
}
HOLD_MUSIC = {
    "default": "local_stream://liwan_default",
    "ringback": "tone_stream://%(2000,4000,440,480);loops=-1",
    "silence": "silence_stream://-1",
}
ENGINE_STATUS = {"available": "Available", "break": "On Break", "offline": "Logged Out"}

DEFAULT_RING_SECONDS = 20
DEFAULT_WRAP_UP_SECONDS = 10
DEFAULT_MISSED_CALL_LIMIT = 3

# The agent did not take a call that rang for them.
MISSED_CAUSES = frozenset({"NO_ANSWER", "NO_USER_RESPONSE", "ALLOTTED_TIMEOUT", "CALL_REJECTED"})
# The offer was withdrawn (the caller left, or another agent answered first): neither a retry nor a missed call.
WITHDRAWN_CAUSES = frozenset({"ORIGINATOR_CANCEL", "LOSE_RACE"})
WAITING_MEMBER_STATES = frozenset({"Waiting", "Trying"})
# The caller is either leg of the bridge to the agent: the engine may bridge from the agent's channel.
BRIDGE_CALLER_HEADERS = ("Unique-ID", "Bridge-A-Unique-ID", "Bridge-B-Unique-ID", "variable_cc_member_session_uuid")

# Operator-provided, like every other prompt in the cell's sounds directory.
POSITION_PROMPT = "/usr/share/freeswitch/sounds/liwan/position/{position}.wav"
WAIT_PROMPT = "/usr/share/freeswitch/sounds/liwan/wait/{minutes}.wav"
QUEUE_ANNOUNCEMENT = "liwan_queue_announcement"
ANNOUNCEMENT_GUARD_SECONDS = 10

TICK_SECONDS = 5
REGISTRATION_REFRESH_SECONDS = 30

AGENT_EXTENSION = re.compile(r"[0-9]{2,10}")


def queue_name(tenant: TenantConfig, queue_id: int) -> str:
    return f"q{queue_id}@{tenant.domain}"


def agent_name(tenant: TenantConfig, extension: str) -> str:
    return f"{extension}@{tenant.domain}"


def no_answer_destination(queue_id: int) -> str:
    """The dialplan destination a caller is sent to when queue ``queue_id`` gives up on them."""
    return f"{NO_ANSWER_PREFIX}{queue_id}"


def split_table(reply: str) -> tuple[list[str], list[list[str]]]:
    """Header and rows of a ``callcenter_config ... list`` reply: a ``|`` separated header, rows, then ``+OK``."""
    lines = [line.split("|") for line in reply.splitlines() if "|" in line]
    return (lines[0], lines[1:]) if lines else ([], [])


def _table(reply: str) -> list[dict[str, str]]:
    header, rows = split_table(reply)
    return [dict(zip(header, row)) for row in rows]


@dataclass
class _Member:
    """One caller waiting in a queue."""

    joined_at: float
    announced_at: float
    failed_offers: dict[str, int] = field(default_factory=dict)


class CallCenter:
    """The queue engine of one cell. Every entry point is scoped to one tenant resolved by the caller or by domain."""

    def __init__(
        self,
        settings: Settings,
        store: CellStore,
        esl: EslClient,
        queue: EventQueue,
        *,
        clock: Callable[[], float] = time.time,
        is_callback_member: Callable[[str], bool] = lambda _channel: False,
    ) -> None:
        self._settings = settings
        self._store = store
        self._esl = esl
        self._queue = queue
        self._clock = clock
        self._is_callback_member = is_callback_member
        # Serialises configuration commands. ``load mod_callcenter`` makes FreeSWITCH call back for
        # ``callcenter.conf``, so rendering XML must never take it.
        self._apply_lock = threading.Lock()
        # Guards the in-memory counters; never held across an ESL command.
        self._lock = threading.Lock()
        self._waiting: dict[tuple[str, int], dict[str, _Member]] = {}
        self._missed: dict[tuple[str, str], int] = {}
        # Callers an agent answered whose bridge to that agent is not up yet.
        self._unbridged: dict[str, tuple[TenantConfig, int]] = {}
        self._estimates = WaitEstimates()
        self._announcements: dict[str, tuple[str, int, float, str]] = {}
        self._status: dict[str, str] = {}
        # Makes storing an agent's status and updating ``_pending_breaks`` one step. ``_apply_lock`` is never taken
        # while holding it, so the event listener cannot end up waiting for a rebuild.
        self._agent_state_lock = threading.Lock()
        # Automatic breaks not yet applied to the switch, minus those a status from Odoo has since replaced.
        self._pending_breaks: set[tuple[str, str]] = set()
        # Agent status work found by the event listener, in event order. A rebuild holds ``_apply_lock`` for long, so
        # the listener never takes it: another thread applies these. Only the latest registration change of an agent
        # is kept.
        self._agent_updates: OrderedDict[object, Callable[[], None]] = OrderedDict()
        self._agent_update_arrived = threading.Condition()
        self._ready = False
        self._rebuild_pending = False
        self._refreshed_at = 0.0

    # Configuration

    def rebuild(self) -> None:
        """Load the module if needed and rebuild every tenant's queues, agents, tiers and waiting counts."""
        with self._apply_lock:
            self._rebuild_pending = False
            try:
                if not self._esl.module_loaded(MODULE):
                    self._esl.load_module(MODULE)
            except EslError as exc:
                self._defer("module load", exc)
                return
            # An unreachable ``cell-db`` reads as "no queues", which would unload every live queue.
            if not self._store.reachable():
                self._defer("rebuild", CellStoreError("cell database unreachable"))
                return
            self._status.clear()
            for tenant in self._settings.tenants.all():
                try:
                    self._sync_tenant(tenant, reload_ids=None)
                    self._reseed_waiting(tenant)
                except (EslError, CellStoreError) as exc:
                    self._defer(f"rebuild of tenant {tenant.tenant_id}", exc)
            self._ready = True

    def sync_tenant(self, tenant: TenantConfig, *, reload_ids: Collection[int] = ()) -> None:
        """Apply the tenant's ``cell-db`` state to the switch, reloading the queues in ``reload_ids``."""
        with self._apply_lock:
            try:
                self._sync_tenant(tenant, reload_ids=reload_ids)
            except (EslError, CellStoreError) as exc:
                self._defer(f"sync of tenant {tenant.tenant_id}", exc)

    def purge_tenant(self, tenant: TenantConfig) -> None:
        """Remove a purged tenant from the engine; raises ``EslError`` so the purge is retried."""
        with self._lock:
            self._announcements = {caller: row for caller, row in self._announcements.items() if row[0] != tenant.tenant_id}
            for key in [k for k in self._waiting if k[0] == tenant.tenant_id]:
                del self._waiting[key]
            for key in [k for k in self._missed if k[0] == tenant.tenant_id]:
                del self._missed[key]
            self._pending_breaks = {k for k in self._pending_breaks if k[0] != tenant.tenant_id}
            for caller in [c for c, (owner, _) in self._unbridged.items() if owner.tenant_id == tenant.tenant_id]:
                del self._unbridged[caller]
        self._estimates.clear(tenant.tenant_id)
        with self._apply_lock:
            if self._esl.module_loaded(MODULE):
                self._sync_tenant(tenant, reload_ids=())

    def _defer(self, what: str, exc: Exception) -> None:
        self._rebuild_pending = True
        log.warning("queue engine %s deferred: %s", what, type(exc).__name__)

    def _active_queues(self, tenant: TenantConfig) -> list[QueueRow]:
        if self._queue.is_tenant_purged(tenant.tenant_id):
            return []
        return [queue for queue in self._store.list_queues(tenant.tenant_id) if queue.active]

    def _config(self, tenant_id: str) -> QueueConfigRow:
        return self._store.get_queue_config(tenant_id) or QueueConfigRow(
            tenant_id, DEFAULT_RING_SECONDS, DEFAULT_WRAP_UP_SECONDS, DEFAULT_MISSED_CALL_LIMIT
        )

    def _list(self, tenant: TenantConfig, command: str, column: str) -> list[dict[str, str]]:
        """Rows of a listing whose ``column`` names an object inside THIS tenant's domain."""
        suffix = f"@{tenant.domain}"
        return [row for row in _table(self._esl.run(f"callcenter_config {command}")) if row.get(column, "").endswith(suffix)]

    def _sync_tenant(self, tenant: TenantConfig, *, reload_ids: Collection[int] | None) -> None:
        """Make the switch match ``cell-db`` for one tenant; ``reload_ids=None`` reloads every queue."""
        queues = {queue_name(tenant, queue.queue_id): queue for queue in self._active_queues(tenant)}
        tiers = {
            (name, agent_name(tenant, member.extension)): member.position
            for name, queue in queues.items()
            for member in queue.members
        }
        extensions = sorted({member.extension for queue in queues.values() for member in queue.members})
        agents = {agent_name(tenant, extension) for extension in extensions}

        loaded = {row["name"] for row in self._list(tenant, "queue list", "name")}
        existing_tiers = {(row["queue"], row["agent"]) for row in self._list(tenant, "tier list", "queue")}
        existing_agents = {row["name"] for row in self._list(tenant, "agent list", "name")}

        for queue, agent in sorted(existing_tiers - set(tiers)):
            self._esl.run(f"callcenter_config tier del {queue} {agent}")
        for agent in sorted(existing_agents - agents):
            self._esl.run(f"callcenter_config agent del {agent}")
            self._status.pop(agent, None)
        for name in sorted(loaded - set(queues)):
            self._esl.run(f"callcenter_config queue unload {name}")
        for name, queue in sorted(queues.items()):
            if name not in loaded:
                self._esl.run(f"callcenter_config queue load {name}")
            elif reload_ids is None or queue.queue_id in reload_ids:
                self._esl.run(f"callcenter_config queue reload {name}")

        config = self._config(tenant.tenant_id)
        for extension in extensions:
            agent = agent_name(tenant, extension)
            if agent not in existing_agents:
                self._esl.run(f"callcenter_config agent add {agent} callback")
                self._status.pop(agent, None)
            self._esl.run(f"callcenter_config agent set contact {agent} [leg_timeout={config.ring_seconds}]user/{agent}")
            # Missed calls are counted here so that Odoo hears about the break; the engine's own limit stays off.
            self._esl.run(f"callcenter_config agent set max_no_answer {agent} 0")
            self._esl.run(f"callcenter_config agent set wrap_up_time {agent} {config.wrap_up_seconds}")
            self._refresh_agent(tenant, extension)
        for (queue, agent), position in sorted(tiers.items()):
            if (queue, agent) in existing_tiers:
                self._esl.run(f"callcenter_config tier set position {queue} {agent} {position}")
            else:
                self._esl.run(f"callcenter_config tier add {queue} {agent} 1 {position}")

    # Agent status

    def routing_changed(self, tenant: TenantConfig, extension: str) -> None:
        """Apply the DND overlay without altering business status or a connected call."""
        with self._apply_lock:
            if not any(member.extension == extension for queue in self._active_queues(tenant) for member in queue.members):
                return
            try:
                self._refresh_agent(tenant, extension)
            except EslError as error:
                self._defer(f"routing status of tenant {tenant.tenant_id}", error)
                raise

    def agent_status_requested(self, tenant: TenantConfig, extension: str, status: str) -> None:
        """Store and apply a status Odoo sent; it replaces a break still waiting to be applied. Odoo also resends it
        hourly, so only a different one forgets the calls the agent missed before it."""
        with self._agent_state_lock:
            previous = self._store.list_agent_statuses(tenant.tenant_id).get(extension)
            self._store.upsert_agent_status(tenant.tenant_id, extension=extension, status=status)
            with self._lock:
                self._pending_breaks.discard((tenant.tenant_id, extension))
                if status != previous:
                    self._missed.pop((tenant.tenant_id, extension), None)
        self._refresh_if_member(tenant, extension)

    def agent_states(self, tenant: TenantConfig) -> dict[str, str]:
        """The engine's call state of each of the tenant's agents by extension; empty when it cannot be read."""
        try:
            rows = self._list(tenant, "agent list", "name")
        except EslError:
            return {}
        return {row["name"].partition("@")[0]: row["state"] for row in rows if row.get("state")}

    def _refresh_if_member(self, tenant: TenantConfig, extension: str, *, registered: bool | None = None) -> None:
        with self._apply_lock:
            if not any(member.extension == extension for queue in self._active_queues(tenant) for member in queue.members):
                return
            try:
                self._refresh_agent(tenant, extension, registered=registered)
            except EslError as exc:
                self._defer(f"agent status of tenant {tenant.tenant_id}", exc)

    def _refresh_registrations(self) -> None:
        """Re-check every agent's device with one registration listing, and one queue read per tenant."""
        with self._apply_lock:
            try:
                registered = self._esl.registered_users()
            except EslError as exc:
                log.warning("device registrations not re-checked: %s", type(exc).__name__)
                return
            for tenant in self._settings.tenants.all():
                extensions = sorted({m.extension for q in self._active_queues(tenant) for m in q.members})
                statuses = self._store.list_agent_statuses(tenant.tenant_id)
                try:
                    for extension in extensions:
                        present = agent_name(tenant, extension) in registered
                        self._refresh_agent(tenant, extension, registered=present, statuses=statuses)
                except EslError as exc:
                    self._defer(f"agent status of tenant {tenant.tenant_id}", exc)

    def _refresh_agent(
        self,
        tenant: TenantConfig,
        extension: str,
        *,
        registered: bool | None = None,
        statuses: dict[str, str] | None = None,
    ) -> None:
        """Effective status: what the agent asked for while a device is registered, otherwise logged out."""
        if statuses is None:
            statuses = self._store.list_agent_statuses(tenant.tenant_id)
        desired = statuses.get(extension, "offline")
        routing = self._store.get_extension_routing(tenant.tenant_id, extension=extension)
        if routing is not None and routing.do_not_disturb:
            desired = "offline"
        if desired != "offline" and registered is None:
            registered = self._esl.user_registered(tenant.domain, extension)
        self._set_status(agent_name(tenant, extension), ENGINE_STATUS[desired if registered else "offline"])

    def _set_status(self, agent: str, status: str) -> None:
        if self._status.get(agent) == status:
            return
        self._esl.run(f"callcenter_config agent set status {agent} '{status}'")
        self._status[agent] = status

    # Events

    def stream_connected(self) -> None:
        """Forget the answered calls waiting for their bridge: one missed while disconnected never arrives."""
        with self._lock:
            self._unbridged.clear()
            self._announcements.clear()
        self._estimates.clear()

    def handle_event(self, event: dict[str, str]) -> None:
        """React to a queue engine or device registration ``CUSTOM`` ESL event, a ``CHANNEL_BRIDGE`` or a
        ``CHANNEL_HANGUP_COMPLETE``."""
        if event.get("Event-Name") == "CHANNEL_BRIDGE":
            self._on_bridge(event)
            return
        if event.get("Event-Name") == "CHANNEL_HANGUP_COMPLETE":
            self._estimates.completed(event.get("Unique-ID", ""), now=self._clock())
            # A caller who hung up is never bridged.
            with self._lock:
                self._unbridged.pop(event.get("Unique-ID", ""), None)
                self._announcements.pop(event.get("Unique-ID", ""), None)
            return
        subclass = event.get("Event-Subclass", "")
        if subclass == EVENT_SUBCLASS:
            self._on_queue_event(event)
        elif subclass == REGISTER_SUBCLASS or subclass in UNREGISTER_SUBCLASSES:
            self._on_registration(event, registered=True if subclass == REGISTER_SUBCLASS else None)

    def _on_registration(self, event: dict[str, str], *, registered: bool | None) -> None:
        # An unregistration or expiry may leave another registration behind, so the switch is asked.
        for user_header, host_header in (("from-user", "from-host"), ("user", "host"), ("to-user", "to-host")):
            extension = event.get(user_header, "")
            tenant = self._settings.tenants.by_domain(event.get(host_header, "").lower())
            if tenant is not None and AGENT_EXTENSION.fullmatch(extension):
                update = partial(self._refresh_if_member, tenant, extension, registered=registered)
                self._hand_over((tenant.tenant_id, extension), update)
                return

    def _on_queue_event(self, event: dict[str, str]) -> None:
        match = QUEUE_NAME.fullmatch(event.get("CC-Queue", ""))
        if match is None:
            return
        tenant = self._settings.tenants.by_domain(match.group(2))
        if tenant is None or self._queue.is_tenant_purged(tenant.tenant_id):
            return
        queue_id = int(match.group(1))
        caller = event.get("CC-Member-Session-UUID", "")
        if not CALL_ID.fullmatch(caller):
            return
        key = (tenant.tenant_id, queue_id)
        action = event.get("CC-Action")
        if action == "member-queue-start":
            now = self._clock()
            with self._lock:
                self._waiting.setdefault(key, {})[caller] = _Member(joined_at=now, announced_at=now)
        elif action == "member-queue-end":
            with self._lock:
                self._waiting.get(key, {}).pop(caller, None)
                # An answered call can report its end before its bridge arrives, so only a caller who left unanswered
                # is forgotten.
                if event.get("CC-Cause") == "Cancel":
                    self._unbridged.pop(caller, None)
        elif action in ("bridge-agent-start", "bridge-agent-fail"):
            extension, _, domain = event.get("CC-Agent", "").partition("@")
            if domain != tenant.domain or not AGENT_EXTENSION.fullmatch(extension):
                return
            if action == "bridge-agent-start":
                self._on_answer(tenant, queue_id, caller, extension)
            else:
                self._on_failed_offer(tenant, queue_id, caller, extension, event.get("CC-Hangup-Cause", ""))

    def _on_answer(self, tenant: TenantConfig, queue_id: int, caller: str, extension: str) -> None:
        with self._lock:
            self._waiting.get((tenant.tenant_id, queue_id), {}).pop(caller, None)
            self._missed.pop((tenant.tenant_id, extension), None)
            if not self._is_callback_member(caller):
                self._unbridged[caller] = (tenant, queue_id)
        try:
            self._esl.set_channel_var(caller, "liwan_queue_outcome", "answered")
            self._esl.set_channel_var(caller, "liwan_queue_left_epoch", str(int(self._clock())))
            self._esl.set_channel_var(caller, "liwan_answered_extension", extension)
        except EslError as exc:
            log.warning("queue answer not tagged: tenant %s call %s (%s)", tenant.tenant_id, caller, type(exc).__name__)

    def _on_bridge(self, event: dict[str, str]) -> None:
        legs = [event.get(header, "") for header in BRIDGE_CALLER_HEADERS]
        with self._lock:
            caller = next((leg for leg in legs if leg in self._unbridged), None)
            if caller is None:
                return
            tenant, queue_id = self._unbridged.pop(caller)
        self._record_answered_call(tenant, queue_id, caller)
        queue = self._store.get_queue(tenant.tenant_id, queue_id=queue_id)
        if queue is not None and queue.wait_time_announcement and not self._is_callback_member(caller):
            self._estimates.bridged(tenant.tenant_id, queue_id, caller, now=self._clock())

    def _record_answered_call(self, tenant: TenantConfig, queue_id: int, caller: str) -> None:
        """Start recording a queue call once it is bridged; a missing or failed announcement means no recording.

        The engine reports the answer before it bridges, and an announcement sent then can be cut off by the bridge.
        """
        queue = self._store.get_queue(tenant.tenant_id, queue_id=queue_id)
        if queue is None or queue.recording != "policy":
            return
        config = recording_gate(self._settings.recordings_dir, tenant, self._store)
        if config is None:
            return
        try:
            if config.announce:
                sound = self._settings.recording_announce_sound
                if not self._esl.sound_available(sound):
                    log.warning("recording not started: tenant %s call %s (announcement missing)", tenant.tenant_id, caller)
                    return
                self._esl.broadcast(caller, sound, "both")
            self._esl.set_channel_var(caller, "RECORD_STEREO", "true")
            self._esl.start_recording(caller, recording_target(self._settings.recordings_dir, tenant.tenant_id, caller))
        except EslError as exc:
            log.warning("recording not started: tenant %s call %s (%s)", tenant.tenant_id, caller, type(exc).__name__)

    def _on_failed_offer(self, tenant: TenantConfig, queue_id: int, caller: str, extension: str, cause: str) -> None:
        if cause in WITHDRAWN_CAUSES:
            return
        if cause in MISSED_CAUSES:
            self._count_missed_call(tenant, extension)
        queue = self._store.get_queue(tenant.tenant_id, queue_id=queue_id)
        if queue is None:
            return
        with self._lock:
            waiting = self._waiting.get((tenant.tenant_id, queue_id), {})
            member = waiting.get(caller)
            if member is None:
                return
            member.failed_offers[extension] = member.failed_offers.get(extension, 0) + 1
            # Ring-all offers the call to everyone at once, so one round is one attempt.
            count = max if queue.strategy == "ring_all" else sum
            if count(member.failed_offers.values()) <= queue.no_answer_retries:
                return
            del waiting[caller]
        try:
            self._esl.transfer(caller, no_answer_destination(queue_id), tenant.context)
        except EslError as exc:
            log.warning("queue overflow transfer failed: tenant %s call %s (%s)", tenant.tenant_id, caller, type(exc).__name__)

    def _count_missed_call(self, tenant: TenantConfig, extension: str) -> None:
        """Put an agent on break after the tenant's limit of consecutive missed calls, and tell Odoo."""
        limit = self._config(tenant.tenant_id).auto_unavailable_missed_calls
        if not limit:
            return
        key = (tenant.tenant_id, extension)
        with self._lock:
            missed = self._missed.get(key, 0) + 1
            if missed < limit:
                self._missed[key] = missed
                return
            self._missed.pop(key, None)
        with self._agent_state_lock:
            with self._lock:
                self._pending_breaks.add(key)
            try:
                self._store.upsert_agent_status(tenant.tenant_id, extension=extension, status="break")
            except CellStoreError as exc:
                log.warning("agent break not stored: tenant %s (%s)", tenant.tenant_id, type(exc).__name__)
            self._hand_over(object(), partial(self._apply_break, tenant, extension))
            # Stamped before a later status can replace the break: Odoo ignores a break older than its own change.
            now = self._clock()
            self._queue.enqueue(tenant.tenant_id, agent_break_event(tenant.database, extension, now=now), now=int(now))

    def _apply_break(self, tenant: TenantConfig, extension: str) -> None:
        with self._apply_lock:
            key = (tenant.tenant_id, extension)
            with self._lock:
                if key not in self._pending_breaks:
                    return
                self._pending_breaks.remove(key)
            try:
                self._set_status(agent_name(tenant, extension), ENGINE_STATUS["break"])
            except EslError as exc:
                self._defer(f"agent break of tenant {tenant.tenant_id}", exc)

    def _hand_over(self, key: object, update: Callable[[], None]) -> None:
        """Queue ``update`` last, dropping a waiting one with the same ``key``."""
        with self._agent_update_arrived:
            self._agent_updates.pop(key, None)
            self._agent_updates[key] = update
            self._agent_update_arrived.notify()

    def apply_agent_update(self, *, timeout: float = 0) -> bool:
        """Apply the oldest agent status change the event listener handed over; ``False`` when none arrived."""
        with self._agent_update_arrived:
            if not self._agent_update_arrived.wait_for(lambda: self._agent_updates, timeout):
                return False
            _, update = self._agent_updates.popitem(last=False)
        update()
        return True

    # Waiting callers

    def waiting_count(self, tenant_id: str, queue_id: int) -> int:
        with self._lock:
            return len(self._waiting.get((tenant_id, queue_id), {}))

    def _reseed_waiting(self, tenant: TenantConfig) -> None:
        """Rebuild the tenant's waiting counts from the switch after events may have been missed."""
        now = self._clock()
        seeded: dict[tuple[str, int], dict[str, _Member]] = {}
        for queue in self._active_queues(tenant):
            rows = _table(self._esl.run(f"callcenter_config queue list members {queue_name(tenant, queue.queue_id)}"))
            seeded[(tenant.tenant_id, queue.queue_id)] = {
                row["session_uuid"]: _Member(joined_at=float(row.get("joined_epoch") or now), announced_at=now)
                for row in rows
                if row.get("state") in WAITING_MEMBER_STATES and row.get("session_uuid")
            }
        with self._lock:
            for key in [k for k in self._waiting if k[0] == tenant.tenant_id]:
                del self._waiting[key]
            self._waiting.update(seeded)

    # Periodic work

    def tick(self) -> None:
        """Retry a deferred rebuild, re-check device registrations and play due position prompts."""
        if self._rebuild_pending:
            self.rebuild()
        if not self._ready:
            return
        now = self._clock()
        if now - self._refreshed_at >= REGISTRATION_REFRESH_SECONDS:
            self._refreshed_at = now
            self._refresh_registrations()
        self._announce_positions(now)

    def _announce_positions(self, now: float) -> None:
        with self._lock:
            self._announcements = {call: row for call, row in self._announcements.items() if row[2] > now}
            snapshot = {
                key: sorted(members.items(), key=lambda item: item[1].joined_at)
                for key, members in self._waiting.items()
                if members
            }
        for (tenant_id, queue_id), members in snapshot.items():
            queue = self._store.get_queue(tenant_id, queue_id=queue_id)
            if queue is None or not queue.active or not (queue.position_announcement or queue.wait_time_announcement):
                continue
            for position, (caller, member) in enumerate(members, start=1):
                if now - member.announced_at < queue.position_announcement_seconds:
                    continue
                member.announced_at = now
                try:
                    if queue.wait_time_announcement:
                        self._schedule_announcement(tenant_id, queue_id, caller, now=now)
                    else:
                        self._esl.broadcast(caller, POSITION_PROMPT.format(position=position), "aleg")
                except EslError as exc:
                    log.warning("position prompt failed: tenant %s call %s (%s)", tenant_id, caller, type(exc).__name__)

    def _schedule_announcement(self, tenant_id, queue_id, caller, *, now):
        tenant = self._settings.tenants.by_tenant_id(tenant_id)
        if tenant is None or self._queue.is_tenant_purged(tenant_id) or not CALL_ID.fullmatch(caller) or self._is_callback_member(caller):
            return
        token = secrets.token_hex(16)
        with self._lock:
            self._announcements = {call: row for call, row in self._announcements.items() if row[2] > now}
            if caller in self._announcements or len(self._announcements) >= MAX_ACTIVE_CALLS:
                return
            self._announcements[caller] = (tenant_id, queue_id, now + ANNOUNCEMENT_GUARD_SECONDS, token)
        self._esl.set_channel_var(caller, "liwan_queue_announcement_token", token)
        self._esl.execute_extension(caller, QUEUE_ANNOUNCEMENT, tenant.context)

    def render_announcement(self, tenant, params):
        """Called by the event-locked channel extension, immediately before playing any queue audio."""
        from pbx_agent.xml_curl import NOT_FOUND_XML, _action, _dialplan_xml

        caller = params.get("Unique-ID") or params.get("variable_uuid") or ""
        token = params.get("variable_liwan_queue_announcement_token", "")
        now = self._clock()
        with self._lock:
            pending = self._announcements.get(caller)
            if (pending is None or pending[0] != tenant.tenant_id or pending[2] <= now
                    or not secrets.compare_digest(pending[3], token)):
                return NOT_FOUND_XML
            del self._announcements[caller]
        queue_id = pending[1]
        empty = _dialplan_xml(tenant.context, "queue_announcement_skipped", [])
        if self._queue.is_tenant_purged(tenant.tenant_id) or self._is_callback_member(caller):
            return empty
        queue = self._store.get_queue(tenant.tenant_id, queue_id=queue_id)
        if queue is None or not queue.active or not queue.wait_time_announcement:
            return empty
        try:
            for name in ("cc_agent_found", "cc_agent_bridged", "bridge_uuid", "liwan_callback_internal", "liwan_callback_offer_token"):
                value = params.get("variable_" + name) or self._esl.run(f"uuid_getvar {caller} {name}")
                if (name in {"cc_agent_found", "cc_agent_bridged", "liwan_callback_internal"} and value == "true"
                        or name in {"bridge_uuid", "liwan_callback_offer_token"} and value not in {"", "_undef_", "false"}):
                    return empty
            name = queue_name(tenant, queue_id)
            members = [row for row in _table(self._esl.run(f"callcenter_config queue list members {name}"))
                       if row.get("queue") == name and row.get("state") in WAITING_MEMBER_STATES
                       and CALL_ID.fullmatch(row.get("session_uuid", ""))]
            members.sort(key=lambda row: float(row.get("joined_epoch") or now))
            position = next((index for index, row in enumerate(members, start=1) if row["session_uuid"] == caller), None)
            if position is None:
                return empty
            prompts = [POSITION_PROMPT.format(position=position)] if queue.position_announcement else []
            minutes = self._estimated_wait_minutes(tenant, queue, members, position, now=now)
            if minutes is not None:
                prompts.append(WAIT_PROMPT.format(minutes=minutes))
            return _dialplan_xml(tenant.context, "queue_announcement", [
                _action("unset", "liwan_queue_announcement_token"),
                *(_action("playback", prompt) for prompt in prompts if self._esl.sound_available(prompt)),
            ])
        except (EslError, ValueError) as error:
            log.warning("queue announcement skipped: tenant %s call %s (%s)", tenant.tenant_id, caller, type(error).__name__)
            return empty

    def _estimated_wait_minutes(self, tenant, queue, members, position, *, now):
        try:
            registered = self._esl.registered_users()
            configured = {agent_name(tenant, member.extension) for member in queue.members}
            agents = [row for row in self._list(tenant, "agent list", "name")
                      if row.get("name") in configured & registered and row.get("status") == "Available"
                      and not ((routing := self._store.get_extension_routing(
                          tenant.tenant_id, extension=row["name"].partition("@")[0])) is not None and routing.do_not_disturb)
                      and row.get("state") in {"Waiting", "Receiving", "In a queue call", "Idle"}]
            wrap_up = self._config(tenant.tenant_id).wrap_up_seconds
            busy = sum(row.get("state") in {"Receiving", "In a queue call"}
                       or float(row.get("last_bridge_end") or 0) + wrap_up > now for row in agents)
            joined = float(members[position - 1].get("joined_epoch") or 0)
            if not 0 < joined <= now:
                return None
            return self._estimates.minutes(tenant.tenant_id, queue.queue_id, now=now, ahead=position - 1,
                                              staff=len(agents), busy=busy, wrap_up_seconds=wrap_up,
                                              remaining_seconds=queue.max_wait_seconds - (now - joined))
        except (EslError, ValueError) as error:
            log.warning("wait estimate skipped: tenant %s queue %s (%s)", tenant.tenant_id, queue.queue_id, type(error).__name__)
            return None
