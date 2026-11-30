import asyncio
import contextlib
import json
import logging
from dataclasses import replace
from datetime import timedelta

import httpx
import pytest
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.memory import InMemorySaver

from liwan_ai_service import service
from liwan_ai_service.contracts import RunRequest
from liwan_ai_service.control import StateCompatibilityError
from liwan_ai_service.graph import request_state, run_config
from liwan_ai_service.settings import Settings
from liwan_ai_service.store import EXECUTING, MemoryRunStore
from liwan_ai_service.tenancy import UnknownTenant
from liwan_ai_service.tenant_state import TenantStateUnavailable
from tests.fakes import (
    PLATFORM_POLICY,
    BoundGraph,
    FailingChatModel,
    RenamingChatModel,
    ScriptedChatModel,
    SeededStates,
    SlowChatModel,
    SlowTitleChatModel,
    ai_blocks,
    ai_text,
    ai_tool_call,
    make_memory_app,
    new_id,
)
from tests.platform_file import platform_env
from tests.test_contracts import DRAFT_TOOL, PMO_AGENT, READ_TOOL

HEADERS = {"X-Liwan-Tenant": "t1", "X-Liwan-User": "42"}
BODY = {
    "tenant": "t1", "turn_id": 7, "user_ref": "42", "locale": "ar", "message": "وش مهامي؟", "context": {"page": "project", "id": 1},
    "tools": [READ_TOOL, DRAFT_TOOL], "agents": [PMO_AGENT], "limits": {"max_steps": 6, "max_tool_calls": 2, "timeout_seconds": 60}, "policy": PLATFORM_POLICY,
}


def fresh(body=BODY):
    """``body`` as the request that starts a new run: each call carries its own run id."""
    return {**body, "new_run_id": new_id()}


def parse_sse(text: str):
    events = []
    for block in text.strip().split("\n\n"):
        name = data = None
        for line in block.splitlines():
            if line.startswith("event: "):
                name = line[7:]
            elif line.startswith("data: "):
                data = json.loads(line[6:])
        events.append((name, data))
    return events


@pytest.fixture
def client_factory():
    def make(responses):
        settings = Settings.from_env({**platform_env(), "AI_ALLOW_MEMORY_STATE": "true", "AI_DEV_INSECURE": "true"})
        app = make_memory_app(ScriptedChatModel(responses), settings)
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://ai")
    return make


async def test_run_streams_a_tool_request_then_resumes_to_an_answer(client_factory):
    async with client_factory([ai_tool_call("pmo__list_my_tasks", {"limit": 5}, "c_1"), ai_text("عندك مهمة: تقرير")]) as client:
        response = await client.post("/v1/runs", json=fresh(), headers=HEADERS)
        assert response.status_code == 200 and response.headers["content-type"].startswith("text/event-stream")
        events = parse_sse(response.text)
        assert events[0][0] == "run" and events[0][1]["run_id"].startswith("r_")
        run_id = events[0][1]["run_id"]
        names = [name for name, _ in events]
        assert names[-2:] == ["tool_request", "done"]
        assert events[-1][1] == {"status": "waiting_tool"}
        assert events[-2][1]["call_id"] == "c_1" and events[-2][1]["kind"] == "read"

        status = (await client.get(f"/v1/runs/{run_id}", headers=HEADERS)).json()
        assert status["status"] == "waiting_tool" and status["pending"]["tool"] == "pmo.list_my_tasks"
        assert status["messages"][0] == {"role": "user", "content": "وش مهامي؟"}

        resumed = await client.post(f"/v1/runs/{run_id}/resume", json={"call_id": "c_1", "policy": PLATFORM_POLICY, "result": {"ok": True, "data": {"items": [{"id": 5, "name": "تقرير"}], "total": 1}}}, headers=HEADERS)
        events = parse_sse(resumed.text)
        names = [name for name, _ in events]
        assert "token" in names and names[-4:] == ["answer", "model_call", "model_usage", "done"]
        answer = dict(events)["answer"]
        assert answer["text"] == "عندك مهمة: تقرير" and answer["records"] == [{"type": "task", "id": 5, "label": "تقرير"}]
        assert events[-1][1] == {"status": "done"}
        assert (await client.get(f"/v1/runs/{run_id}", headers=HEADERS)).json()["status"] == "done"


async def test_the_answer_lists_only_the_returned_records_it_names(client_factory):
    rows = {"ok": True, "data": {"items": [{"id": 5, "name": "تقرير"}, {"id": 6, "name": "ميزانية"}], "total": 2}}
    async with client_factory([ai_tool_call("pmo__list_my_tasks", {"limit": 5}, "c_1"), ai_text("المتأخرة هي **تقرير** فقط")]) as client:
        run_id = parse_sse((await client.post("/v1/runs", json=fresh(), headers=HEADERS)).text)[0][1]["run_id"]
        events = parse_sse((await client.post(f"/v1/runs/{run_id}/resume", json={"policy": PLATFORM_POLICY, "call_id": "c_1", "result": rows}, headers=HEADERS)).text)
        assert dict(events)["answer"]["records"] == [{"type": "task", "id": 5, "label": "تقرير"}]


