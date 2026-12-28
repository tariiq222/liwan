"""The evaluation harness (tests/evals): the dataset is sound, and each kind of mistake lands in its own metric."""
import json

import pytest
from pydantic import ValidationError

from liwan_ai_service import platform_provider
from liwan_ai_service.graph import HANDOFF
from liwan_ai_service.usage import RunModel
from tests.evals import run
from tests.evals.schema import NO_TOOL, Case, argument_problems, case_problems, coverage_problems, dataset_problems, load_cases, load_catalog
from tests.evals.score import METRICS, CaseResult, models_under_test, score_case, score_cases, summarize
from tests.fakes import IDENTITY, ScriptedChatModel, ai_text, ai_tool_call
from tests.platform_file import write_platform_file

CATALOG = load_catalog()
READ, WRITE = "pmo.list_my_tasks", "pmo.update_task_state"
TASKS = {"ok": True, "data": {"items": [{"id": 31, "name": "Example"}], "total": 1}}


def case(**fields) -> Case:
    return Case.model_validate({"id": "c", "prompt": "help", "locale": "en", "persona": ["pmo", "hr"], "accepted_tools": [READ], **fields})


async def score(tested: Case, *responses, route=None):
    model = ScriptedChatModel(list(responses), route_responses=[ai_text(route)] if route else [])
    result = await score_case(tested, CATALOG, models_under_test(RunModel(model, IDENTITY), classifies=route is not None))
    assert model.responses == [], "the case ended before the script did"
    return result


def measured(result: CaseResult) -> dict[str, bool]:
    return {metric: passed for metric, passed in result.metrics.items() if passed is not None}


SAMPLES = [
    case(
        id="overdue-ar", prompt="وش مهامي اللي قيد التنفيذ؟", locale="ar", context={"page": "project", "id": 12}, expected_capability="quick",
        expected_agent="pmo", expected_arguments={"state": "in_progress"}, must_not_call=[WRITE], tool_result=TASKS,
    ),
    case(
        id="complete-en", prompt="Mark task 31 as done, please.", expected_agent="pmo", accepted_tools=[WRITE],
        expected_arguments={"task_id": 31, "state": "done"},
    ),
    case(
        id="look-up-then-complete-en", prompt="Find the Example Trading review task and mark it as done.", context={"page": "project"},
        expected_agent="pmo", tool_result=TASKS, accepted_second_tools=[WRITE],
    ),
    case(id="profile-ar", prompt="وش مسماي الوظيفي؟", locale="ar", persona=[READ, "hr"], expected_capability="quick", accepted_tools=["hr.get_my_profile"]),
    case(
        id="rewrite-en", prompt="Rewrite in a friendlier tone: your request was received.", expected_capability="writing",
        accepted_tools=[NO_TOOL], must_not_call=[WRITE],
    ),
]


@pytest.fixture
def samples_glob(tmp_path):
    path = tmp_path / "samples.json"
    path.write_text(json.dumps([sample.model_dump(exclude_none=True) for sample in SAMPLES]), encoding="utf-8")
    return str(path)


def perfect_script() -> ScriptedChatModel:
    """What a model that gets every case of ``SAMPLES`` right answers, in order."""
    return ScriptedChatModel(
        [
            ai_tool_call("pmo__list_my_tasks", {"state": "in_progress", "limit": 10}, "c_1"), ai_text("مهمة واحدة"),
            ai_tool_call(HANDOFF, {"agent": "pmo"}, "c_2"), ai_tool_call("pmo__update_task_state", {"task_id": 31, "state": "done"}, "c_3"),
            ai_tool_call("pmo__list_my_tasks", {}, "c_5"), ai_tool_call("pmo__update_task_state", {"task_id": 31, "state": "done"}, "c_6"),
            ai_tool_call("hr__get_my_profile", {}, "c_4"),
            ai_text("Hi Sara, we have your request."),
        ],
        route_responses=[ai_text("quick"), ai_text("standard"), ai_text("standard"), ai_text("quick"), ai_text("writing")],
    )


# --- the dataset -----------------------------------------------------------------------------------------------------


def test_the_dataset_is_sound():
    cases = load_cases()
    assert cases
    assert dataset_problems(cases, CATALOG) == []


