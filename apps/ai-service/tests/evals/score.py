"""Scores a model on the cases by driving the service's own graph up to the first tool request, or the answer."""
from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import asdict, dataclass, replace
from typing import Any

from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from liwan_ai_service.contracts import RunRequest, encode_tool_name
from liwan_ai_service.graph import HANDOFF, build_graph, initial_state, invalid_arguments, resume_value, run_config, text_of, visible_tools
from liwan_ai_service.routing import RunModels
from liwan_ai_service.usage import RunModel
from tests.evals.schema import NO_TOOL, Case, Catalog, case_request

METRICS = ("router_capability", "handoff", "tool_selection", "argument_validity", "argument_match", "second_tool_selection", "write_discipline")


@dataclass(frozen=True)
class CaseResult:
    """How one case went. A metric is None when the case does not measure it; no field carries prompt, answer or argument text."""

    id: str
    metrics: Mapping[str, bool | None]
    capability: str | None = None  # what the classifier chose; None when it was not asked or its call failed
    agent: str | None = None  # the agent active at the first tool request, or at the answer
    tool: str | None = None  # the first tool requested; None for an answer
    second_tool: str | None = None  # the tool requested after the case's tool_result
    mismatched_arguments: tuple[str, ...] = ()  # the names of the expected arguments that differ
    error: str | None = None  # the exception class that stopped the case: it measures nothing then


def models_under_test(run_model: RunModel, *, classifies: bool) -> RunModels:
    """Every capability on one model. The graph classifies only when two model objects differ, so a copy of the model
    stands for ``quick`` when the classifier itself is measured; otherwise no classification call is made."""
    models = RunModels.pinned(run_model)
    if not classifies:
        return models
    return RunModels(run_model, {**models.by_capability, "quick": replace(run_model, model=run_model.model.model_copy())})


class CaseRun:
    """One case in the real graph, paused after every plan call so that the call the model made is read before the graph acts on it."""

    def __init__(self, request: RunRequest, run_models: RunModels) -> None:
        self.request = request
        self.graph = build_graph(InMemorySaver())
        deadline_at = asyncio.get_running_loop().time() + request.limits.timeout_seconds
        self.config = run_config(request.new_run_id, request.limits.max_steps, deadline_at, run_models)
        self.events: list[dict[str, Any]] = []
        self.state: dict[str, Any] = {}

    async def _advance(self, graph_input: Any) -> None:
        async for event in self.graph.astream(graph_input, self.config, stream_mode="custom", interrupt_after=["plan"]):
            self.events.append(event)
        self.state = (await self.graph.aget_state(self.config)).values

    async def _through_handoffs(self) -> None:
        while (call := self.requested) is not None and call["name"] == HANDOFF and call["type"] == "tool_call":
            await self._advance(None)

    async def start(self) -> None:
        await self._advance(initial_state(self.request))
        await self._through_handoffs()

    async def resume(self, result: dict[str, Any]) -> None:
        """Let the graph make the pending tool request, and answer it with ``result``."""
        await self._advance(None)
        await self._advance(Command(resume=result))
        await self._through_handoffs()

    @property
    def requested(self) -> dict[str, Any] | None:
        """The call the graph would act on, or the malformed one it would drop; None for an answer or a run its limits stopped."""
        last = self.state["messages"][-1]
        return next(iter(calls_of(last)), None) if isinstance(last, AIMessage) else None

    @property
    def answered(self) -> bool:
        last = self.state["messages"][-1]
        return isinstance(last, AIMessage) and not calls_of(last) and bool(text_of(last.content).strip())

    @property
    def classified(self) -> str | None:
        """The capability a successful classification call chose."""
        call_ids = {event["data"]["call_id"] for event in self.events if event["event"] == "model_call" and event["data"]["kind"] == "route"}
        answered = any(event["event"] == "model_usage" and event["data"]["call_id"] in call_ids and event["data"]["outcome"] == "ok" for event in self.events)
        return self.state["capability"] if answered else None

    def name_of(self, call: dict[str, Any] | None) -> str | None:
        """The catalog name of the tool a call names, or the name as the model wrote it when no such tool is offered."""
        if call is None:
            return None
        offered = {encode_tool_name(tool.name): tool.name for tool in self.request.tools}
        return offered.get(call["name"], call["name"])

    def visible_tool(self, name: str | None) -> dict[str, Any] | None:
        """The offered tool of this name if the active agent may request it."""
        return next((tool for tool in visible_tools(self.state["tools"], self.state["agent"]) if tool["name"] == name), None)

    def made_accepted_choice(self, accepted: list[str]) -> bool:
        """Whether the model requested one of the ``accepted`` tools the active agent may request, or answered where ``no_tool`` is accepted."""
        name = self.name_of(self.requested)
        return (name in accepted and self.visible_tool(name) is not None) or (self.answered and NO_TOOL in accepted)


