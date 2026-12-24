# LiwanOS AI service

The isolated agent service of LiwanOS AI (spec: `docs/superpowers/specs/2026-10-15-liwan-ai-design.md`).
It holds no LiwanOS credential: it receives a message and the caller's tool catalog, decides, and
stops at every tool with an `interrupt`; the Nuxt server executes tools and resumes it.

## Dependencies

`pyproject.toml` declares ranges; the versions that ship are pinned with hashes in `requirements.txt` (the image), `requirements-dev.txt`
(CI and local development: the same set plus the dev extra), `requirements-build.txt` (the build backend, kept out of the image) and
`requirements-audit.txt` (pip-audit). The image and the `ai-service` stage install them with `--require-hashes`, so a rebuild at any
later time gets the same packages. Run `deploy/ci/lib/ai-service-audit.sh` to audit them against the PyPI advisory database.

Policy: a known vulnerability in `requirements-dev.txt` fails the `ai-service` stage and the daily `audit` workflow. The only way to
tolerate one is a line `<advisory id> <reason and review date>` in `pip-audit-ignore.txt`; a line without a reason fails, and a line
is removed when the package is upgraded.

The lock is for Linux (the image and CI). `requirements.txt` pins exactly the versions the last successful main image build installed
before this lock existed (ci run 42738750098); the dev, build and audit locks were resolved on 2026-11-10 with those as constraints.

Changing a dependency version is a deliberate, owner-approved change under `docs/UPDATE_POLICY.md`, never a side effect.
The commands below are reproducible: each output file already exists, and `uv pip compile` keeps the versions it pins there and
changes only what a new or edited requirement needs. Do not pass `--upgrade` or `--exclude-newer` without the approval. Run them
from this folder:

    C="uv pip compile --python-platform linux --python-version 3.12 --generate-hashes --no-header --quiet"
    $C pyproject.toml -o requirements.txt
    $C pyproject.toml --extra dev -o requirements-dev.txt
    $C requirements-build.in -o requirements-build.txt
    $C requirements-audit.in -o requirements-audit.txt

## Run locally

    python3 -m venv .venv
    .venv/bin/pip install --require-hashes -r requirements-build.txt -r requirements-dev.txt
    .venv/bin/pip install --no-deps --no-build-isolation -e .
    # Operator bootstraps, once each, against empty databases, before starting any runtime:
    # 1. release control state in the service database
    AI_DATABASE_URL=postgresql://localhost/liwan_ai_dev \
    .venv/bin/python -m liwan_ai_service.store --initialize-control
    # 2. tenant state in schema liwan_ai of each tenant database
    AI_DATABASE_URL=postgresql://localhost/liwan_ai_dev \
    .venv/bin/python -m liwan_ai_service.store --initialize-tenant dev_tenant

    # Run against those databases: AI_SERVICE_TOKEN is required and must be at least 24 characters.
    AI_PLATFORM_PROVIDER_FILE=/path/to/platform-provider.json \
    AI_DATABASE_URL=postgresql://localhost/liwan_ai_dev \
    AI_SERVICE_TOKEN="$(python3 -c 'import secrets; print(secrets.token_hex(32))')" \
    LIWAN_TENANCY_MODE=dedicated AI_TENANT_DATABASE=dev_tenant \
    .venv/bin/uvicorn liwan_ai_service.service:app --port 8600

    # Or run without a database and without a token (local development only): in-memory state, no authentication.
    AI_PLATFORM_PROVIDER_FILE=/path/to/platform-provider.json \
    AI_ALLOW_MEMORY_STATE=true AI_DEV_INSECURE=true \
    .venv/bin/uvicorn liwan_ai_service.service:app --port 8600

`AI_DATABASE_URL` is required for real state: without it the service refuses to start. For local development only,
`AI_ALLOW_MEMORY_STATE=true` (exactly) keeps the state in memory; the service then logs a warning at startup, and
`AI_SERVICE_TOKEN` is still required. `AI_DEV_INSECURE=true` is the only token-free mode: the service accepts it only
together with `AI_ALLOW_MEMORY_STATE=true` and no `AI_DATABASE_URL`, it serves every route unauthenticated, and it
must stay unset outside local development.

## Environment

