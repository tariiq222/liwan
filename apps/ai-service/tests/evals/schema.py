"""The evaluation dataset: what a case states, the catalog it is written against, and the checks that need no provider."""
from __future__ import annotations

import glob
import importlib
import secrets
import sys
import types
from collections import Counter
from pathlib import Path
from typing import Any, Literal

import jsonschema
from pydantic import Field, TypeAdapter, ValidationError, model_validator

from liwan_ai_service.contracts import CORE_AGENT, AgentSpec, Capability, RunContext, RunRequest, Strict, ToolResult, ToolSpec
from liwan_ai_service.graph import KNOWLEDGE_TOOL, start_agent

HERE = Path(__file__).parent
CATALOG_FILE = HERE / "catalog.json"
CASES_GLOB = str(HERE / "cases" / "*.json")
NO_TOOL = "no_tool"  # no dot: it can never be a tool name
MIN_CASES_PER_AGENT = 1
LIMITS = {"max_steps": 8, "max_tool_calls": 2, "timeout_seconds": 120}

OUTBOUND_SCAN_DIR = HERE.parents[3] / "odoo-addons" / "liwan_platform"


def _outbound_scan() -> types.ModuleType:
    """``outbound_terms``, the Python port of the outbound scan the web server runs before a message leaves it
    (``apps/web/server/utils/ai/outbound.ts``). It is loaded from its folder alone: the addon's own package imports Odoo."""
    package = types.ModuleType("liwan_outbound")
    package.__path__ = [str(OUTBOUND_SCAN_DIR)]
    sys.modules.setdefault(package.__name__, package)
    return importlib.import_module(f"{package.__name__}.outbound_terms")


OUTBOUND = _outbound_scan()


class Case(Strict):
    """One user message and what a good model does with it."""

    id: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,79}$")
    prompt: str = Field(min_length=1, max_length=8000)
    locale: Literal["ar", "en"]
    context: RunContext | None = None
    persona: list[str] = Field(min_length=1)  # what this user is offered: an agent key (with every tool it owns) or a tool name (with its agent)
    expected_capability: Capability | None = None
    expected_agent: str | None = None  # the agent active at the first tool request, or at the answer; ``core`` is the coordinator
    accepted_tools: list[str] = Field(min_length=1)  # any of them is right as the first tool; ``no_tool`` accepts an answer without one
    expected_arguments: dict[str, Any] | None = None  # a subset of the first tool's arguments, compared by value
    must_not_call: list[str] = Field(default_factory=list)  # tools no step of the case may request
    tool_result: ToolResult | None = None  # what the first tool returns; without it the case ends at the first tool request
    accepted_second_tools: list[str] | None = Field(default=None, min_length=1)  # like ``accepted_tools``, for the step after ``tool_result``

    @property
    def real_tools(self) -> list[str]:
        return [name for name in self.accepted_tools if name != NO_TOOL]

    @property
    def real_second_tools(self) -> list[str]:
        return [name for name in self.accepted_second_tools or [] if name != NO_TOOL]

    @model_validator(mode="after")
    def _expectations_agree(self) -> Case:
        if {*self.accepted_tools, *self.real_second_tools} & set(self.must_not_call):
            msg = "a tool is both accepted and forbidden"
            raise ValueError(msg)
        if not self.real_tools and (self.expected_arguments is not None or self.tool_result is not None):
            msg = "expected_arguments and tool_result need an accepted tool"
            raise ValueError(msg)
        if self.accepted_second_tools is not None and self.tool_result is None:
            msg = "accepted_second_tools needs a tool_result"
            raise ValueError(msg)
        return self


class Catalog(Strict):
    """Every agent and tool a persona is cut from, in the shape a ``RunRequest`` carries them."""

    source: str = Field(min_length=1)  # where the entries come from
    agents: list[AgentSpec]
    tools: list[ToolSpec]

    @model_validator(mode="after")
    def _names_are_unique(self) -> Catalog:
        names = Counter([*(agent.key for agent in self.agents), *(tool.name for tool in self.tools)])
        repeated = sorted(name for name, count in names.items() if count > 1)
        if repeated:
            msg = f"declared more than once: {', '.join(repeated)}"
            raise ValueError(msg)
        return self

    def offered_tools(self, persona: list[str]) -> list[ToolSpec]:
        return [tool for tool in self.tools if tool.name in persona or tool.agent in persona]

    def offered_agents(self, persona: list[str]) -> list[AgentSpec]:
        owners = {tool.agent for tool in self.offered_tools(persona)}
        return [agent for agent in self.agents if agent.key in persona or agent.key in owners]


def load_catalog(path: Path = CATALOG_FILE) -> Catalog:
    return Catalog.model_validate_json(path.read_bytes())


def load_cases(pattern: str = CASES_GLOB) -> list[Case]:
    """The cases of every file ``pattern`` matches; each file is a JSON list of cases. A bad file raises ``ValueError`` naming it."""
    adapter = TypeAdapter(list[Case])
    cases: list[Case] = []
    for path in sorted(glob.glob(pattern, recursive=True)):
        try:
            cases += adapter.validate_json(Path(path).read_bytes())
        except ValidationError as error:  # its own text would quote the case
            problems = (f"{path}: {'.'.join(map(str, item['loc']))}: {item['msg']}" for item in error.errors())
            raise ValueError("\n".join(problems)) from None
    return cases