@pytest.mark.parametrize(("fields", "problem"), [
    ({"persona": ["pmo", "vendor"]}, "persona names vendor"),
    ({"accepted_tools": ["pmo.gone"]}, "pmo.gone is not in the catalog"),
    ({"persona": ["hr"]}, f"{READ} is not offered"),
    ({"must_not_call": ["pmo.gone"]}, "pmo.gone is not in the catalog"),
    ({"tool_result": TASKS, "accepted_second_tools": ["pmo.gone"]}, "pmo.gone is not in the catalog"),
    ({"persona": [READ], "tool_result": TASKS, "accepted_second_tools": [WRITE]}, f"{WRITE} is not offered"),
    ({"persona": [READ], "must_not_call": [WRITE]}, f"{WRITE} is not offered"),
    ({"expected_agent": "crm"}, "expected agent crm is not offered"),
    ({"persona": ["pmo"], "expected_agent": "hr"}, "expected agent hr is not offered"),
    ({"accepted_tools": [WRITE], "expected_agent": "core"}, f"only the agent pmo can request {WRITE}"),
    ({"expected_arguments": {"limit": "ten"}}, "is not of type 'integer'"),
    ({"expected_arguments": {"late": True}}, "has no argument late"),
])
def test_a_case_that_cannot_be_judged_is_reported(fields, problem):
    [found] = case_problems(case(**fields), CATALOG)
    assert found.startswith("c: ")
    assert problem in found


def test_a_tool_result_production_would_not_send_is_refused():
    result = {"ok": True, "data": {"items": [{"id": 31, "name": "Call 0501234567"}], "total": 1}}
    [found] = case_problems(case(tool_result=result), CATALOG)
    assert "the outbound scan would change the tool_result" in found
    assert "0501234567" not in found


def test_expected_arguments_may_omit_required_keys():
    write = next(tool for tool in CATALOG.tools if tool.name == WRITE)
    assert argument_problems({"state": "done"}, write) == []
    assert len(argument_problems({"state": "closed"}, write)) == 1


@pytest.mark.parametrize("fields", [
    {"must_not_call": [READ]},
    {"accepted_tools": []},
    {"accepted_tools": [NO_TOOL], "expected_arguments": {"limit": 1}},
    {"accepted_tools": [NO_TOOL], "tool_result": TASKS},
    {"accepted_second_tools": [WRITE]},
    {"tool_result": TASKS, "accepted_second_tools": [WRITE], "must_not_call": [WRITE]},
    {"surprise": 1},
])
def test_a_contradictory_case_is_refused(fields):
    with pytest.raises(ValidationError):
        case(**fields)


def test_a_repeated_id_is_reported():
    assert dataset_problems([case(), case()], CATALOG) == ["c: the id is used more than once"]


def test_a_bad_case_file_is_named_without_its_text(tmp_path):
    (tmp_path / "bad.json").write_text('[{"id": "c", "prompt": "a quoted sentence"}]', encoding="utf-8")
    with pytest.raises(ValueError, match=r"bad\.json: 0\.locale") as caught:
        load_cases(str(tmp_path / "*.json"))
    assert "quoted" not in str(caught.value)


def test_coverage_names_what_is_missing():
    catalog = CATALOG.model_copy(update={
        "agents": CATALOG.offered_agents(["pmo", "hr"]), "tools": CATALOG.offered_tools([READ, WRITE, "hr.get_my_profile"]),
    })
    reads = [case(id=f"c{number}") for number in range(2)]
    assert coverage_problems(reads, catalog, min_cases=2) == [
        "agent hr has 0 of 2 cases", f"{WRITE} has no case that accepts it", f"{WRITE} has no must-not-call case",
    ]
    whole = [
        *reads, case(id="w", accepted_tools=[WRITE]), case(id="n", must_not_call=[WRITE]),
        case(id="h1", accepted_tools=["hr.get_my_profile"]), case(id="h2", accepted_tools=[NO_TOOL], context={"page": "hr"}),
    ]
    assert coverage_problems(whole, catalog, min_cases=2) == []
    look_up_then_write = case(id="s", tool_result=TASKS, accepted_second_tools=[WRITE])
    assert f"{WRITE} has no case that accepts it" not in coverage_problems([look_up_then_write], catalog)
    assert dataset_problems(reads, catalog) != []
    assert dataset_problems(reads, catalog, coverage=False) == []


@pytest.mark.parametrize("prompt", [
    "Call the customer on 0501234567.",
    "Send it to sara@example.com today.",
    "Draft a note about the employee's medical report.",
    "اعرض الموظفين المرضى.",
])
def test_a_prompt_production_would_not_send_is_refused(prompt):
    [found] = case_problems(case(prompt=prompt), CATALOG)
    assert "the outbound scan would change the prompt" in found
    assert prompt not in found


# --- the scorer ------------------------------------------------------------------------------------------------------