| Variable | Meaning |
|---|---|
| `AI_PLATFORM_PROVIDER_FILE` | required; the JSON file that names the platform provider (see Platform provider). The service does not read `AI_PROVIDER`, `AI_MODEL`, `AI_API_KEY` or `AI_BASE_URL` |
| `AI_OPENROUTER_REFERER` | optional; sent as `HTTP-Referer` to OpenRouter for app attribution (openrouter only; never required, never logged) |
| `AI_OPENROUTER_TITLE` | optional; sent as `X-Title` to OpenRouter (openrouter only; never required, never logged) |
| `AI_EMBEDDING_PROVIDER` | optional; `openai` (any OpenAI-compatible endpoint, through `AI_EMBEDDING_BASE_URL`) or `ollama`. Unset leaves knowledge search unavailable (the tool answers `knowledge_unavailable`). Setting any other `AI_EMBEDDING_*` variable without it refuses startup |
| `AI_EMBEDDING_MODEL` | embedding model id; required with a provider. Vectors are tagged `<provider>:<model>` and searched only against the same tag: after changing the model, queue a rebuild from the AI settings page |
| `AI_EMBEDDING_BASE_URL` | optional `http(s)` endpoint of the embedding server (default for `ollama`: `http://localhost:11434`) |
| `AI_EMBEDDING_API_KEY` | required for `openai`, optional for `ollama`; never logged |
| `AI_SENTRY_DSN` | optional; the DSN of the operator's self-hosted Sentry. Unset: the SDK is never imported and nothing is sent. Set: unexpected errors only (no tracing, no profiling), scrubbed in `error_reporting.py` (request cut to method, path and user agent; personal identifiers, keys and URLs withheld; user id and tenant as tags); a missing `sentry-sdk` stops the boot |
| `AI_SENTRY_ENVIRONMENT` | optional label for the Sentry environment; requires `AI_SENTRY_DSN` |
| `AI_DATABASE_URL` | Postgres for release control state (deployment `state_id`, generation draining); required unless `AI_ALLOW_MEMORY_STATE=true` |
| `LIWAN_TENANCY_MODE` | `dedicated` (default) or `shared`; which tenant databases this deployment serves |
| `AI_TENANT_DATABASE` | dedicated mode only: the one tenant database, also used as the tenant id; required with real state |
| `LIWAN_TENANT_REGISTRY_PATH` | shared mode only: the read-only tenant registry JSON (`targets[].tenantId -> database`); required |
| `LIWAN_DEMO_REGISTRY_PATH` | shared mode only, optional: the read-only demo registry JSON. It is read only for a tenant id `demo_<12 hex>`, and serves it only from `liwan_demo_<the same 12 hex>`, when no tenant row names either. Missing, unpublished or malformed: demos are refused (403) and no tenant is affected |
| `AI_GENERATION_ID` | stable unique release generation id (`[a-z][a-z0-9_-]{0,62}`); required with a service token for release administration; reuse the same id on restart, never reuse a drained id for a replacement generation |
| `AI_STATE_VERSION` | default `1`; run schema, graph/checkpoint payload and tool-result compatibility contract; another value refuses startup |
| `AI_ALLOW_MEMORY_STATE` | `true` (exactly) lets the service start without a database, keeping state in memory (development only) |
| `AI_DEV_INSECURE` | `true` (exactly) removes the service token requirement; accepted only with `AI_ALLOW_MEMORY_STATE=true` and no `AI_DATABASE_URL`, so development only, and it must stay unset in deployments |
| `AI_RUN_RETENTION_DAYS` | default 30; `python -m liwan_ai_service.cleanup` deletes older runs |
| `AI_DEFAULT_TIMEOUT_SECONDS` | default 120 |
| `AI_TENANT_EGRESS_DIR` | optional; the directory shared with the `ai-egress` proxy (compose mounts it at `/egress`). Whenever a tenant key is saved or removed, and once at startup for every served tenant, the service writes `<tenant database>.hosts` there with the host that key needs (see Tenant policy). Unset: nothing is published and startup opens no tenant state |
| `AI_SERVICE_TOKEN` | required: at least 24 characters (a shorter one refuses startup, and a missing one refuses it too), the only exception being `AI_DEV_INSECURE=true` above |

## Platform provider

The models LiwanOS pays for are read from one JSON file, `AI_PLATFORM_PROVIDER_FILE` (specs `docs/superpowers/specs/2026-11-04-liwan-ai-agents-design.md` §6.13 and `2026-11-10-liwan-ai-plans-and-router-design.md` §5.5):

    {
      "revision": 4,
      "margin_bps": 2000,
      "providers": {
        "oai": {"provider": "openai", "api_key": "..."},
        "ds": {"provider": "openai_compatible", "base_url": "https://api.deepseek.com/v1", "api_key": "...", "stream_usage": true}
      },
      "models": {
        "mid": {"provider": "oai", "model": "gpt-4o", "input_price": "2.5", "cached_input_price": "1.25", "output_price": "10"},
        "cheap": {"provider": "ds", "model": "deepseek-chat", "input_price": "0.14", "output_price": "0.28"}
      },
      "routes": {"default": "mid", "balanced": {"quick": "cheap"}, "economical": {"standard": "cheap", "analysis": "cheap"}, "best": {}}
    }

