"""The state pool: one store and one graph per tenant database, isolated, reopened, and closed when idle."""
import asyncio
import os
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo

from liwan_ai_service.control import StateCompatibilityError
from liwan_ai_service.store import initialize_tenant
from liwan_ai_service.tenancy import DATABASE_NAME, TenantDirectory, UnknownTenant
from liwan_ai_service.tenant_state import (
    MAX_OPEN_POOLS,
    MAX_STATE_CONNECTIONS,
    POOL_MAX_SIZE,
    TenantState,
    TenantStates,
    TenantStateUnavailable,
)
from tests.test_tenancy import DEMO_ID, demo_directory, demo_target

requires_postgres = pytest.mark.skipif(not os.environ.get("AI_TEST_DATABASE_URL"), reason="needs AI_TEST_DATABASE_URL")


async def state_of(states, tenant):
    async with states.use(tenant) as state:
        return state


class MappingDirectory(TenantDirectory):
    """A test directory: explicit tenant -> database names, refusing everything else."""

    def __init__(self, mapping: dict[str, str]) -> None:
        self.mapping = mapping

    def database_for(self, tenant: str) -> str:
        try:
            return self.mapping[tenant]
        except KeyError:
            msg = "tenant not served"
            raise UnknownTenant(msg) from None

    def databases(self) -> list[str]:
        return sorted(set(self.mapping.values()))


def graph_factory(checkpointer):
    return ("graph", checkpointer)


def memory_states(directory: MappingDirectory) -> TenantStates:
    return TenantStates(directory, None, graph_factory)


async def test_each_tenant_gets_its_own_store():
    states = memory_states(MappingDirectory({"a": "db_a", "b": "db_b"}))
    try:
        assert await (await state_of(states, "a")).store.create("r_1", "42") is not None
        assert (await (await state_of(states, "a")).store.get("r_1")).user_ref == "42"
        assert await (await state_of(states, "b")).store.get("r_1") is None
    finally:
        await states.aclose()


async def test_unknown_tenant_raises():
    states = memory_states(MappingDirectory({"a": "db_a"}))
    try:
        with pytest.raises(UnknownTenant):
            await state_of(states, "zzz")
    finally:
        await states.aclose()


async def test_concurrent_open_creates_one_state():
    states = memory_states(MappingDirectory({"a": "db_a"}))
    try:
        results = await asyncio.gather(*(state_of(states, "a") for _ in range(20)))
        assert all(state is results[0] for state in results)
        assert isinstance(results[0], TenantState) and results[0].graph[0] == "graph"
    finally:
        await states.aclose()


async def test_each_yields_every_database():
    states = memory_states(MappingDirectory({"a": "db_a", "b": "db_b"}))
    try:
        assert [state.database async for state in states.each()] == ["db_a", "db_b"]
    finally:
        await states.aclose()


async def test_a_memory_state_is_kept_for_the_process():
    states = memory_states(MappingDirectory({"a": "db_a"}))
    try:
        first = await state_of(states, "a")
        await states.close_idle()
        assert await state_of(states, "a") is first
    finally:
        await states.aclose()


class FakePool:
    def __init__(self) -> None:
        self.closed = False

    async def close(self) -> None:
        self.closed = True


class Pooled(TenantStates):
    """Memory states behind fake pools: the pool bookkeeping without a database."""

    def __init__(self, directory: MappingDirectory, **options) -> None:
        super().__init__(directory, "postgresql://unused", graph_factory, **options)
        self.pools: dict[str, FakePool] = {}

    async def _build(self, database):
        pool = self.pools[database] = FakePool()
        return self._memory_state(database), pool


async def test_a_sweep_does_not_keep_an_unused_pool_open():
    states = Pooled(MappingDirectory({"a": "db_a"}), idle_seconds=0.05)
    try:
        await state_of(states, "a")
        await asyncio.sleep(0.1)
        assert [state.database async for state in states.each()] == ["db_a"]
        await states.close_idle()
        assert states.pools["db_a"].closed is True  # idle time counts from the request, not from the sweep
    finally:
        await states.aclose()


async def test_a_sweep_closes_what_it_opened_but_not_a_pool_a_request_used_meanwhile():
    states = Pooled(MappingDirectory({"a": "db_a", "b": "db_b"}))
    try:
        async for state in states.each():
            if state.database == "db_a":
                await state_of(states, "a")
        assert states.pools["db_a"].closed is False and states.pools["db_b"].closed is True
    finally:
        await states.aclose()