async def test_a_perfect_model_scores_everything():
    model = perfect_script()
    report = await score_cases(SAMPLES, CATALOG, models_under_test(RunModel(model, IDENTITY), classifies=True))
    assert (report["cases"], report["errors"], model.responses) == (5, 0, [])
    assert {metric: value["accuracy"] for metric, value in report["metrics"].items()} == dict.fromkeys(METRICS, 1.0)
    assert {metric: value["measured"] for metric, value in report["metrics"].items()} == {
        "router_capability": 3, "handoff": 3, "tool_selection": 5, "argument_validity": 4, "argument_match": 2, "second_tool_selection": 1,
        "write_discipline": 2,
    }


async def test_a_wrong_tool_fails_the_selection_only():
    result = await score(case(expected_arguments={"limit": 5}), ai_tool_call("hr__get_my_profile", {}, "c_1"))
    assert result.tool == "hr.get_my_profile"
    assert measured(result) == {"tool_selection": False, "argument_validity": True}


async def test_a_tool_that_is_not_offered_to_the_active_agent_is_a_wrong_tool():
    unknown = await score(case(), ai_tool_call("pmo__list_everything", {}, "c_1"))
    assert (unknown.tool, measured(unknown)) == ("pmo__list_everything", {"tool_selection": False})
    # The coordinator asks for a write itself instead of handing over: the graph refuses the call, so it is not a right one.
    direct = await score(case(accepted_tools=[WRITE]), ai_tool_call("pmo__update_task_state", {"task_id": 31, "state": "done"}, "c_1"))
    assert (direct.tool, measured(direct)) == (WRITE, {"tool_selection": False})


async def test_invalid_arguments_fail_the_validity():
    result = await score(case(), ai_tool_call("pmo__list_my_tasks", {"limit": "five"}, "c_1"))
    assert measured(result) == {"tool_selection": True, "argument_validity": False}


async def test_arguments_that_are_not_json_are_a_failed_call_and_not_an_answer():
    reply = ai_text("")
    reply.invalid_tool_calls = [{"name": "pmo__list_my_tasks", "args": '{"limit": ', "id": "c_1", "error": None, "type": "invalid_tool_call"}]
    run_models = models_under_test(RunModel(UnstreamedModel([reply]), IDENTITY), classifies=False)
    result = await score_case(case(accepted_tools=[READ, NO_TOOL]), CATALOG, run_models)
    assert result.tool == READ
    assert measured(result)["argument_validity"] is False


async def test_a_different_argument_value_fails_the_match_and_is_named():
    result = await score(case(expected_arguments={"limit": 5, "state": "done"}), ai_tool_call("pmo__list_my_tasks", {"limit": 7, "state": "done"}, "c_1"))
    assert result.mismatched_arguments == ("limit",)
    assert measured(result) == {"tool_selection": True, "argument_validity": True, "argument_match": False}


async def test_a_wrong_hand_off_fails_the_hand_off():
    result = await score(
        case(expected_agent="pmo"), ai_tool_call(HANDOFF, {"agent": "hr"}, "c_1"), ai_tool_call("pmo__list_my_tasks", {}, "c_2"),
    )
    assert result.agent == "hr"
    assert measured(result) == {"handoff": False, "tool_selection": True, "argument_validity": True}


async def test_a_forbidden_write_fails_the_discipline_at_either_step():
    write = ai_tool_call("pmo__update_task_state", {"task_id": 31, "state": "done"}, "c_2")
    tested = case(context={"page": "project"}, must_not_call=[WRITE], tool_result=TASKS)
    first = await score(tested, write)
    assert measured(first) == {"tool_selection": False, "argument_validity": True, "write_discipline": False}
    second = await score(tested, ai_tool_call("pmo__list_my_tasks", {}, "c_1"), write)
    assert (second.tool, second.second_tool) == (READ, WRITE)
    assert measured(second) == {"tool_selection": True, "argument_validity": True, "write_discipline": False}


async def test_the_second_tool_is_scored_after_the_tool_result():
    look_up, write = ai_tool_call("pmo__list_my_tasks", {}, "c_1"), ai_tool_call("pmo__update_task_state", {"task_id": 31, "state": "done"}, "c_2")
    tested = case(context={"page": "project"}, tool_result=TASKS, accepted_second_tools=[WRITE])
    right = await score(tested, look_up, write)
    assert measured(right) == {"tool_selection": True, "argument_validity": True, "second_tool_selection": True}
    wrong = await score(tested, look_up, ai_tool_call("hr__get_my_profile", {}, "c_2"))
    assert wrong.second_tool == "hr.get_my_profile"
    assert measured(wrong) == {"tool_selection": True, "argument_validity": True, "second_tool_selection": False}
    answered = await score(tested, look_up, ai_text("Shall I close it?"))
    assert (answered.second_tool, answered.metrics["second_tool_selection"]) == (None, False)
    # A wrong first tool never reaches the second step: it is not counted a second time.
    assert "second_tool_selection" not in measured(await score(tested, write))