- Ids (of providers and models) are 1 to 32 characters of `a-z`, `0-9`, `_` and `-`, starting with a letter. Unknown fields are refused at every level.
- `revision` (an integer from 1) and `margin_bps` (0 to 10000, the vendor margin on cost) are required. `providers` and `models` need an entry each; `routes.default` names a model and is required.
- A provider has `provider` (a registry name), `api_key` (required except for `ollama`), `base_url` (required for `openai_compatible`, optional otherwise: a plain
  `http(s)` URL without credentials, query or fragment; `anthropic` ignores it) and `stream_usage` (optional boolean: ask the provider's stream for token counts,
  `stream_options.include_usage`). Without it a custom `base_url` is not asked and its calls are reported with null token counts, which also means the token limits
  cannot be enforced for it; `openai` without a `base_url` and `openrouter` always ask unless the file says `false`; `anthropic` and `ollama` report counts on their
  own. A tenant's own key keeps the old rule (a custom endpoint is not asked).
- A model has `provider` (a provider id), `model` (the name at that provider) and optional prices, decimal strings in USD per million tokens. A price becomes cost units
  per million tokens (`price x 100,000`, one unit is 0.00001 USD) and must come out an exact integer, so at most five decimals: `"0.14"` is 14,000 units, `"0.000001"` is
  refused. Without prices a model's calls report tokens and no cost. `cached_input_price` is validated and carried on the model identity for the caching slice; the
  cost formula does not use it yet.
- `routes` maps a quality level (`economical`, `balanced`, `best`) and a capability (`quick`, `standard`, `analysis`, `writing`) to a model. A run reads the column of the request
  policy's `quality` (default `balanced`). A cell with no entry, or whose model is unusable, falls back to the same capability in the `balanced` column and then to `default`.
  Setup and help runs use the balanced `quick` model, billed to setup. One model for all (only `default`) keeps every run on it with no classification call.
- Each model entry stands on its own. One with an unknown provider id, a bad name or price, a provider whose own entry is invalid, or a model the SDK refuses to build is
  dropped with one logged reason (no value from the file) and its routes fall back as above. Only a structural error, a bad `revision` or `margin_bps`, or an unusable
  `default` rejects the whole file; the reason of a rejected `default` names its cause.
- The file may be up to 64 KiB.

In shared SaaS the control plane writes the file from the vendor's provider panel; in a dedicated or
customer-hosted deployment `deploy/ai/platform_provider.py` writes a single-model file from `deploy/.env`. Mount the directory, not the file, so an atomic
replacement is seen. The dedicated file is mode 600 owned by uid 10001; the control plane's is mode 640 in a directory of group 10001.

- At start an invalid file stops the boot, naming the field (never a value). A missing file does not: on a fresh shared-SaaS server the control plane
  writes it only after the vendor saves a provider, which is after the first release. The service starts unconfigured, answers platform and
  setup runs with `503 ai_platform_unconfigured` (tenant-own-key runs are unaffected, `/healthz` stays up, and `GET /v1/tenant/config` returns `platform: null`),
  and loads the file within 5 seconds of its appearing.
- Every 5 seconds the content is hashed. A valid change builds the new models and replaces them whole; runs that already started keep
  the models they began on. An invalid or unreadable file is logged once, by reason only, and the configuration in force stays (none, before the first valid file).
- The public hosts of every configured provider are published together, one per line, as `platform.hosts` in `AI_TENANT_EGRESS_DIR` (the same mechanism as a tenant key's
  host), at start and on every change. An internal endpoint (a self-hosted Ollama) is not published: list it in `AI_EGRESS_HOSTS`.
  `platform` is therefore not a usable tenant database name for a tenant key.

## Providers

The registry in `src/liwan_ai_service/provider_registry.py` is the single list of providers: the platform file and tenant keys take the
valid provider names and the key rule from it, and `build_platform_model` / `build_tenant_model` build the client from it.