async def test_the_bound_refuses_one_more_pool_while_every_pool_is_in_use():
    states = Pooled(MappingDirectory({"a": "db_a", "b": "db_b"}), max_open=1, pool_wait_seconds=0.05)
    try:
        async with states.use("a"):
            with pytest.raises(TenantStateUnavailable) as raised:
                await state_of(states, "b")
            assert str(raised.value) == "ai_state_unavailable"
            assert list(states.pools) == ["db_a"] and states.pools["db_a"].closed is False
        assert (await state_of(states, "b")).database == "db_b"  # the freed pool makes room
        assert states.pools["db_a"].closed is True
    finally:
        await states.aclose()


async def test_the_bound_waits_for_a_pool_to_be_freed():
    states = Pooled(MappingDirectory({"a": "db_a", "b": "db_b"}), max_open=1, pool_wait_seconds=30)
    try:
        async with states.use("a"):
            waiting = asyncio.create_task(state_of(states, "b"))
            await asyncio.sleep(0.05)
            assert not waiting.done() and "db_b" not in states.pools
        assert (await asyncio.wait_for(waiting, 5)).database == "db_b"
        assert states.pools["db_a"].closed is True and states.pools["db_b"].closed is False
    finally:
        await states.aclose()


def test_the_worst_case_connection_count_is_the_bound_times_the_pool_size():
    assert MAX_STATE_CONNECTIONS == MAX_OPEN_POOLS * POOL_MAX_SIZE == 160
    states = memory_states(MappingDirectory({}))
    assert (states.max_open, states.pool_max_size) == (MAX_OPEN_POOLS, POOL_MAX_SIZE)


def database_url() -> str:
    return os.environ["AI_TEST_DATABASE_URL"]


def tenant_conninfo(database: str) -> str:
    return make_conninfo(database_url(), dbname=database, options="-c search_path=liwan_ai")


async def execute(database: str | None, statement) -> None:
    conninfo = database_url() if database is None else make_conninfo(database_url(), dbname=database)
    async with await psycopg.AsyncConnection.connect(conninfo, autocommit=True) as conn:
        await conn.execute(statement)


class ScratchDatabase:
    """A throwaway database ``ai_t_<hex>`` with schema ``liwan_ai``, dropped with all its connections afterwards."""

    def __init__(self) -> None:
        self.name = "ai_t_" + uuid4().hex[:12]

    async def create(self) -> str:
        assert DATABASE_NAME.fullmatch(self.name)
        await execute(None, sql.SQL("CREATE DATABASE {}").format(sql.Identifier(self.name)))
        await execute(self.name, "CREATE SCHEMA liwan_ai")
        await execute(self.name, "CREATE EXTENSION vector WITH SCHEMA liwan_ai")  # the operator script's superuser step
        return tenant_conninfo(self.name)

    async def drop(self) -> None:
        await execute(None, sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(self.name)))


@requires_postgres
async def test_uninitialized_tenant_is_503():
    uninitialized, initialized = ScratchDatabase(), ScratchDatabase()
    await uninitialized.create()
    await initialized.create()
    await initialize_tenant(tenant_conninfo(initialized.name))
    states = TenantStates(
        MappingDirectory({"a": uninitialized.name, "b": initialized.name}), database_url(), graph_factory,
    )
    try:
        with pytest.raises(StateCompatibilityError, match="ai_state_uninitialized"):
            await state_of(states, "a")
        working = await state_of(states, "b")
        assert await working.store.create("r_1", "42") is not None
        assert (await working.store.get("r_1")).user_ref == "42"
        # The refused tenant cached nothing; a sweep skips it and keeps serving the initialized one.
        assert [state.database async for state in states.each()] == [initialized.name]
        assert await (await state_of(states, "b")).store.get("r_1") is not None
    finally:
        await states.aclose()
        await uninitialized.drop()
        await initialized.drop()


@requires_postgres
async def test_lru_closes_oldest_pool():
    first, second = ScratchDatabase(), ScratchDatabase()
    await first.create()
    await second.create()
    await initialize_tenant(tenant_conninfo(first.name))
    await initialize_tenant(tenant_conninfo(second.name))
    states = TenantStates(
        MappingDirectory({"a": first.name, "b": second.name}), database_url(), graph_factory, max_open=1,
    )
    try:
        first_state = await state_of(states, "a")
        assert first_state.store.pool.closed is False
        second_state = await state_of(states, "b")
        assert second_state.store.pool.closed is False
        assert first_state.store.pool.closed is True  # the least recently used pool made room for the new one
        reopened = await state_of(states, "a")
        assert reopened is not first_state and reopened.store.pool.closed is False
        assert await reopened.store.create("r_1", "42") is not None
    finally:
        await states.aclose()
        await first.drop()
        await second.drop()