async def test_write_and_draft_requests_wait_for_the_user(client_factory):
    async with client_factory([ai_tool_call("pmo__draft_project", {"name": "بوابة"}, "c_1"), ai_text("ألغيت")]) as client:
        events = parse_sse((await client.post("/v1/runs", json=fresh(), headers=HEADERS)).text)
        assert events[-1][1] == {"status": "waiting_user"}
        run_id = events[0][1]["run_id"]
        resumed = parse_sse((await client.post(f"/v1/runs/{run_id}/resume", json={"policy": PLATFORM_POLICY, "call_id": "c_1", "result": {"ok": False, "decision": "rejected"}}, headers=HEADERS)).text)
        assert resumed[-1][1] == {"status": "done"}


async def test_resume_with_a_wrong_call_id_is_409_and_changes_nothing(client_factory):
    async with client_factory([ai_tool_call("pmo__list_my_tasks", {}, "c_1"), ai_text("x")]) as client:
        run_id = parse_sse((await client.post("/v1/runs", json=fresh(), headers=HEADERS)).text)[0][1]["run_id"]
        response = await client.post(f"/v1/runs/{run_id}/resume", json={"policy": PLATFORM_POLICY, "call_id": "c_other", "result": {"ok": True, "data": {}}}, headers=HEADERS)
        assert response.status_code == 409
        assert (await client.get(f"/v1/runs/{run_id}", headers=HEADERS)).json()["pending"]["call_id"] == "c_1"


async def test_the_status_names_the_company_the_latest_message_was_admitted_in(client_factory):
    # A resume continues the checkpoint in this company: the web server refuses it from a session in another one.
    async with client_factory([ai_tool_call("pmo__list_my_tasks", {}, "c_1"), ai_text("x"), ai_tool_call("pmo__list_my_tasks", {}, "c_2")]) as client:
        run_id = parse_sse((await client.post("/v1/runs", json={**fresh(), "company": "1"}, headers=HEADERS)).text)[0][1]["run_id"]
        assert (await client.get(f"/v1/runs/{run_id}", headers=HEADERS)).json()["company"] == "1"
        await client.post(f"/v1/runs/{run_id}/resume", json={"policy": PLATFORM_POLICY, "call_id": "c_1", "result": {"ok": True, "data": {}}}, headers=HEADERS)
        continued = {**BODY, "company": "2", "run_id": run_id}
        assert parse_sse((await client.post("/v1/runs", json=continued, headers=HEADERS)).text)[-1][1] == {"status": "waiting_tool"}
        assert (await client.get(f"/v1/runs/{run_id}", headers=HEADERS)).json()["company"] == "2"


async def test_every_model_call_names_the_turn_of_its_message_and_a_resume_continues_it():
    # The turn is the Odoo start row of a message: the run keeps it, a resume reports its calls under it, and only the next
    # message starts another. Odoo bills each receipt against the turn it names, never against the latest start row.
    model = ScriptedChatModel([ai_tool_call("pmo__list_my_tasks", {}, "c_1"), ai_text("x"), ai_text("y")], title_responses=[ai_text("مهامي")])
    async with make_client(model) as client:
        started = parse_sse((await client.post("/v1/runs", json=fresh(), headers=HEADERS)).text)
        run_id = started[0][1]["run_id"]
        resumed = parse_sse((await client.post(f"/v1/runs/{run_id}/resume", json=RESUME_C1, headers=HEADERS)).text)
        continued = parse_sse((await client.post("/v1/runs", json={**BODY, "turn_id": 9, "run_id": run_id}, headers=HEADERS)).text)
    turns = [[data["turn_id"] for name, data in events if name == "model_call"] for events in (started, resumed, continued)]
    assert turns == [[7], [7, 7], [9]]  # the plan call; the plan and title calls of the resume; the next message's plan call


async def test_a_resume_of_a_checkpoint_without_a_turn_is_refused_and_calls_no_model():
    # A run checkpointed before the turn was kept has none to report its calls against: Odoo would refuse every receipt,
    # leaving platform calls unbilled. The caller continues with a new message, which starts a turn.
    checkpointer, store = InMemorySaver(), MemoryRunStore()
    model = ScriptedChatModel([ai_text("لن يصل")])
    app = make_memory_app(model, SETTINGS, store=store, checkpointer=checkpointer)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://ai") as client:
        record = await store.create(new_id(), "42")
        graph = BoundGraph(model, checkpointer)
        legacy = {key: value for key, value in request_state(RunRequest.model_validate(fresh())).items() if key != "turn"}
        thread = run_config(record.run_id, 6)
        await graph.aupdate_state(thread, {**legacy, "messages": [HumanMessage("وش مهامي؟"), ai_tool_call("pmo__list_my_tasks", {}, "c_1")]}, as_node="plan")
        await graph.ainvoke(None, thread)
        await store.finish(record.run_id, "waiting_tool", record.lease, "c_1")
        refused = await client.post(f"/v1/runs/{record.run_id}/resume", json=RESUME_C1, headers=HEADERS)
        assert refused.status_code == 409, refused.text
        status = (await client.get(f"/v1/runs/{record.run_id}", headers=HEADERS)).json()
    assert status["status"] == "waiting_tool" and status["pending"]["call_id"] == "c_1" and model.calls == []