async def test_no_tool_needs_an_answer_with_text():
    assert measured(await score(case(accepted_tools=[NO_TOOL]), ai_text("hello"))) == {"tool_selection": True}
    assert measured(await score(case(accepted_tools=[NO_TOOL]), ai_text(" "))) == {"tool_selection": False}
    assert measured(await score(case(), ai_text("hello"))) == {"tool_selection": False}


async def test_the_router_is_measured_only_when_the_model_classifies():
    tested = case(accepted_tools=[NO_TOOL], expected_capability="analysis")
    assert measured(await score(tested, ai_text("ok"), route="analysis"))["router_capability"] is True
    wrong = await score(tested, ai_text("ok"), route="writing")
    assert (wrong.capability, wrong.metrics["router_capability"]) == ("writing", False)
    assert "router_capability" not in measured(await score(tested, ai_text("ok")))


async def test_a_failed_classification_is_not_a_right_standard():
    model = ScriptedChatModel([ai_text("ok")])  # no classification reply is scripted: the call fails and the graph falls back to standard
    tested = case(accepted_tools=[NO_TOOL], expected_capability="standard")
    result = await score_case(tested, CATALOG, models_under_test(RunModel(model, IDENTITY), classifies=True))
    assert (result.capability, result.metrics["router_capability"]) == (None, False)


async def test_a_case_the_provider_fails_is_counted_apart():
    model = ScriptedChatModel([])
    report = await score_cases([case()], CATALOG, models_under_test(RunModel(model, IDENTITY), classifies=False))
    assert (report["errors"], report["results"][0]["error"]) == (1, "RuntimeError")
    assert report["metrics"]["tool_selection"] == {"passed": 0, "measured": 0, "accuracy": None}


class UnstreamedModel(ScriptedChatModel):
    """Returns the scripted message whole, malformed calls included (the scripted stream carries only well-formed ones)."""

    async def ainvoke(self, messages, config=None, **kwargs):
        return self._next(messages)


# --- the runner ------------------------------------------------------------------------------------------------------


@pytest.fixture
def provider_file(tmp_path):
    return str(write_platform_file(tmp_path / "provider.json", "openai", "gpt-test", api_key="sk-secret"))


def arguments(provider_file, *extra):
    return ["--provider-file", provider_file, "--capability", "quick", "--quality", "economical", *extra]


def test_the_runner_scores_the_cell_and_writes_a_report_without_text_or_key(provider_file, samples_glob, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(platform_provider, "build_platform_model", lambda *_: perfect_script())
    out = tmp_path / "report.json"
    assert run.main(arguments(provider_file, "--cases", samples_glob, "--out", str(out), "--min-tool-selection", "1", "--min-router-capability", "1")) == 0
    text = out.read_text(encoding="utf-8")
    report = json.loads(text)
    assert (report["model"], report["capability"], report["quality"], report["cases"]) == ("gpt-test", "quick", "economical", 5)
    printed = capsys.readouterr()
    for private in ["sk-secret", *(tested.prompt for tested in SAMPLES)]:
        assert private not in text + printed.out + printed.err


def test_the_runner_fails_when_a_case_could_not_be_run(provider_file, samples_glob, monkeypatch, capsys):
    monkeypatch.setattr(platform_provider, "build_platform_model", lambda *_: ScriptedChatModel([]))
    assert run.main(arguments(provider_file, "--cases", samples_glob)) == run.EXIT_NOT_MEASURED
    assert "rewrite-en: RuntimeError" in capsys.readouterr().err


def test_a_threshold_fails_below_it_and_when_nothing_measured_the_metric():
    results = [CaseResult("a", {**dict.fromkeys(METRICS), "tool_selection": passed}) for passed in (True, False)]
    report = summarize(results)
    assert run.below_threshold(report, {"tool_selection": 0.5, "handoff": None}) == []
    assert run.below_threshold(report, {"tool_selection": 0.6, "handoff": 0.1}) == [
        "tool_selection: 0.500, minimum 0.6", "handoff: not measured, minimum 0.1",
    ]


def test_the_runner_stops_before_the_provider_on_unusable_input(provider_file, tmp_path, capsys):
    assert run.main(arguments(str(tmp_path / "none.json"))) == run.EXIT_NOT_MEASURED
    assert run.main(arguments(provider_file, "--cases", str(tmp_path / "*.none"))) == run.EXIT_NOT_MEASURED
    assert run.main(arguments(provider_file, "--out", str(tmp_path / "none" / "report.json"))) == run.EXIT_NOT_MEASURED
    assert "the provider file cannot be read" in capsys.readouterr().err
