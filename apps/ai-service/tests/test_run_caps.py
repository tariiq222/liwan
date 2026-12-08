"""The route, summary and title calls are paid calls of the request: they count against the per-run token caps, once."""
import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from liwan_ai_service.graph import initial_state, run_config
from liwan_ai_service.routing import RunModels
from liwan_ai_service.usage import ModelIdentity, RunModel
from tests.fakes import IDENTITY, PLATFORM_POLICY, BoundGraph, ScriptedChatModel, ai_text, ai_usage, new_id
from tests.test_input_tokens import PAUSED, ROWS, make, make_client
from tests.test_service import BODY, HEADERS, fresh, parse_sse
from tests.test_summary_graph import FIRST, converse


def routed_graph(plan, quick):
    models = RunModels(RunModel(plan, IDENTITY), {"quick": RunModel(quick, ModelIdentity("ollama", "quick", "platform", "quick"))})
    return BoundGraph(plan, InMemorySaver(), run_models=models)


def classifier():
    return ScriptedChatModel([], route_responses=[ai_usage(ai_text("standard"), 100, 2)])


async def test_the_route_and_plan_calls_are_each_counted_once_across_a_resume():
    _, _, request = make([])
    plan = ScriptedChatModel([PAUSED, ai_usage(ai_text("تم"), 6000, 30)])
    graph = routed_graph(plan, classifier())
    cfg = run_config(new_id(), 6)
    state = await graph.ainvoke(initial_state(request), cfg)
    assert (state["input_tokens"], state["output_tokens"]) == (5100, 22)
    state = await graph.ainvoke(Command(resume=ROWS), cfg)
    assert (state["input_tokens"], state["output_tokens"]) == (11100, 52)


@pytest.mark.parametrize(("policy", "limit"), [({"max_input_tokens": 100}, "input_tokens"), ({"max_output_tokens": 2}, "output_tokens")])
async def test_a_route_call_that_spends_the_cap_leaves_no_plan_call(policy, limit):
    _, _, request = make([], policy)
    plan = ScriptedChatModel([ai_text("never")])
    graph = routed_graph(plan, classifier())
    state = await graph.ainvoke(initial_state(request), run_config(new_id(), 6))
    assert (state["outcome"], state["limit"]) == ("limit_reached", limit)
    assert plan.calls == []


async def test_a_zero_cap_makes_no_route_call():
    _, _, request = make([], {"max_input_tokens": 0})
    quick = classifier()
    graph = routed_graph(ScriptedChatModel([ai_text("never")]), quick)
    state = await graph.ainvoke(initial_state(request), run_config(new_id(), 6))
    assert state["outcome"] == "limit_reached"
    assert quick.route_calls == []


@pytest.mark.parametrize("summary", ["SUMMARY", ""])  # an unusable summary was paid for all the same
async def test_the_summary_call_is_counted_once_with_the_plan_call(summary):
    model = ScriptedChatModel([ai_usage(ai_text(f"answer {i}"), 10, 1) for i in range(FIRST)],
                              summary_responses=[ai_usage(ai_text(summary), 700, 40)])
    state = await converse(BoundGraph(model, InMemorySaver()), new_id(), FIRST)
    assert len(model.summary_calls) == 1
    assert (state["input_tokens"], state["output_tokens"]) == (710, 41)


async def titled(client, policy):
    response = await client.post("/v1/runs", json={**fresh(BODY), "policy": {**PLATFORM_POLICY, **policy}}, headers=HEADERS)
    return parse_sse(response.text)


@pytest.mark.parametrize(("policy", "titles"), [
    ({"max_output_tokens": 20}, 0),  # the answer spent the cap
    ({"max_output_tokens": 21}, 1),
])
async def test_a_spent_cap_makes_no_title_call(policy, titles):
    client, model = make_client([ai_usage(ai_text("عندك مهمة"), 500, 20)])
    model.title_responses.append(ai_usage(ai_text("مهامي"), 40, 5))
    async with client:
        events = await titled(client, policy)
    assert len(model.title_calls) == titles
    reported = [data["input_tokens"] for name, data in events if name == "model_usage"]
    assert reported == [500, 40][:1 + titles]  # each call is reported once, the title among them