async def test_another_user_cannot_see_or_resume_the_run(client_factory):
    other_user = {"X-Liwan-Tenant": "t1", "X-Liwan-User": "7"}  # another tenant is another database: the run is simply absent
    async with client_factory([ai_tool_call("pmo__list_my_tasks", {}, "c_1")]) as client:
        run_id = parse_sse((await client.post("/v1/runs", json=fresh(), headers=HEADERS)).text)[0][1]["run_id"]
        assert (await client.get(f"/v1/runs/{run_id}", headers=other_user)).status_code == 404
        assert (await client.post(f"/v1/runs/{run_id}/resume", json={"policy": PLATFORM_POLICY, "call_id": "c_1", "result": {"ok": True, "data": {}}}, headers=other_user)).status_code == 404


async def start(client, message, headers=HEADERS):
    body = fresh({**BODY, "message": message, "tenant": headers["X-Liwan-Tenant"], "user_ref": headers["X-Liwan-User"]})
    return parse_sse((await client.post("/v1/runs", json=body, headers=headers)).text)[0][1]["run_id"]


async def test_the_run_list_is_the_callers_own_newest_first_with_a_title_set_once(client_factory):
    other_user = {"X-Liwan-Tenant": "t1", "X-Liwan-User": "7"}
    async with client_factory([ai_text("ا")] * 4) as client:
        older = await start(client, "  أول\n  رسالة  ")
        newer = await start(client, "ثاني " * 30)
        await start(client, "لمستخدم آخر", other_user)
        await client.post("/v1/runs", json={**BODY, "message": "رد لاحق", "run_id": older}, headers=HEADERS)  # continuing touches it, never retitles it
        listed = (await client.get("/v1/runs", headers=HEADERS)).json()
        assert listed["total"] == 2 and [item["run_id"] for item in listed["items"]] == [older, newer]
        assert listed["items"][0]["title"] == "أول رسالة" and listed["items"][1]["title"].endswith("…") and len(listed["items"][1]["title"]) <= 60
        assert set(listed["items"][0]) == {"run_id", "title", "status", "updated_at", "archived"} and listed["items"][0]["archived"] is False
        assert (await client.get("/v1/runs", headers=other_user)).json()["total"] == 1
        assert (await client.get(f"/v1/runs/{newer}", headers=HEADERS)).json()["run_id"] == newer  # the list route does not shadow the item route


async def test_the_run_list_needs_the_owner_headers(client_factory):
    async with client_factory([]) as client:
        assert (await client.get("/v1/runs")).status_code == 422


async def test_a_stale_executing_run_is_listed_as_failed():
    store = MemoryRunStore()
    async with make_client(ScriptedChatModel([]), store) as client:
        record = await store.create(new_id(), "42", "كتابة")
        record.status = EXECUTING
        record.updated_at -= timedelta(seconds=service.STALE_AFTER_SECONDS + 1)
        assert (await client.get("/v1/runs", headers=HEADERS)).json()["items"][0]["status"] == "failed"


async def test_headers_must_match_the_body(client_factory):
    async with client_factory([ai_text("x")]) as client:
        response = await client.post("/v1/runs", json=fresh(), headers={"X-Liwan-Tenant": "t9", "X-Liwan-User": "42"})
        assert response.status_code == 422
        response = await client.post("/v1/runs", json=fresh())
        assert response.status_code == 422


async def test_limit_reached_is_an_event_and_a_status(client_factory):
    responses = [ai_tool_call("pmo__list_my_tasks", {}, f"c_{i}") for i in range(1, 4)]
    async with client_factory(responses) as client:
        run_id = parse_sse((await client.post("/v1/runs", json=fresh(), headers=HEADERS)).text)[0][1]["run_id"]
        for call in ("c_1", "c_2"):
            events = parse_sse((await client.post(f"/v1/runs/{run_id}/resume", json={"policy": PLATFORM_POLICY, "call_id": call, "result": {"ok": True, "data": {"items": [], "total": 0}}}, headers=HEADERS)).text)
        assert ("limit_reached", {"limit": "max_tool_calls"}) in events
        assert events[-1][1] == {"status": "limit_reached"}


async def test_provider_failure_streams_an_error_and_the_run_can_be_reused(client_factory):
    class Exploding(ScriptedChatModel):
        def _next(self, messages):
            if self.responses and self.responses[0].content == "boom":
                self.responses.pop(0)
                raise ConnectionError("provider down")
            return super()._next(messages)

    settings = Settings.from_env({**platform_env(), "AI_ALLOW_MEMORY_STATE": "true", "AI_DEV_INSECURE": "true"})
    model = Exploding(responses=[ai_text("boom"), ai_text("رجعت")])
    app = make_memory_app(model, settings)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://ai") as client:
        events = parse_sse((await client.post("/v1/runs", json=fresh(), headers=HEADERS)).text)
        run_id = events[0][1]["run_id"]
        assert ("error", {"code": "provider_unavailable", "message": "The AI provider is unavailable: ConnectionError"}) in events
        assert events[-1][1] == {"status": "failed"}
        again = parse_sse((await client.post("/v1/runs", json={**BODY, "run_id": run_id}, headers=HEADERS)).text)
        assert again[0][1]["run_id"] == run_id and again[-1][1] == {"status": "done"}