def calls_of(message: AIMessage) -> list[dict[str, Any]]:
    """The tool calls of a message, then the ones whose arguments were not even JSON (their ``args`` are the raw text)."""
    return [*message.tool_calls, *message.invalid_tool_calls]


def contains(actual: Any, expected: Any) -> bool:
    """Whether ``actual`` holds everything ``expected`` states: objects may have more keys, any other value must be equal."""
    if isinstance(expected, dict):
        return isinstance(actual, dict) and all(name in actual and contains(actual[name], value) for name, value in expected.items())
    return actual == expected


async def score_case(case: Case, catalog: Catalog, run_models: RunModels) -> CaseResult:
    request = case_request(case, catalog)
    run = CaseRun(request, run_models)
    async with asyncio.timeout(request.limits.timeout_seconds):
        await run.start()
        call, agent, name = run.requested, run.state["agent"], run.name_of(run.requested)
        tool = run.visible_tool(name)
        selected = run.made_accepted_choice(case.accepted_tools)
        valid = None if tool is None else invalid_arguments(call["args"], tool["input_schema"]) is None
        second_tool = second_selected = None
        if case.tool_result is not None and tool is not None and selected and valid:
            await run.resume(resume_value(case.tool_result))
            second_tool = run.name_of(run.requested)
            if case.accepted_second_tools is not None:
                second_selected = run.made_accepted_choice(case.accepted_second_tools)

    compared = case.expected_arguments is not None and tool is not None and selected
    arguments = call["args"] if compared and isinstance(call["args"], dict) else {}
    mismatched = tuple(
        key for key, value in (case.expected_arguments or {}).items() if key not in arguments or not contains(arguments[key], value)
    ) if compared else ()
    called = {run.name_of(item) for message in run.state["messages"] if isinstance(message, AIMessage) for item in calls_of(message)}
    metrics = {
        "router_capability": run.classified == case.expected_capability if run_models.can_route and case.expected_capability else None,
        "handoff": agent == case.expected_agent if case.expected_agent else None,
        "tool_selection": selected,
        "argument_validity": valid,
        "argument_match": not mismatched if compared else None,
        "second_tool_selection": second_selected,
        "write_discipline": called.isdisjoint(case.must_not_call) if case.must_not_call else None,
    }
    return CaseResult(case.id, metrics, run.classified, agent, name, second_tool, mismatched)


def summarize(results: list[CaseResult]) -> dict[str, Any]:
    """The report: per metric how many cases measured it and passed, then every case."""
    metrics = {}
    for metric in METRICS:
        measured = [result.metrics[metric] for result in results if result.metrics[metric] is not None]
        metrics[metric] = {"passed": sum(measured), "measured": len(measured), "accuracy": sum(measured) / len(measured) if measured else None}
    return {
        "cases": len(results), "errors": sum(result.error is not None for result in results), "metrics": metrics,
        "results": [asdict(result) for result in results],
    }


async def score_cases(cases: list[Case], catalog: Catalog, run_models: RunModels) -> dict[str, Any]:
    """Every case in turn. A case the provider fails is reported by exception class, so one failure does not lose the others."""
    results = []
    for case in cases:
        try:
            results.append(await score_case(case, catalog, run_models))
        except Exception as error:
            results.append(CaseResult(case.id, dict.fromkeys(METRICS), error=type(error).__name__))
    return summarize(results)