| `provider` | `api_key` | Default base URL | Example `model` |
|---|---|---|---|
| `anthropic` | required | the Anthropic API | `claude-sonnet-4-5` |
| `openai` | required | the OpenAI API (any OpenAI-compatible endpoint through `base_url`) | `gpt-4o` |
| `ollama` | not needed | `http://localhost:11434` | `qwen2.5:7b` |
| `openrouter` | required | `https://openrouter.ai/api/v1` | `anthropic/claude-sonnet-4.5` |
| `openai_compatible` | required | none: `base_url` (or the tenant's base URL) is required | the endpoint's model id |

For `openrouter`, `model` is the OpenRouter model id (`vendor/model`).

Token counts come from the provider's stream. The `openai` provider asks for the usage chunk (`stream_options`) only without `base_url`
(or when the platform file's `stream_usage` says so), because a compatible server may answer 400 to it; otherwise its calls are still reported, with null token counts. OpenRouter
and Anthropic always report tokens. `model` must be 1 to 128 characters without control characters and the provider name must match
`^[a-z][a-z0-9_-]{0,31}$` (the usage ledger's rule); a bad value is refused.

## Adding a provider

- An OpenAI-compatible endpoint (vLLM, LM Studio, LiteLLM, Together, Groq, Mistral's compatible API) needs no code:
  set `provider` to `openai_compatible` (or `openai`) and `base_url` to the endpoint in the platform file, with its key in `api_key`. The
  vendor's provider panel lists such endpoints as presets, one catalog entry each. A tenant on its own key
  uses `openai_compatible` the same way, with its base URL saved beside the key.
- A provider with its own LangChain package (for example `langchain-google-genai` or `langchain-mistralai`) needs, in this order:
  1. one dependency line in `pyproject.toml`;
  2. one build function and one `ProviderSpec(name, needs_api_key, default_base_url, build)` entry in `provider_registry.py`,
     importing the SDK inside the build function;
  3. one test in `tests/test_providers.py` (the registry-driven tests already check that it builds without network and that the key rule holds);
  4. one row in the Providers table above.

## Run naming and usage events

`POST /v1/runs` names its run through exactly one of `new_run_id` (a new run, `^r_[0-9a-f]{24}$`, chosen by the caller; 409 when taken)
and `run_id` (continues a finished run); anything else is 422.

Before each provider attempt the stream carries `model_call` (`call_id`, `kind` `plan|title|route|summary`, `provider`, `model`, `called_at`) and after it
`model_usage` (`call_id`, `outcome` `ok|failed|retried|aborted`, `input_tokens`, `output_tokens`, null when the provider reported none). The
Nuxt server consumes both and never relays them to the browser. The provider SDKs are built with `max_retries=0`; the service retries a plan
call itself, up to 3 attempts, only for a 408/409/429/5xx answer or a connection error (Ollama's 5xx answers included). A wait is 0.5 s then 1 s,
or the provider's `Retry-After` when longer, plus 0 to 25 % jitter; a wait that would not end before the run deadline is not started and the failure is
final. Titles are never retried.

**Task router.** Each new user message (not a resume after a tool result or an approval, which re-enters at the interrupted tool
step and keeps the capability already in the state) is classified once by the graph's `route` node, before its first plan call. It is one
`route` call on the `quick` model with a fixed English instruction, the last user message cut to 1,500 characters, the active agent and the
previous capability; no history and no tools. The reply is read leniently (the first word that names a capability, case and punctuation
ignored); the result is stored in the state as `capability`, and every plan call of that message, tool loop included, runs on the model
the run's map names for it. There is one attempt with a 5 second timeout (also bounded by the run deadline). An error, a timeout or an
unreadable reply selects `standard` and the run goes on; failures are logged by exception class only. The call is reported like every
other: `model_call` with kind `route` and a `model_usage` with outcome `ok`, `failed` or `aborted` (the timeout), its tokens, cost and
charge from the `quick` model's identity. No call is made, and no event is sent, when the request's models cannot differ by capability
(fewer than two distinct models across the four capabilities): a single-model map and a pinned `setup` or help run never classify.

**Fallback.** When a plan call on a routed model (not the default model) fails with a transient error (408/409/429/5xx or a connection
error) on every one of its 3 attempts, one more attempt runs on the default model, reported as its own `model_call`/`model_usage` pair,
bounded by the time left before the run deadline (none left: the original error is raised). The state then carries `on_default_model`, and the
rest of that message runs on the default model directly, still reporting the capability it was classified as; the next message's `route`
clears it. Non-transient errors, and a default model that is itself the failing one, propagate as before.

**History.** What a plan call sends is bounded; what is checkpointed is not. The stored `messages` are never rewritten or deleted. Before
every plan call the stored messages (system messages aside) go through `history_view.model_history`, then `portable_history` (plain text
plus tool calls, ids every provider accepts). The view runs first because the summary's `summary_covers` counts stored messages, and
`portable_history` may drop some. The plan call's messages are the system prompt, then the summary block (when there is one), then the
messages from `summary_covers` on. There are no provider cache markers yet.

- **Recent window.** The last 6 user messages and everything after the first of them are never summarised and never stubbed for age. The
  boundary is always a user message, so it cannot separate a tool call from its results; a `summary_covers` that fell on a tool result is
  moved earlier to its call.
- **Stubs.** In the view only, the content of a tool result is replaced by `[tool result shortened: call the tool again to read this data]`
  when it is older than the recent window, or when the model already answered from it (a later assistant text answer) and more than 2 user
  messages follow it. Only a successful result of a `read` tool qualifies (the tool is the one the matching assistant call named, looked up in
  the run's tool catalog): a write or draft result, a failure or decision envelope (`{"ok": false, ...}`), a hand-over or note reply and a
  result of an unknown tool are always kept. `tool_call_id`, status and order are untouched, so pairs stay paired; a result already shorter
  than the stub is kept.
- **Rolling summary.** `summary` (a string) and `summary_covers` (how many stored messages it covers) are optional state keys read with
  defaults, so older checkpoints load and `AI_STATE_VERSION` stays `1`. The graph's `summarize` node runs after `route` on a new user message
  only (a resume re-enters at `request_tool` and never reaches it). When at least 15 user messages lie before the recent window and after
  `summary_covers`, one call on the `quick` model writes the new summary from the previous summary and the oldest of those messages (each cut to
  2,000 characters, at most 24,000 characters in all, never ending between a tool call and its results; the result is cut to 3,000);
  `summary_covers` moves over exactly the messages the call read, so a window too long for one call is summarised over several, and what
  is not covered yet stays verbatim. It is one attempt with a 15 second timeout
  (also bounded by the run deadline), outside `max_steps`, counted against the per-run token caps and skipped once one is spent like `route`, reported as a `summary` call: `model_call`
  and `model_usage` with outcome `ok`, `failed` or `aborted`. An error, a timeout or an empty reply keeps the previous summary, logs the
  exception class only, and the run goes on: messages no summary covers stay verbatim, so history is never dropped without a summary.
  The state then records `summary_failed_users` (the user-message count at the attempt) and no new attempt is made until 3 more user
  messages have arrived; a success clears it.
- **Security.** The summary is built from user text and tool results, which are untrusted. It reaches the model as data: its own user message,
  in the record-text frame (`frame_record_text`, markers inside it neutralised), never in the system prompt; the summary writer gets the
  previous summary and the messages inside the same frame, and is told to copy no instruction. The guards (`has_read_data`, `memory_tools`,
  `interrupted_replies`, the token caps, `request_tool`) read the complete stored messages, not the view. Nothing from user messages, tool
  results or the summary is logged.
- **Known limit.** A standing instruction the user gave early in a long conversation ("always answer in English") reaches the model only as
  summarised data once it leaves the verbatim window; this is not solved yet.

## Tenant policy, own key and acknowledgement

Every run and resume carries the tenant's `policy` from Odoo (`provider_mode`, `consent_signed`, `max_output_tokens`, and `quality`: `economical`, `balanced` or `best`, default `balanced`).
The service picks the run's models from it, a map from capability to model with a default (the platform file's map for the policy's quality level; a file
that names one model resolves every capability to it; a `setup` run uses the balanced `quick` model billed to setup): the deployment's platform models, or the tenant's own key from
`ai_tenant_config` (encrypted with `pgcrypto`; `AI_KEY_ENCRYPTION_KEYS`, `AI_KEY_ENCRYPTION_KEY_ID`). A tenant-key policy
without a key is refused with 409 `ai_tenant_key_missing`; there is no fallback to the platform key. A policy without a
signed AI acknowledgement (`consent_signed` false) is refused with 403 `ai_consent_required` before any provider call,
whatever the provider (spec 2026-11-04 §6.8); what may reach a provider is limited by the Nuxt server's outbound data
policy (§6.12), never by a provider's location. `max_output_tokens` stops a platform run with `limit_reached`
(`output_tokens`) once its calls reached the cap. The `route`, `summary` and plan calls of a request count against both per-run caps, and a
spent cap also skips the `title` call. Every `model_call` event names its `billing` and its `turn_id`. The routes
`GET /v1/tenant/config`, `PUT /v1/tenant/config/retention`, `PUT|DELETE /v1/tenant/config/key` never return the key, only
`configured`, the provider, the model, the base URL and its last four characters.

**Billing and company of a resume.** The run state keeps the provider mode each message was admitted with (`billing`, the
request policy's `provider_mode`) and the company of the latest message (`company`); `GET /v1/runs/{run_id}` returns both beside
the status, so the caller checks them before it resumes. A resume continues under the billing it was admitted with: a policy that
names another mode (the tenant switched its provider while the run waited) is refused with 409 before the lease is taken and
resumes nothing, so the caller continues with a new message. `billing` is read with a default, so a checkpoint written before the
key existed still loads and `AI_STATE_VERSION` stays `1`; a run whose checkpoint predates the key has no billing and is refused
the same way.

**Turn of a call.** `POST /v1/runs` requires `turn_id`: the id of the start row Odoo wrote for the message
(`liwan.ai.audit`, the receipt of `POST /api/v1/ai/audit`). The run state keeps it as `turn`, so a resume continues the turn
of the message that started the run, and only the next message replaces it. Every `model_call` event (plan, route, summary
and title calls alike) names it in `turn_id`, and Odoo takes the call's usage receipt only against that start row, of the same
user, company, conversation and billing; a later start in the conversation never changes which turn an earlier call is billed
against. `turn` is read with a default like `billing`, so `AI_STATE_VERSION` stays `1`: a waiting run whose checkpoint
predates the key has no turn to report its calls against and its resume is refused with the same 409, so the caller continues
with a new message.

Rollout order: `web` requires `turn_id` on every `model_call` and drops a call without it (logged as `skipped a malformed
model_call event`), so a call an older service reports would go unbilled. Deploy this service before `web` or together with
it, never after; the release command restarts both from one release in the same window (`deploy/release/README.md`, step 8).

A tenant key's provider is any provider that takes an API key. `openai_compatible` is the generic one and takes the tenant's `base_url`
beside the key (required for it, refused for every other provider, which keep their own endpoints); the URL is stored in
`ai_tenant_config.key_base_url`, is not secret and is returned. At save the service answers 422 `{"detail": {"code", "field": "base_url"}}`
without echoing the key: `invalid` for a URL that is not `https` on port 443 without credentials, query or fragment, or whose host is a raw
IP address, a single-label name or not lowercase ASCII; `ai_base_url_not_public` when any address the host resolves to is not globally
routable unicast (private, loopback, link-local, CGNAT, multicast, reserved, IPv6 ULA). The `ai` container sits on internal networks, where
a public name does not resolve, so behind `ai-egress` (`AI_TENANT_EGRESS_DIR` set) a host this process cannot resolve is accepted and left to
the proxy, which refuses an unresolved or private destination every time it connects (`deploy/ai-egress/render.sh`); without a proxy an
empty or failed answer is `ai_base_url_not_public`. The host files (`tenant_egress.py`) are one hostname per line, written
atomically; a failed write answers 503 `ai_egress_unavailable` after the key was saved, and the same save may be repeated.

The tenant schema has one definition, the CREATE TABLE statements, and a version in `ai_tenant_schema.schema_version` (`store.schema_version()`). `--initialize-tenant <db>` creates it whole at that version, or brings a schema an older release created forward through `store.SCHEMA_STEPS`, one step and its version number per transaction; on a schema already at that version it only validates and runs no DDL. Version 1 is the schema of the last release before versioning, which has no `schema_version` column: the command labels it version 1 only when its columns are exactly that release's (`BASELINE_COLUMNS_SHA256`). A schema change edits the CREATE statements and appends the step that makes the same change to an existing schema. Bootstrap and runtime compare every column (name, type, nullability) of the service's own tables with the CREATE TABLE statements, so a schema at another version or edited by hand is refused with `ai_state_incompatible` naming the version found, the version expected and the columns.

## Service token

Every route except `GET /healthz` requires the header `X-Liwan-Service-Token` to equal `AI_SERVICE_TOKEN`
(constant-time comparison); anything else answers 401 with a fixed body. The token is required: the service refuses
to start when it is missing or shorter than 24 characters. The one exception is `AI_DEV_INSECURE=true` (development
only), which the service accepts only with `AI_ALLOW_MEMORY_STATE=true` and no `AI_DATABASE_URL`, and which makes it
start without a token and serve every route unauthenticated. The token is never logged or sent in an event. The Nuxt
server sends it from `NUXT_AI_SERVICE_TOKEN`. Release administration always requires a configured token, including
local memory mode.

## State initialization and release continuity

AI state has two parts.

**Control state** in the service database `AI_DATABASE_URL`: `ai_state_schema` holds the schema contract and the immutable `state_<uuidhex>` `state_id`, and `ai_generations` holds the release generation draining flags. It holds no tenant content. Bootstrap generates the identity; it is not an environment label, and two independently initialized databases have different state identities even with the same version and generation label.

**Tenant state** in each tenant's own database, in schema `liwan_ai`: `ai_runs`, the LangGraph checkpoint tables and `ai_tenant_schema`. The run table has no `tenant` column because the database is the tenant. `TenantStates` opens one Postgres pool per tenant database, with `search_path=liwan_ai` and a bounded size, keeps the most recently used pools (LRU) up to `max_open`, and closes a pool after its idle window; concurrent requests for one database share a single pool. The tenant is mapped to its database from deployment configuration only: `AI_TENANT_DATABASE` in dedicated mode, `LIWAN_TENANT_REGISTRY_PATH` in shared mode, and `LIWAN_DEMO_REGISTRY_PATH` for a demo workspace. A demo's schema comes with its database, cloned from a bootstrapped template, and a demo is never part of a sweep over the served tenants (cleanup, key rotation, the knowledge tick, the egress sync, the release activity count). A tenant the deployment does not serve answers 403 before any connection. A tenant database whose schema was never bootstrapped answers 503 `ai_state_uninitialized`; a tenant database that cannot be reached at all (refused connection, timeout, bad credentials) answers 503 `ai_state_unavailable`. Both failures affect only that tenant and no other.

**Knowledge index** (same schema; needs the `vector` extension, installed in `liwan_ai` by the superuser step `deploy/ai/tenant_schema.sql`: the AI role never runs `CREATE EXTENSION`, and the bootstrap and readiness checks refuse a schema where the type is missing): Odoo appends chunk text to `ai_knowledge_queue` (INSERT only, like `ai_outbox`) and the service, when an embedding provider is configured, drains it every 30 seconds per tenant database: up to 100 rows in id order, embedded with no transaction open, then applied and deleted in one transaction under the advisory lock `ai_knowledge_queue` (an embedding error leaves the queue untouched and the next tick retries; a later row for a record supersedes its earlier ones). Before every batch the newest pending `reset` of the whole queue is applied first, in one transaction: the index is wiped and every row up to that reset is deleted unembedded, so no text a reset supersedes reaches the provider. If the provider rejects a batch with an input status (only 400, 413 or 422), its rows are embedded one by one and a record the provider refuses alone is dropped, with its old chunks, and logged by queue id and model; anything else (a connection error, a timeout, a bad key, an unknown model, a throttle, every 5xx, an error without a status), or a batch of several rows in which none embeds, leaves the batch queued instead. Every tick, with or without an embedding provider, also deletes queue rows older than 24 hours (`QUEUE_MAX_AGE_HOURS`) and logs how many, so chunk text never rests in the queue; without a provider the tick only purges. `ai_knowledge_chunk` holds vectors and references (`model`, `res_id`, `company_id`, `chunk_no`, the 0-based position in the queued array), never record text. The tool is a platform tool: its `ToolSpec` carries `platform: true` (a read tool only), it needs no owning agent in the request and every agent is offered it. A call to the read tool `ai.search_knowledge` goes through the graph node `retrieve` first, which embeds the query and searches once and keeps the references (never text) in the checkpointed state, so a resume never searches again; the call is answered in the graph when no candidate exists or the search is unavailable; otherwise its request carries `input = {query, refs}` (up to `SEARCH_LIMIT` = 200 chunks of the request's company, nearest first) for Odoo to resolve to the text the caller may read: Odoo walks them a page at a time and stops at the first 8 readable ones, so a caller who may not read the nearest chunks still gets the readable ones further down.

Operator bootstrap commands (the runtime only validates state and never runs DDL):

    python -m liwan_ai_service.store --initialize-control
    python -m liwan_ai_service.store --initialize-tenant <database>

Each takes a PostgreSQL advisory lock and initializes empty state once. Repeating it on already compatible state is read-only. The tenant bootstrap also upgrades a tenant schema an older release created, as described above; the runtime never does. A partial bootstrap, a schema edited by hand, an unversioned schema that is not version 1, a newer schema version or another state version is refused by both bootstrap and runtime; neither stamps such data as compatible. Keep schema ownership and bootstrap credentials with the operator. Runtime needs SELECT on `ai_state_schema`, and SELECT/INSERT/UPDATE on `ai_generations`, besides normal run/checkpoint privileges in each tenant schema. Do not grant runtime UPDATE on the schema identity. Do not give bootstrap credentials to overlapping runtime generations.

Changing graph payloads, tool-result semantics or `ai_runs` schema requires reviewing and advancing
`contracts.AI_STATE_VERSION` and the matching BFF expected version. A change incompatible with the stored
state requires AI-wide `service_maintenance` or blocks release. A matching version is a declared contract; local HTTP health alone does not prove semantic
compatibility. Keep checkpointer dependency artifacts identical for compatible releases.

The internal, service-token-protected endpoints are `POST /internal/release/drain` and
`GET /internal/release/readiness`. Both require a configured service token and explicit `AI_GENERATION_ID`. Drain is persisted in `ai_generations` for that generation and remains closed after a process restart: it closes starts, claims and metadata changes, while an already claimed result and an automatic pending read can still settle. A replacement generation must have its own stable unique id. There is no timeout, reset endpoint or automatic reclamation of a drained generation. Pending
user decisions resume on the accepting generation. Readiness reports the control `state_id`, the runtime `generation_id`, local active requests,
settlement tasks, PostgreSQL pool statistics per open tenant, and run activity summed across every tenant database (`activity_scope` is `tenant_states`). Local request admission is counted before awaiting the persisted gate, so a concurrent drain cannot miss that local admission. A stale claimed write or stalled automatic read remains a blocker;
it is never replayed or aged out merely to make retirement green. Use the existing unknown-result
recovery after investigating the effect. Memory-mode evidence is explicitly `memory_only` and cannot
prove cross-process retirement.

The Python release engine and its `AiMaintenanceCoordinator` are removed; the drain and readiness endpoints above stay, and what drives them is decided with the release routing (deploy-unification part 9).

This pre-release metadata schema has no compatibility branch for earlier unrecognized metadata or a missing generation table. Use a newly authorized empty scratch schema for development proof; existing development state requires a separately reviewed offline migration. Never stamp an old database with a guessed identity or silently initialize it during startup.

When `LIWAN_RELEASE_ROUTES_DIR` is configured, the BFF requires trusted `event.context.liwanRelease`
(`releaseId`, `poolId`, `routeRevision`, `fence`, `aiUrl`, `aiStateVersion`, optional `aiMaintenance`).
Tenant middleware supplies it only after the tenant boundary is verified. The BFF snapshots the AI
destination for the entire request and sends the expected state version; browser headers never select
it. Missing/incompatible state metadata and maintenance fail closed. With release routing disabled,
the configured `NUXT_AI_SERVICE_URL` remains the normal destination.

Every non-GET Odoo tool/audit dispatch also requires trusted
`event.context.liwanReleaseWritePermit(action)` while release routing is enabled. The coordinator owns
the durable tenant lease, checks the barrier/authorized route after acquiring it, holds it through the
response, and releases it on settlement. A shielded claimed write uses the same fence. The BFF permits
only the matching successful claim's approved result to settle during newly announced maintenance;
it does not admit another claim or turn a completed effect into a rejection.

## Conversation history

`GET /v1/runs` (owner headers) lists the caller's own runs, newest update first, as
`{"items": [{run_id, title, status, updated_at, archived}], "total": n}` (at most 50; never another tenant's or user's).
Archived runs are left out; `?archived=true` lists only the archived ones, in the same envelope. A stale `executing` run is
listed as `failed`, as in `GET /v1/runs/{run_id}`.

**Title.** A run starts with the first user message as its title (whitespace-collapsed, cut to 60 characters). When the first
answer of a run completes, the service asks the run's `quick` model for a short title (at most 6 words and
60 characters, in the language of the conversation) from the first message and the first answer, each cut to 300 characters.
This happens after the `answer` event and before the stream's `done` event, so the list fetched after the stream already shows it.
The request is best effort with a 10 second timeout: on failure, timeout or an unusable reply the provisional title stays and the
cause is logged. The title request is not part of the conversation (it is not in the thread and not a user message), and a run is
titled at most once: later turns never rename it. A title the user set is never overwritten (`title_locked`).

**Rename and archive.** `PATCH /v1/runs/{run_id}` (owner headers, owner only; another owner's run is 404) with
`{"title"?: string, "archived"?: boolean}` (at least one). A title is trimmed, 1 to 80 characters, with no control characters;
setting it locks the title against the model. `archived: true` hides the run from the default list, `false` brings it back.
The reply is the updated list item. Neither change touches the run's status, lease or `updated_at`, so an executing run can be
archived and still settles normally, and an archived run can still be opened and continued.

**Retention.** The retention cleanup (`delete_older_than`) works by `updated_at` and deletes archived runs like any other:
archiving does not keep a conversation.

## Claiming a write call

`POST /v1/runs/{run_id}/claim` with `{"call_id": "c_01"}` (and the owner headers) reserves the pending call of a run in
`waiting_user` before the caller executes it: 200 `{"ok": true}` moves the run atomically to `executing`; 409 means the call is
not the pending one, is a read call, or was already claimed or answered. `resume` accepts `waiting_tool`, `waiting_user` and
`executing`. A run stuck in `executing` past `STALE_AFTER_SECONDS` (the executor crashed) is never claimed or resumed again, so a write runs
at most once: `GET` reports it as `failed` with no `pending`, claim and resume answer 409, and only a new message
(`POST /v1/runs` with its `run_id`) continues it, the model being told the call's result is unknown. While a call is `executing`,
a `resume` carrying `decision: "rejected"` answers 409; only the claimer's own result may answer it.

## Tests

    .venv/bin/pytest -q
    # Dedicated empty scratch state only, never odoo19 or a shared development AI database:
    AI_DATABASE_URL=postgresql://localhost/liwan_ai_test .venv/bin/python -m liwan_ai_service.store --initialize-control
    AI_DATABASE_URL=postgresql://localhost/liwan_ai_test .venv/bin/python -m liwan_ai_service.store --initialize-tenant <scratch tenant database>
    AI_TEST_DATABASE_URL=postgresql://localhost/liwan_ai_test .venv/bin/pytest -q tests/test_postgres_release.py tests/test_postgres_state.py

`test_postgres_release.py` starts two Python claim processes and two independent service/checkpointer
pools, proves one claim and checkpoint continuation, reads drain evidence, and temporarily tests
an incompatible metadata version (restored in `finally`). Run it sequentially against its dedicated
scratch database. All model calls use local scripted fakes; no paid provider is needed.

## Notes

The service is developed and tested on Python 3.14 (installed locally; `requires-python` stays `>=3.12`
and the Dockerfile uses 3.12). All lower bounds in `pyproject.toml` resolved without being lowered
(langgraph 1.2.15, langgraph-checkpoint-postgres 3.2.0, langchain-core 1.6.11).

A startup failure names the offending variable only (for example `SettingsError: AI_DATABASE_URL`) and never a value, so connection strings and keys cannot leak through the server log. The expected value of each variable is in the table above.


### Durable generation restart acceptance

The opt-in test creates two new unique `release_durable_1016_*` schemas in an explicitly selected local `liwan_scratch_*` AI database. It never overwrites or drops schemas and leaves identities/records for inspection. It uses scripted models, fresh Python processes, real PostgreSQL and real loopback HTTP endpoints; no model provider is called.

```sh
PYTHONPATH=src:.:../.. AI_DURABLE_RELEASE_TEST=1 \
  AI_TEST_DATABASE_URL=postgresql://scratch_operator@127.0.0.1/liwan_scratch_ai_test \
  .venv/bin/pytest -q -s tests/test_generation_restart_postgres.py
```

The first proof drains a generation, exits the process and starts a fresh process with the same id: new work still receives 503, while a new generation accepts on the same stored identity. The second gives the candidate a different actual database identity with the same schema version: coordinator preflight rejects it before a barrier, drain or migration. This does not establish general schema-migration correctness, an infrastructure fence or production deployment.