async def test_healthz(client_factory):
    async with client_factory([]) as client:
        assert (await client.get("/healthz")).json() == {"ok": True}


SETTINGS = Settings.from_env({**platform_env(), "AI_ALLOW_MEMORY_STATE": "true", "AI_DEV_INSECURE": "true"})
LEAKY = "sk-secret postgresql://u:pw@h/db"
RESUME_C1 = {"call_id": "c_1", "policy": PLATFORM_POLICY, "result": {"ok": True, "data": {"items": [], "total": 0}}}


def make_client(model, store=None, *, states=None):
    app = make_memory_app(model, SETTINGS, store=store, states=states)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://ai")


async def test_block_list_content_streams_tokens_and_answers_with_a_string():
    # langchain_anthropic returns content as blocks once tools are bound.
    plan = AIMessage(content=[{"type": "text", "text": "سأقرأ"}, {"type": "tool_use", "id": "c_1", "name": "pmo__list_my_tasks", "input": {}}],
                     tool_calls=[{"name": "pmo__list_my_tasks", "args": {}, "id": "c_1", "type": "tool_call"}])
    async with make_client(ScriptedChatModel([plan, ai_blocks("عندك ", "مهمة")])) as client:
        events = parse_sse((await client.post("/v1/runs", json=fresh(), headers=HEADERS)).text)
        run_id = events[0][1]["run_id"]
        assert events[-1][1] == {"status": "waiting_tool"}
        events = parse_sse((await client.post(f"/v1/runs/{run_id}/resume", json=RESUME_C1, headers=HEADERS)).text)
        tokens = [data["text"] for name, data in events if name == "token"]
        assert tokens == ["عندك ", "مهمة"] and all(isinstance(text, str) for text in tokens)
        assert dict(events)["answer"]["text"] == "عندك مهمة"
        messages = (await client.get(f"/v1/runs/{run_id}", headers=HEADERS)).json()["messages"]
        assert messages[-1] == {"role": "assistant", "content": "عندك مهمة"}


async def test_a_dropped_client_never_leaves_the_run_running():
    started, store = asyncio.Event(), MemoryRunStore()
    async with make_client(SlowChatModel([], started=started), store) as client:
        task = asyncio.create_task(client.post("/v1/runs", json=fresh(), headers=HEADERS))
        await asyncio.wait_for(started.wait(), 5)
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        [record] = store.records.values()
        for _ in range(100):
            if record.status != "running":
                break
            await asyncio.sleep(0.02)
        assert record.status == "failed"


async def test_a_dropped_client_after_the_tool_request_keeps_the_run_resumable():
    store = MemoryRunStore()
    async with make_client(ScriptedChatModel([ai_tool_call("pmo__list_my_tasks", {}, "c_1"), ai_text("x")]), store) as client:
        events = parse_sse((await client.post("/v1/runs", json=fresh(), headers=HEADERS)).text)
        assert events[-1][1] == {"status": "waiting_tool"}
        assert store.records[events[0][1]["run_id"]].status == "waiting_tool"


async def test_two_concurrent_resumes_of_one_call_run_the_model_once():
    model = ScriptedChatModel([ai_tool_call("pmo__list_my_tasks", {}, "c_1"), ai_text("تم")])
    async with make_client(model) as client:
        run_id = parse_sse((await client.post("/v1/runs", json=fresh(), headers=HEADERS)).text)[0][1]["run_id"]
        before = len(model.calls)
        first, second = await asyncio.gather(*(client.post(f"/v1/runs/{run_id}/resume", json=RESUME_C1, headers=HEADERS) for _ in range(2)))
        assert sorted([first.status_code, second.status_code]) == [200, 409]
        assert len(model.calls) == before + 1


async def test_two_concurrent_continuations_of_a_finished_run_start_one_turn(monkeypatch):
    model = ScriptedChatModel([ai_text("أول"), ai_text("ثاني"), ai_text("ثالث")])
    store = MemoryRunStore()
    async with make_client(model, store) as client:
        run_id = parse_sse((await client.post("/v1/runs", json=fresh(), headers=HEADERS)).text)[0][1]["run_id"]
        before = len(model.calls)
        again = {**BODY, "run_id": run_id, "message": "وبعدين؟"}
        acquired, release = asyncio.Event(), asyncio.Event()
        acquire = store.acquire

        async def hold_first_lease(*args, **kwargs):
            lease = await acquire(*args, **kwargs)
            # Keep the first continuation running until the second attempts to acquire its lease.
            if lease is not None and not acquired.is_set():
                acquired.set()
                await release.wait()
            return lease

        monkeypatch.setattr(store, "acquire", hold_first_lease)
        first = asyncio.create_task(client.post("/v1/runs", json=again, headers=HEADERS))
        try:
            await asyncio.wait_for(acquired.wait(), 5)
            second = await asyncio.wait_for(client.post("/v1/runs", json=again, headers=HEADERS), 5)
        finally:
            release.set()
            first_response = await asyncio.wait_for(first, 5)
        assert (first_response.status_code, second.status_code) == (200, 409)
        assert len(model.calls) == before + 1