def case_request(case: Case, catalog: Catalog) -> RunRequest:
    """The request the service would receive for this case, with an identity and a policy that name nobody."""
    return RunRequest.model_validate({
        "new_run_id": f"r_{secrets.token_hex(12)}", "turn_id": 1, "tenant": "evals", "user_ref": "1",
        "locale": case.locale, "message": case.prompt, "context": case.context.model_dump() if case.context else None,
        "tools": [tool.model_dump() for tool in catalog.offered_tools(case.persona)],
        "agents": [agent.model_dump() for agent in catalog.offered_agents(case.persona)],
        "limits": LIMITS, "policy": {"provider_mode": "platform", "consent_signed": True, "max_output_tokens": None},
    })


def argument_problems(arguments: dict[str, Any], tool: ToolSpec) -> list[str]:
    """Why a partial set of arguments does not fit the tool's schema: a key it omits is fine, a key it has must validate."""
    declared = tool.input_schema.get("properties", {})
    unknown = [f"{tool.name} has no argument {name}" for name in arguments if name not in declared]
    errors = jsonschema.Draft202012Validator(tool.input_schema).iter_errors({name: arguments[name] for name in arguments if name in declared})
    return [*unknown, *(f"{tool.name}: {error.message}" for error in errors if error.validator != "required")]


def strings_of(value: Any) -> list[str]:
    """Every string of a JSON value; object keys are field names, which the scan never reads."""
    if isinstance(value, str):
        return [value]
    items = value.values() if isinstance(value, dict) else value if isinstance(value, list) else ()
    return [text for item in items for text in strings_of(item)]


def case_problems(case: Case, catalog: Catalog) -> list[str]:
    """Why the case cannot be judged against the catalog, each prefixed with the case id."""
    tools = {tool.name: tool for tool in catalog.tools}
    agents = {agent.key for agent in catalog.agents}
    offered = {tool.name for tool in catalog.offered_tools(case.persona)}
    offered_agents = {agent.key for agent in catalog.offered_agents(case.persona)}
    problems = [f"persona names {name}, which is not in the catalog" for name in case.persona if name not in tools and name not in agents]
    for name in dict.fromkeys([*case.real_tools, *case.real_second_tools, *case.must_not_call]):
        if name not in tools:
            problems.append(f"{name} is not in the catalog")
        elif name not in offered:
            problems.append(f"{name} is not offered to the persona")
    if case.expected_agent not in (None, CORE_AGENT, *offered_agents):
        problems.append(f"expected agent {case.expected_agent} is not offered to the persona")
    # Production never sends such a prompt as written, so a score on it would measure nothing.
    result = case.tool_result.model_dump() if case.tool_result is not None else None
    for part, value in (("prompt", case.prompt), ("tool_result", result)):
        if any(OUTBOUND.protect_outbound(text) != text for text in strings_of(value)):
            problems.append(f"the outbound scan would change the {part}: it holds a phone number, an email, an identity or bank number, or a sensitive term")
    for tool in (tools[name] for name in case.real_tools if name in tools):
        if case.expected_agent is not None and tool.kind != "read" and tool.agent != case.expected_agent:
            problems.append(f"only the agent {tool.agent} can request {tool.name}, not {case.expected_agent}")
        problems += argument_problems(case.expected_arguments or {}, tool)
    if case.tool_result is not None and KNOWLEDGE_TOOL in case.accepted_tools:
        problems.append(f"{KNOWLEDGE_TOOL} takes no tool_result: the graph searches an index the harness does not have")
    try:
        case_request(case, catalog)
    except ValidationError as error:
        problems += [f"the request is invalid: {item['msg']}" for item in error.errors()]
    return [f"{case.id}: {problem}" for problem in problems]


def case_agents(case: Case, catalog: Catalog) -> set[str]:
    """The agents a case exercises: the expected one, else the owners of its accepted tools, else the one that starts."""
    if case.expected_agent is not None:
        return {case.expected_agent}
    owners = {tool.agent for tool in catalog.tools if tool.name in case.accepted_tools and tool.agent is not None}
    return owners or {start_agent(case_request(case, catalog))}


def coverage_problems(cases: list[Case], catalog: Catalog, min_cases: int = MIN_CASES_PER_AGENT) -> list[str]:
    """What the dataset leaves out: every agent needs ``min_cases`` cases, every write and draft tool a case that accepts it
    (at either step) and one that forbids it."""
    per_agent = Counter(agent for case in cases for agent in case_agents(case, catalog))
    accepted = {name for case in cases for name in [*case.real_tools, *case.real_second_tools]}
    forbidden = {name for case in cases for name in case.must_not_call}
    problems = [f"agent {agent.key} has {per_agent[agent.key]} of {min_cases} cases" for agent in catalog.agents if per_agent[agent.key] < min_cases]
    for tool in catalog.tools:
        if tool.kind == "read":
            continue
        if tool.name not in accepted:
            problems.append(f"{tool.name} has no case that accepts it")
        if tool.name not in forbidden:
            problems.append(f"{tool.name} has no must-not-call case")
    return problems


def dataset_problems(cases: list[Case], catalog: Catalog, *, coverage: bool = True) -> list[str]:
    """Every problem of the dataset; none means each case can be run and judged. Coverage is meaningful for the whole dataset only."""
    repeated = sorted(case_id for case_id, count in Counter(case.id for case in cases).items() if count > 1)
    problems = [f"{case_id}: the id is used more than once" for case_id in repeated]
    problems += [problem for case in cases for problem in case_problems(case, catalog)]
    if coverage and not problems:
        problems += coverage_problems(cases, catalog)
    return problems
