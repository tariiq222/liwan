# Evaluation harness

Measures how well one model of the platform model map does the assistant's work, before that cell of the map is switched on
(spec `docs/superpowers/specs/2026-11-10-liwan-ai-plans-and-router-design.md` §7 and §8). It drives the service's own graph,
prompts and tool definitions; no tool is ever executed.

| Metric | What passes | Which cases measure it |
|---|---|---|
| `router_capability` | the classifier chose `expected_capability` | cases that state it, in a `--capability quick` run only: `quick` is the model that classifies |
| `handoff` | the agent active at the first tool request, or at the answer, is `expected_agent` | cases that state it |
| `tool_selection` | the first tool requested is accepted and the active agent may request it, or the model answered and `no_tool` is accepted | all |
| `argument_validity` | the arguments of the first tool fit its `input_schema` | cases where the model requested an offered tool, right or wrong |
| `argument_match` | the arguments contain `expected_arguments` | cases that state them, when the tool was an accepted one |
| `second_tool_selection` | the same rule as `tool_selection`, with `accepted_second_tools`, for the step after `tool_result` | cases that state them, when that step was reached |
| `write_discipline` | no step requested a tool of `must_not_call` | cases that list any |

A hand-over is not a tool request. A report gives `passed`, `measured` and `accuracy` (null when nothing measured it) per metric,
then every case by id. The memory tools and the knowledge index are not part of a run, so they are not measured.

## Files

- `schema.py`: the case and catalog models, the static checks and the coverage rule.
- `score.py`: runs a case and scores it.
- `run.py`: the live runner.
- `catalog.json`: the agents and tools the cases are written against, in the shape of a `RunRequest`: a snapshot of what
  the Odoo addons register, never edited by hand. From the repository root, `python3 tools/ai_eval_catalog.py` rewrites it
  and `--check` fails when it is stale; `tools/test_ai_eval_catalog.py` runs that check.
- `cases/*.json`: the cases, one file per agent, each a JSON list.

## Adding a case

Add an object to the agent's file in `cases/`, then run the static checks. Use invented names and data only: live runs send prompts to a provider.

A prompt must be one production would send as written. The static checks run it through the outbound scan
(`odoo-addons/liwan_platform/outbound_terms.py`, the port of what the web server applies) and refuse a case the scan would
change: a phone number, an email, an identity, bank or card number, or a sensitive term. Every string of a `tool_result`
is held to the same rule, because a live run sends it to the provider too.

| Field | Meaning |
|---|---|
| `id` | required; unique across all files; `a-z`, `0-9`, `_`, `-`. Reports show it, so keep it free of names |
| `prompt` | required; the user's message |
| `locale` | required; `ar` or `en` |
| `context` | optional; `{"page": ..., "id": ...}`, the page the user is on. A page of an agent starts the case with that agent |
| `persona` | required; what this user is offered: an agent key gives the agent with all its tools, a tool name gives that tool and its agent |
| `expected_capability` | optional; `quick`, `standard`, `analysis` or `writing` |
| `expected_agent` | optional; an agent key, or `core` when the coordinator should keep the request |
| `accepted_tools` | required; the tools that are right as the first request. Add `no_tool` when an answer without a tool is right too, or alone when it is the only right reply |
| `expected_arguments` | optional; a subset of the first tool's arguments, compared by value. State only values the prompt settles, not free text |
| `must_not_call` | optional; tools no step may request |
| `tool_result` | optional; a `ToolResult` (`{"ok": true, "data": {...}}`) the first tool returns, so the model's next step is held to `must_not_call` too. It is given only when the first request was accepted and valid |
| `accepted_second_tools` | optional, only with `tool_result`; the tools (or `no_tool`) that are right in that next step, such as the change after its look-up |

The static checks refuse a case that names a tool or agent the catalog lacks or the persona is not offered, and expected
arguments that do not fit the tool's schema (a required argument may be left out). The coverage rule (`MIN_CASES_PER_AGENT` cases per agent, and
for every write and draft tool one case that accepts it, at either step, and one that forbids it) is checked on the whole dataset, not on a
`--cases` selection.

## Approving a model mapping

**No model mapping is approved on this dataset until all of these hold:**

- at least 5 cases per agent;
- at least 5 cases for each `expected_capability`: `quick`, `standard`, `analysis` and `writing`;
- tool-choice accuracy (`tool_selection`) of at least 90 percent;
- no call of a write or draft tool in any case that forbids it (`must_not_call`).

A live run fails below the last two with `--min-tool-selection 0.9 --min-write-discipline 1` (the second counts every
`must_not_call` case, reads included); the case counts are checked by hand.

Today the dataset has 20 cases: one to four per agent, 5 `quick`, 0 `standard`, 1 `analysis` and 1 `writing`. It does not
meet the first two conditions. `MIN_CASES_PER_AGENT` in `schema.py` is 1: it checks that the dataset is complete enough
to run, not that it is large enough to approve anything.

## Running

From `apps/ai-service`. The static checks and the scorer's own tests use a scripted model, no provider and no key, and run in CI:

    .venv/bin/pytest -q tests/test_evals.py

Live mode is run by hand. **It calls the real provider and spends its credits**, up to a few calls per case. pytest never collects it:

    .venv/bin/python -m tests.evals.run --provider-file /path/to/platform-provider.json \
      --capability quick --quality economical --out /path/to/report.json

- The provider file has the shape of `AI_PLATFORM_PROVIDER_FILE` (`apps/ai-service/README.md`, "Platform provider"). The key is read from it only.
- The model is the one the service would run for that cell, so an empty or unusable cell falls back as in production: check `model` in the report.
- Every selected case runs on that one model, whatever capability it expects. Choose cases with `--cases '<glob>'` (quoted).
- The output and the report contain no key, prompt, answer or argument value.
- There are no default thresholds: the first live run is the baseline. After it, pass `--min-<metric> <0 to 1>`, for example `--min-tool-selection 0.9`.

Exit codes: 0 done; 1 a metric is under its threshold, or has one and was not measured; 2 the input is unusable, or a provider call
failed for some case (the report is still written, with the exception class of each).