async def test_continuing_a_waiting_run_is_409():
    async with make_client(ScriptedChatModel([ai_tool_call("pmo__list_my_tasks", {}, "c_1")])) as client:
        run_id = parse_sse((await client.post("/v1/runs", json=fresh(), headers=HEADERS)).text)[0][1]["run_id"]
        assert (await client.post("/v1/runs", json={**BODY, "run_id": run_id}, headers=HEADERS)).status_code == 409


async def test_a_run_continues_cleanly_after_the_tool_limit_stopped_it():
    responses = [ai_tool_call("pmo__list_my_tasks", {}, f"c_{i}") for i in range(1, 4)] + [ai_text("من جديد")]
    model = ScriptedChatModel(responses)
    async with make_client(model) as client:
        run_id = parse_sse((await client.post("/v1/runs", json=fresh(), headers=HEADERS)).text)[0][1]["run_id"]
        for call in ("c_1", "c_2"):
            events = parse_sse((await client.post(f"/v1/runs/{run_id}/resume", json={"policy": PLATFORM_POLICY, "call_id": call, "result": {"ok": True, "data": {}}}, headers=HEADERS)).text)
        assert events[-1][1] == {"status": "limit_reached"}
        events = parse_sse((await client.post("/v1/runs", json={**BODY, "run_id": run_id, "message": "كمّل"}, headers=HEADERS)).text)
        assert events[-1][1] == {"status": "done"}
        sent = model.calls[-1]
        answered = {m.tool_call_id for m in sent if m.type == "tool"}
        asked = {call["id"] for m in sent if isinstance(m, AIMessage) for call in m.tool_calls}
        assert asked == {"c_1", "c_2", "c_3"} and asked <= answered


async def test_a_continued_run_takes_the_new_tools_locale_and_context():
    model = ScriptedChatModel([ai_text("أول"), ai_text("second")])
    async with make_client(model) as client:
        run_id = parse_sse((await client.post("/v1/runs", json=fresh(), headers=HEADERS)).text)[0][1]["run_id"]
        new = {**BODY, "run_id": run_id, "locale": "en", "message": "and now?", "tools": [DRAFT_TOOL], "context": {"page": "task", "id": 9}}
        await client.post("/v1/runs", json=new, headers=HEADERS)
        system = [m for m in model.calls[-1] if m.type == "system"]
        assert len(system) == 1
        text = system[0].content
        assert "briefly in English" in text and "pmo__draft_project" in text and "pmo__list_my_tasks" not in text and "task 9" in text
        assert [tool["function"]["name"] for tool in model.bound_tools] == ["pmo__draft_project", "liwan_remember"]


async def test_error_events_carry_a_fixed_message_and_the_class_never_the_exception_text(caplog):
    caplog.set_level(logging.INFO)
    async with make_client(FailingChatModel([], error=ConnectionError(LEAKY))) as client:
        events = parse_sse((await client.post("/v1/runs", json=fresh(), headers=HEADERS)).text)
    [error] = [data for name, data in events if name == "error"]
    assert error == {"code": "provider_unavailable", "message": "The AI provider is unavailable: ConnectionError"}
    for secret in ("sk-secret", "u:pw@h", "postgresql://"):
        assert secret not in json.dumps(events) and secret not in caplog.text
    assert "ConnectionError" in caplog.text  # the detail is logged server-side, redacted


async def test_a_non_provider_failure_is_internal():
    async with make_client(FailingChatModel([], error=KeyError(LEAKY))) as client:
        events = parse_sse((await client.post("/v1/runs", json=fresh(), headers=HEADERS)).text)
    assert ("error", {"code": "internal", "message": "The AI service hit an internal error: KeyError"}) in events


async def test_a_provider_timeout_is_a_failure_not_the_run_timeout():
    async with make_client(FailingChatModel([], error=TimeoutError("read timeout"))) as client:
        events = parse_sse((await client.post("/v1/runs", json=fresh(), headers=HEADERS)).text)
    assert [name for name, _ in events if name == "limit_reached"] == []
    assert events[-1][1] == {"status": "failed"} and events[-2][1]["code"] == "provider_unavailable"


async def test_the_run_timeout_is_a_limit_not_an_error(monkeypatch):
    real_timeout = asyncio.timeout
    monkeypatch.setattr(service.asyncio, "timeout", lambda _seconds: real_timeout(0.05))
    async with make_client(SlowChatModel([])) as client:
        events = parse_sse((await client.post("/v1/runs", json=fresh(), headers=HEADERS)).text)
    assert ("limit_reached", {"limit": "timeout"}) in events and events[-1][1] == {"status": "limit_reached"}


async def listed_titles(client, archived=False):
    return [item["title"] for item in (await client.get("/v1/runs", params={"archived": archived}, headers=HEADERS)).json()["items"]]