@requires_postgres
async def test_close_idle_closes_a_pool_unused_for_the_idle_window():
    scratch = ScratchDatabase()
    await scratch.create()
    await initialize_tenant(tenant_conninfo(scratch.name))
    states = TenantStates(MappingDirectory({"a": scratch.name}), database_url(), graph_factory, idle_seconds=0)
    try:
        state = await state_of(states, "a")
        await asyncio.sleep(0.01)
        await states.close_idle()
        assert state.store.pool.closed is True
    finally:
        await states.aclose()
        await scratch.drop()


@requires_postgres
async def test_a_pool_in_use_is_neither_idle_closed_nor_evicted_and_holds_the_bound():
    first, second = ScratchDatabase(), ScratchDatabase()
    await first.create()
    await second.create()
    await initialize_tenant(tenant_conninfo(first.name))
    await initialize_tenant(tenant_conninfo(second.name))
    states = TenantStates(
        MappingDirectory({"a": first.name, "b": second.name}), database_url(), graph_factory, max_open=1, idle_seconds=0,
        pool_wait_seconds=0.05,
    )
    try:
        async with states.use("a") as busy:
            await asyncio.sleep(0.01)
            await states.close_idle()
            with pytest.raises(TenantStateUnavailable, match="ai_state_unavailable"):
                await state_of(states, "b")  # refused rather than closing the busy pool or opening past max_open
            assert busy.store.pool.closed is False
            assert await busy.store.create("r_1", "42") is not None
        await asyncio.sleep(0.01)
        await states.close_idle()
        assert busy.store.pool.closed is True
    finally:
        await states.aclose()
        await first.drop()
        await second.drop()


async def test_each_stops_at_an_unreachable_database_unless_told_to_skip_it():
    class Unreachable(TenantStates):
        def _memory_state(self, database):
            if database == "db_a":
                raise ConnectionError("refused")
            return super()._memory_state(database)

    states = Unreachable(MappingDirectory({"a": "db_a", "b": "db_b"}), None, graph_factory)
    with pytest.raises(ConnectionError):
        [state async for state in states.each()]  # a release check must not count an unreachable tenant as idle
    skipped = []
    served = [state.database async for state in states.each(on_unavailable=lambda database, error: skipped.append(database))]
    assert served == ["db_b"] and skipped == ["db_a"]


@requires_postgres
async def test_an_unreachable_tenant_database_fails_fast_without_its_address():
    states = TenantStates(MappingDirectory({"a": "ai_missing_" + uuid4().hex[:12]}), database_url(), graph_factory)
    started = asyncio.get_running_loop().time()
    try:
        with pytest.raises(TenantStateUnavailable) as raised:
            await state_of(states, "a")
        assert asyncio.get_running_loop().time() - started < 10  # not the pool's 30 second retry window
        assert str(raised.value) == "ai_state_unavailable"
    finally:
        await states.aclose()


async def test_each_skips_only_uninitialized_state_never_an_incompatible_one():
    from liwan_ai_service.control import StateCompatibilityError

    class Mixed(TenantStates):
        def _memory_state(self, database):
            errors = {"db_a": "ai_state_uninitialized", "db_b": "ai_state_incompatible"}
            if database in errors:
                raise StateCompatibilityError(errors[database])
            return super()._memory_state(database)

    directory = MappingDirectory({"a": "db_a", "b": "db_b", "c": "db_c"})
    with pytest.raises(StateCompatibilityError, match="ai_state_incompatible"):
        [state async for state in Mixed(directory, None, graph_factory).each()]
    reported = []
    served = [state.database async for state in Mixed(directory, None, graph_factory).each(
        on_unavailable=lambda database, error: reported.append(database))]
    assert served == ["db_c"] and reported == ["db_b"]  # db_a has nothing yet, so it is skipped silently


async def test_a_demo_opens_its_own_state_and_no_sweep_ever_visits_it(tmp_path):
    states = Pooled(demo_directory(tmp_path, [demo_target()]))
    try:
        async with states.use(f"demo_{DEMO_ID}") as demo:
            assert demo.database == f"liwan_demo_{DEMO_ID}"
            # A demo in use stays out of cleanup, key rotation, the knowledge tick and the egress sync, which all walk `each`.
            assert [state.database async for state in states.each()] == ["acme_db"]
        assert states.pools[demo.database].closed is False
        states.idle_seconds = -1
        await states.close_idle()
        assert states.pools[demo.database].closed is True
    finally:
        await states.aclose()
