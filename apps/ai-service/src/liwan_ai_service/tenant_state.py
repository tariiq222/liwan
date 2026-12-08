"""One store and one graph per tenant database, opened on demand and closed when idle.

The database is the tenant boundary: a tenant's runs, checkpoints and graph live in its own pool, never in a
shared one. Release control state (the deployment identity) stays in ``control.py``. The runtime only validates
a tenant schema; the operator bootstrap creates it.
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

from psycopg.conninfo import make_conninfo

from liwan_ai_service.control import StateCompatibilityError
from liwan_ai_service.knowledge import KnowledgeStore, PostgresKnowledgeStore
from liwan_ai_service.memory import MemoryMemoryStore, MemoryStore, PostgresMemoryStore
from liwan_ai_service.store import MemoryRunStore, PostgresRunStore, RunStore, validate_tenant
from liwan_ai_service.tenancy import TenantDirectory
from liwan_ai_service.tenant_config import MemoryTenantConfig, PostgresTenantConfig, TenantConfigStore

log = logging.getLogger(__name__)
UNINITIALIZED = "ai_state_uninitialized"  # the one StateCompatibilityError a sweep may skip
CONNECT_TIMEOUT_SECONDS = 5  # a tenant database that does not answer fails the request fast, not after the pool's retries
MAX_OPEN_POOLS = 32  # tenant pools one process keeps open at once; the bound is strict
POOL_MAX_SIZE = 5  # connections of one tenant pool
MAX_STATE_CONNECTIONS = MAX_OPEN_POOLS * POOL_MAX_SIZE  # worst case of one process, read by the Postgres sizing
POOL_WAIT_SECONDS = 10  # how long a caller waits for a busy pool to free a place at the bound before it is refused


class TenantStateUnavailable(RuntimeError):
    """The tenant database could not be reached; the message never carries the connection string."""


@dataclass(frozen=True)
class TenantState:
    database: str
    store: RunStore
    graph: object
    config: TenantConfigStore = field(default_factory=MemoryTenantConfig)
    memory: MemoryStore = field(default_factory=MemoryMemoryStore)
    knowledge: KnowledgeStore | None = None  # the vector index lives in Postgres only: memory state has no knowledge search


class TenantStates:
    """Every served tenant's state: memory for development, a bounded pool per database in production."""

    def __init__(
        self,
        directory: TenantDirectory,
        base_conninfo: str | None,
        graph_factory: Callable[[object], object],
        *,
        max_open: int = MAX_OPEN_POOLS,
        idle_seconds: float = 300,
        pool_max_size: int = POOL_MAX_SIZE,
        pool_wait_seconds: float = POOL_WAIT_SECONDS,
    ) -> None:
        if max_open < 1:
            msg = "max_open must be at least 1"
            raise ValueError(msg)
        self.directory = directory
        self.base_conninfo = base_conninfo
        self.graph_factory = graph_factory
        self.max_open = max_open
        self.idle_seconds = idle_seconds
        self.pool_max_size = pool_max_size
        self.pool_wait_seconds = pool_wait_seconds
        self._states: dict[str, TenantState] = {}
        self._pools: dict[str, object] = {}
        self._used_at: dict[str, float] = {}
        self._touches: dict[str, int] = {}  # a new id per use: a sweep sees whether a request used the state since
        self._sequence = 0
        self._active: dict[str, int] = {}  # requests and sweeps using a state now: its pool is never closed under them
        self._locks: dict[str, asyncio.Lock] = {}
        self._pool_changes = asyncio.Lock()  # opening, evicting and closing a pool never interleave
        self._pool_freed = asyncio.Event()  # set when a state stops being used: an opener waiting at the bound retries

    @asynccontextmanager
    async def use(self, tenant: str) -> AsyncIterator[TenantState]:
        """The tenant's state, kept open until the block ends; ``UnknownTenant`` when this deployment does not serve it.

        Idle and least-recently-used closing skip a state in use, so a long run never loses its pool midway. When
        ``max_open`` pools are open and all in use, opening another waits ``pool_wait_seconds`` for one to be freed,
        then raises ``TenantStateUnavailable``.
        """
        database = self.directory.database_for(tenant)
        state = await self._state_for(database)
        try:
            yield state
        finally:
            self._release(database)

    async def each(self, on_unavailable: Callable[[str, Exception], None] | None = None) -> AsyncIterator[TenantState]:
        """Every served tenant's state in directory order, skipping a database whose state was never initialized.

        A database that cannot be opened, or whose state this runtime cannot use, stops the iteration, so a release
        check never counts it as idle, unless ``on_unavailable`` is given: then it receives the database and the
        error, and the iteration goes on. Callers close it with ``contextlib.aclosing`` so a failure mid-sweep
        releases its states at once.
        The Postgres states this iteration itself opened are closed afterwards, unless a request used them
        meanwhile; a memory state lives for the process. Visiting a state that was already open is not a use: its
        idle time keeps counting from the last request.
        """
        opened: dict[str, int] = {}
        try:
            for database in self.directory.databases():
                try:
                    state = await self._state_for(database, opened)
                except StateCompatibilityError as error:
                    if str(error) == UNINITIALIZED:  # no AI state yet: nothing to count or clean there
                        log.warning("database %s has no initialized AI state; skipped", database)
                        continue
                    if on_unavailable is None:
                        raise  # an incompatible state is never counted as idle or silently left uncleaned
                    on_unavailable(database, error)
                    continue
                except Exception as error:
                    if on_unavailable is None:
                        raise
                    on_unavailable(database, error)
                    continue
                try:
                    yield state
                finally:
                    self._release(database, touch=False)  # a sweep is not a use: it must not keep the pool open
        finally:
            await self._close_opened(opened)

    async def close_idle(self) -> None:
        """Close every Postgres pool unused for more than ``idle_seconds``."""
        cutoff = time.monotonic() - self.idle_seconds
        await self._close_where(lambda database: self._used_at[database] < cutoff)

    async def aclose(self) -> None:
        await self._close_where(lambda database: True, include_active=True)  # shutdown: nothing may outlive it
        self._states.clear()  # memory states have nothing to close, but they are caches too
        self._used_at.clear()
        self._touches.clear()

    async def _state_for(self, database: str, opened: dict[str, int] | None = None) -> TenantState:
        """The cached state of one database, opened and cached once even for concurrent callers.

        With ``opened`` the caller is a sweep: a state this call itself opened is recorded so the sweep can close it
        afterwards, and a state that was already open keeps its last use.
        """
        async with self._lock_for(database):  # one opener per database: concurrent callers share one state
            cached = self._states.get(database)
            if cached is None:
                state = await self._open(database)
                self._touch(database)
                if opened is not None:
                    opened[database] = self._touches[database]
            else:
                state = cached
                if opened is None:
                    self._touch(database)
            self._active[database] = self._active.get(database, 0) + 1  # same step as the lookup: no close in between
            return state

    async def _open(self, database: str) -> TenantState:
        """Open and cache one database's state; a failure caches nothing and reaches the caller unchanged.

        Eviction, opening and registration hold one lock, so the bound over open pools is strict and the least
        recently used pool is closed before the new one is opened. A per-database lock already serializes opens
        of the same database, so this only orders different ones. While every open pool is in use at the bound,
        the lock is released and the open waits for a state to be freed, at most ``pool_wait_seconds`` in all.
        """
        deadline = time.monotonic() + self.pool_wait_seconds
        while True:
            async with self._pool_changes:
                if self._has_room():
                    for evicted in self._evict_oldest():
                        await evicted.close()
                    state, pool = await self._build(database)
                    if pool is not None:
                        self._pools[database] = pool
                    self._states[database] = state
                    return state
                self._pool_freed.clear()  # same step as the check: a release after it is never missed
            try:
                async with asyncio.timeout(deadline - time.monotonic()):
                    await self._pool_freed.wait()
            except TimeoutError:
                log.warning("all %d open AI state pools stayed in use; %s was not opened", len(self._pools), database)
                raise TenantStateUnavailable("ai_state_unavailable") from None

    async def _build(self, database: str) -> tuple[TenantState, object | None]:
        if self.base_conninfo is None:
            return self._memory_state(database), None
        return await self._postgres_state(database)

    def _memory_state(self, database: str) -> TenantState:
        from langgraph.checkpoint.memory import InMemorySaver

        return TenantState(database, MemoryRunStore(), self.graph_factory(InMemorySaver()), MemoryTenantConfig(), MemoryMemoryStore())

    async def _postgres_state(self, database: str) -> tuple[TenantState, object]:
        conninfo = make_conninfo(self.base_conninfo, dbname=database, options="-c search_path=liwan_ai")
        pool, checkpointer = await self._open_pool(conninfo)
        try:
            state = TenantState(
                database, PostgresRunStore(pool), self.graph_factory(checkpointer), PostgresTenantConfig(pool), PostgresMemoryStore(pool),
                PostgresKnowledgeStore(pool),
            )
            return state, pool
        except BaseException:
            await pool.close()
            raise

    async def _open_pool(self, conninfo: str):
        """A pool of one tenant database, validated through one direct connection before any request uses it."""
        import psycopg
        from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
        from psycopg_pool import AsyncConnectionPool

        try:
            probe = await psycopg.AsyncConnection.connect(conninfo, autocommit=True, connect_timeout=CONNECT_TIMEOUT_SECONDS)
        except psycopg.OperationalError:
            raise TenantStateUnavailable("ai_state_unavailable") from None
        async with probe:
            await validate_tenant(probe, len(AsyncPostgresSaver.MIGRATIONS) - 1)
        pool = AsyncConnectionPool(
            conninfo, min_size=0, max_size=self.pool_max_size, kwargs={"autocommit": True, "prepare_threshold": 0}, open=False,
        )
        await pool.open()
        return pool, AsyncPostgresSaver(pool)

    def _has_room(self) -> bool:
        """Whether one more pool fits under ``max_open``, as it is or after evicting the idle ones."""
        return len(self._pools) - len(self._idle_pools()) < self.max_open

    def _idle_pools(self) -> list[str]:
        return [database for database in self._pools if not self._active.get(database)]

    def _evict_oldest(self) -> list[object]:
        """Forget the least recently used idle pools while one more open state would exceed ``max_open``.

        Pools in use are never evicted; the caller checks ``_has_room`` first, so enough idle ones exist.
        """
        evicted = []
        while len(self._pools) >= self.max_open:
            pool = self._forget(min(self._idle_pools(), key=lambda database: self._used_at[database]))
            if pool is not None:
                evicted.append(pool)
        return evicted

    async def _close_opened(self, opened: dict[str, int]) -> None:
        if self.base_conninfo is None:
            return
        await self._close_where(
            lambda database: database in opened  # only a state no request used since this sweep itself opened it
            and self._touches.get(database) == opened[database],
        )

    async def _close_where(self, close, *, include_active: bool = False) -> None:
        """Remove the matching Postgres pools that nothing uses from the cache, then close them."""
        async with self._pool_changes:
            pools = [self._forget(database) for database in list(self._pools)
                     if (include_active or not self._active.get(database)) and close(database)]
            for pool in pools:
                if pool is not None:
                    await pool.close()

    def _forget(self, database: str) -> object | None:
        self._states.pop(database, None)
        self._used_at.pop(database, None)
        self._touches.pop(database, None)
        return self._pools.pop(database, None)

    def _release(self, database: str, *, touch: bool = True) -> None:
        remaining = self._active.get(database, 0) - 1
        if remaining > 0:
            self._active[database] = remaining
        else:
            self._active.pop(database, None)
            self._pool_freed.set()
        if touch and database in self._used_at:
            self._touch(database)  # idle time counts from the end of the last use, not its start

    def _touch(self, database: str) -> None:
        self._sequence += 1
        self._used_at[database] = time.monotonic()
        self._touches[database] = self._sequence

    def _lock_for(self, database: str) -> asyncio.Lock:
        lock = self._locks.get(database)
        if lock is None:
            lock = self._locks[database] = asyncio.Lock()
        return lock