async def test_the_first_answer_names_the_conversation_before_the_stream_ends():
    model = ScriptedChatModel([ai_text("عندك مهمة واحدة")], title_responses=[ai_text("«مهامي المفتوحة».")])
    async with make_client(model) as client:
        events = parse_sse((await client.post("/v1/runs", json=fresh(), headers=HEADERS)).text)
        assert [name for name, _ in events][-4:] == ["answer", "model_call", "model_usage", "done"] and events[-1][1] == {"status": "done"}
        assert await listed_titles(client) == ["مهامي المفتوحة"]  # already there when the page refetches after the stream
        run_id = events[0][1]["run_id"]
        thread = (await client.get(f"/v1/runs/{run_id}", headers=HEADERS)).json()["messages"]
        assert [m["role"] for m in thread] == ["user", "assistant"]  # the title exchange is not part of the conversation
        assert len(model.calls) == 1 and len(model.title_calls) == 1
        prompt = model.title_calls[0][1].content
        assert "وش مهامي؟" in prompt and "عندك مهمة واحدة" in prompt


async def test_a_run_that_answers_after_a_tool_result_is_named_once_from_its_first_exchange():
    model = ScriptedChatModel([ai_tool_call("pmo__list_my_tasks", {}, "c_1"), ai_text("تم")], title_responses=[ai_text("مهامي")])
    async with make_client(model) as client:
        run_id = parse_sse((await client.post("/v1/runs", json=fresh(), headers=HEADERS)).text)[0][1]["run_id"]
        assert model.title_calls == [] and await listed_titles(client) == ["وش مهامي؟"]  # no answer yet: the provisional title stays
        await client.post(f"/v1/runs/{run_id}/resume", json={"policy": PLATFORM_POLICY, "call_id": "c_1", "result": {"ok": True, "data": {}}}, headers=HEADERS)
        assert await listed_titles(client) == ["مهامي"] and len(model.title_calls) == 1


async def test_a_later_turn_never_renames_the_conversation():
    model = ScriptedChatModel([ai_text("أول"), ai_text("ثان")], title_responses=[ai_text("عنوان أول"), ai_text("عنوان ثان")])
    async with make_client(model) as client:
        run_id = parse_sse((await client.post("/v1/runs", json=fresh(), headers=HEADERS)).text)[0][1]["run_id"]
        await client.post("/v1/runs", json={**BODY, "run_id": run_id, "message": "كمّل"}, headers=HEADERS)
        assert await listed_titles(client) == ["عنوان أول"] and len(model.title_calls) == 1


async def test_a_title_the_user_set_is_never_overwritten_not_even_while_the_title_is_written():
    store = MemoryRunStore()

    async def user_renames():
        record = next(iter(store.records.values()))
        await store.update_meta(record.run_id, title="عنواني")

    model = RenamingChatModel([ai_text("جواب")], title_responses=[ai_text("عنوان النموذج")], on_title=user_renames)
    async with make_client(model, store) as client:
        await client.post("/v1/runs", json=fresh(), headers=HEADERS)
        assert await listed_titles(client) == ["عنواني"]


async def test_a_title_that_takes_too_long_keeps_the_provisional_title_and_is_logged(monkeypatch, caplog):
    monkeypatch.setattr(service, "TITLE_TIMEOUT_SECONDS", 0.05)
    async with make_client(SlowTitleChatModel([ai_text("جواب")])) as client:
        events = parse_sse((await client.post("/v1/runs", json=fresh(), headers=HEADERS)).text)
        assert dict(events)["answer"]["text"] == "جواب" and events[-1][1] == {"status": "done"}
        assert await listed_titles(client) == ["وش مهامي؟"]
    assert "could not be titled: TimeoutError" in caplog.text


async def test_a_failing_title_call_keeps_the_provisional_title_and_is_logged_without_secrets(caplog):
    caplog.set_level(logging.WARNING)
    async with make_client(ScriptedChatModel([ai_text("جواب")])) as client:  # no title scripted: the title call raises
        events = parse_sse((await client.post("/v1/runs", json=fresh(), headers=HEADERS)).text)
        assert events[-1][1] == {"status": "done"} and await listed_titles(client) == ["وش مهامي؟"]
    assert "could not be titled: RuntimeError: title script exhausted" in caplog.text


@pytest.mark.parametrize("reply", ["  ...  ", "** **"])
async def test_an_unusable_title_reply_keeps_the_provisional_title_and_is_logged(reply, caplog):
    caplog.set_level(logging.WARNING)
    async with make_client(ScriptedChatModel([ai_text("جواب")], title_responses=[ai_text(reply)])) as client:
        await client.post("/v1/runs", json=fresh(), headers=HEADERS)
        assert await listed_titles(client) == ["وش مهامي؟"]
    assert "no usable title" in caplog.text


async def test_a_failed_or_limited_turn_is_not_titled():
    model = FailingChatModel([], error=RuntimeError("boom"), title_responses=[ai_text("لا")])
    async with make_client(model) as client:
        await client.post("/v1/runs", json=fresh(), headers=HEADERS)
        assert await listed_titles(client) == ["وش مهامي؟"] and model.title_calls == []


async def test_patch_renames_and_locks_the_title(client_factory):
    async with client_factory([ai_text("ا")]) as client:
        run_id = await start(client, "رسالة")
        response = await client.patch(f"/v1/runs/{run_id}", json={"title": "  مشروع البوابة  "}, headers=HEADERS)
        assert response.status_code == 200
        assert response.json() == {**response.json(), "run_id": run_id, "title": "مشروع البوابة", "archived": False, "status": "done"}
        assert await listed_titles(client) == ["مشروع البوابة"]


async def test_patch_archives_and_unarchives_without_touching_the_title(client_factory):
    async with client_factory([ai_text("ا"), ai_text("ب")]) as client:
        kept = await start(client, "باقية")
        gone = await start(client, "مؤرشفة")
        archived = await client.patch(f"/v1/runs/{gone}", json={"archived": True}, headers=HEADERS)
        assert archived.status_code == 200 and archived.json()["archived"] is True and archived.json()["title"] == "مؤرشفة"
        assert await listed_titles(client) == ["باقية"]
        assert await listed_titles(client, archived=True) == ["مؤرشفة"]
        listed = (await client.get("/v1/runs", params={"archived": "true"}, headers=HEADERS)).json()
        assert listed["total"] == 1 and listed["items"][0]["archived"] is True and listed["items"][0]["run_id"] == gone
        assert (await client.patch(f"/v1/runs/{gone}", json={"archived": False}, headers=HEADERS)).json()["archived"] is False
        assert sorted(await listed_titles(client)) == ["باقية", "مؤرشفة"] and await listed_titles(client, archived=True) == []
        assert (await client.get(f"/v1/runs/{kept}", headers=HEADERS)).status_code == 200


async def test_an_archived_conversation_still_opens_and_continues(client_factory):
    async with client_factory([ai_text("ا"), ai_text("ب")]) as client:
        run_id = await start(client, "رسالة")
        await client.patch(f"/v1/runs/{run_id}", json={"archived": True}, headers=HEADERS)
        assert (await client.get(f"/v1/runs/{run_id}", headers=HEADERS)).json()["status"] == "done"
        again = await client.post("/v1/runs", json={**BODY, "run_id": run_id, "message": "تابع"}, headers=HEADERS)
        assert parse_sse(again.text)[-1][1] == {"status": "done"}


async def test_archiving_a_waiting_run_changes_neither_its_status_nor_its_lease_nor_its_clock(client_factory):
    store = MemoryRunStore()
    model = ScriptedChatModel([ai_tool_call("pmo__draft_project", {"name": "بوابة"}, "c_1"), ai_text("ألغيت")])
    async with make_client(model, store) as client:
        run_id = parse_sse((await client.post("/v1/runs", json=fresh(), headers=HEADERS)).text)[0][1]["run_id"]
        record = store.records[run_id]
        before = (record.status, record.lease, record.updated_at, record.pending_call_id)
        assert before[0] == "waiting_user"
        response = await client.patch(f"/v1/runs/{run_id}", json={"archived": True}, headers=HEADERS)
        assert response.status_code == 200 and response.json()["status"] == "waiting_user"
        assert (record.status, record.lease, record.updated_at, record.pending_call_id) == before
        resumed = parse_sse((await client.post(f"/v1/runs/{run_id}/resume", json={"policy": PLATFORM_POLICY, "call_id": "c_1", "result": {"ok": False, "decision": "rejected"}}, headers=HEADERS)).text)
        assert resumed[-1][1] == {"status": "done"} and record.archived_at is not None


@pytest.mark.parametrize("body", [
    {}, {"title": None}, {"title": ""}, {"title": "   "}, {"title": "x" * 81}, {"title": "سطر\nثان"}, {"title": "a\x00b"},
    {"title": 5}, {"archived": "maybe"}, {"title": "ok", "extra": 1},
])
async def test_patch_rejects_an_invalid_body_and_changes_nothing(client_factory, body):
    async with client_factory([ai_text("ا")]) as client:
        run_id = await start(client, "رسالة")
        assert (await client.patch(f"/v1/runs/{run_id}", json=body, headers=HEADERS)).status_code == 422
        assert await listed_titles(client) == ["رسالة"]


async def test_patch_accepts_the_longest_title(client_factory):
    async with client_factory([ai_text("ا")]) as client:
        run_id = await start(client, "رسالة")
        assert (await client.patch(f"/v1/runs/{run_id}", json={"title": "x" * 80}, headers=HEADERS)).json()["title"] == "x" * 80


async def test_patch_is_for_the_owner_only(client_factory):
    async with client_factory([ai_text("ا")]) as client:
        run_id = await start(client, "رسالة")
        headers = {"X-Liwan-Tenant": "t1", "X-Liwan-User": "7"}  # another tenant cannot reach this database at all
        assert (await client.patch(f"/v1/runs/{run_id}", json={"title": "مخترق", "archived": True}, headers=headers)).status_code == 404
        assert (await client.patch("/v1/runs/r_missing", json={"title": "x"}, headers=HEADERS)).status_code == 404
        assert (await client.patch(f"/v1/runs/{run_id}", json={"title": "x"})).status_code == 422  # owner headers are required
        assert await listed_titles(client) == ["رسالة"] and await listed_titles(client, archived=True) == []


async def test_patch_does_not_shadow_the_other_run_routes(client_factory):
    async with client_factory([ai_tool_call("pmo__list_my_tasks", {}, "c_1"), ai_text("تم")]) as client:
        run_id = parse_sse((await client.post("/v1/runs", json=fresh(), headers=HEADERS)).text)[0][1]["run_id"]
        assert (await client.patch(f"/v1/runs/{run_id}", json={"title": "اسم"}, headers=HEADERS)).status_code == 200
        assert (await client.get(f"/v1/runs/{run_id}", headers=HEADERS)).json()["status"] == "waiting_tool"
        resumed = await client.post(f"/v1/runs/{run_id}/resume", json={"policy": PLATFORM_POLICY, "call_id": "c_1", "result": {"ok": True, "data": {}}}, headers=HEADERS)
        assert parse_sse(resumed.text)[-1][1] == {"status": "done"}
        assert (await client.patch(f"/v1/runs/{run_id}/resume", json={"title": "x"}, headers=HEADERS)).status_code == 405


async def test_patch_needs_the_service_token_when_one_is_set():
    settings = Settings.from_env({**platform_env(), "AI_ALLOW_MEMORY_STATE": "true", "AI_SERVICE_TOKEN": "s" * 32})
    app = make_memory_app(ScriptedChatModel([]), settings)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://ai") as client:
        assert (await client.patch("/v1/runs/r_x", json={"title": "x"}, headers=HEADERS)).status_code == 401


def owner_of(tenant, user_ref="1"):
    return {"X-Liwan-Tenant": tenant, "X-Liwan-User": user_ref}


def run_of(tenant, user_ref="1", message=BODY["message"]):
    """Start a new run as ``tenant``/``user_ref``: the headers and the body must name the same owner."""
    return fresh({**BODY, "tenant": tenant, "user_ref": user_ref, "message": message})


async def test_run_of_other_tenant_is_not_found():
    async with make_client(ScriptedChatModel([ai_text("تم")])) as client:
        started = await client.post("/v1/runs", json=run_of("a"), headers=owner_of("a"))
        run_id = parse_sse(started.text)[0][1]["run_id"]
        assert (await client.get(f"/v1/runs/{run_id}", headers=owner_of("a"))).status_code == 200
        # Another tenant is another database: the run is simply absent there, not forbidden.
        assert (await client.get(f"/v1/runs/{run_id}", headers=owner_of("b"))).status_code == 404
        assert (await client.patch(f"/v1/runs/{run_id}", json={"title": "x"}, headers=owner_of("b"))).status_code == 404


async def test_list_runs_is_per_tenant():
    async with make_client(ScriptedChatModel([ai_text("تم")])) as client:
        await client.post("/v1/runs", json=run_of("a"), headers=owner_of("a"))
        mine = (await client.get("/v1/runs", headers=owner_of("a"))).json()
        other = (await client.get("/v1/runs", headers=owner_of("b"))).json()
        assert mine["total"] == 1 and other["total"] == 0 and other["items"] == []


class RefusingStates:
    """A tenant pool that refuses every tenant and serves none to the release sweep."""

    def __init__(self, error):
        self.error = error

    @contextlib.asynccontextmanager
    async def use(self, tenant):
        raise self.error
        yield  # unreachable: the error above refuses the tenant before any state opens

    async def each(self):
        for state in ():
            yield state


async def test_unknown_tenant_is_403():
    states = RefusingStates(UnknownTenant("tenant not served"))
    async with make_client(ScriptedChatModel([]), states=states) as client:
        assert (await client.get("/v1/runs", headers=owner_of("zzz"))).status_code == 403


async def test_uninitialized_tenant_is_503():
    states = RefusingStates(StateCompatibilityError("ai_state_uninitialized"))
    async with make_client(ScriptedChatModel([]), states=states) as client:
        assert (await client.get("/v1/runs", headers=owner_of("a"))).status_code == 503


async def test_unreachable_tenant_database_is_503_without_its_address():
    states = RefusingStates(TenantStateUnavailable("ai_state_unavailable"))
    async with make_client(ScriptedChatModel([]), states=states) as client:
        response = await client.get("/v1/runs", headers=owner_of("a"))
    assert response.status_code == 503 and response.json() == {"detail": "ai_state_unavailable"}


async def test_release_readiness_counts_all_tenants():
    settings = replace(SETTINGS, service_token="t" * 30, generation_id="gen-1")
    states = SeededStates()
    for tenant in ("a", "b"):
        async with states.use(tenant) as state:
            assert await state.store.create(new_id(), "1") is not None
    try:
        app = make_memory_app(ScriptedChatModel([]), settings, states=states)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://ai") as client:
            evidence = (await client.get("/internal/release/readiness", headers={"x-liwan-service-token": "t" * 30})).json()
    finally:
        await states.aclose()
    assert evidence["active_runs"] == 2 and evidence["running"] == 2
    assert evidence["activity_scope"] == "tenant_states"
    assert evidence["connections"] == {}  # memory states hold no pool
