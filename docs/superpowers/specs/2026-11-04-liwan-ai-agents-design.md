# LiwanOS AI agents: tenant-contained state, memory, knowledge and per-app agents

> Status note, 2026-12-19: implemented on `main` in `odoo-addons/liwan_ai/` (agents, memory, knowledge, per-app agents), so the "awaiting review of this document" line below is historical. Section 6.8's monthly limits were superseded by the prepaid balance in the [2026-11-10 plans and router design](2026-11-10-liwan-ai-plans-and-router-design.md). References to the removed `deploy/provision.sh` are historical.

Status: design approved in discussion with the owner on 2026-11-04; awaiting review of this document. Amended 2026-11-05 by the owner: provider freedom, one acknowledgement and the outbound data policy (§6.8, §6.11, §6.12). Amended 2026-11-06: platform provider panel, free help agents (§6.13–6.15).
Builds on: [2026-10-15 LiwanOS AI design](2026-10-15-liwan-ai-design.md) (phase 1, merged). This document amends that spec where stated in §11; the amendments are applied to the 2026-10-15 file in the same change that implements them, so one reference stays authoritative.

## 1. Intent

LiwanOS AI moves from one chat assistant to a set of agents that know the company and each employee:

- a **specialized agent per application** (projects, HR, CRM, ...), each with its own instructions and tools;
- a **core setup agent**, free for every customer, that helps configure the system and every application's settings;
- **long-term memory** of the company's identity and style and of each employee's way of working;
- **knowledge retrieval (RAG)** over the company's records, so an agent answers from real data.

Why: every company has its own identity and tone, and every employee their own style. An agent that forgets everything between conversations, or knows only one application, cannot serve that. The setup agent lowers the cost of onboarding a customer, which serves the product goal of reducing the total cost of running a company.

A second driver is tenant isolation. Today the AI service keeps all tenants' conversations in one shared Postgres database in the shared SaaS model, separated only by a `tenant` column in application code. That contradicts the architecture rule in `AGENTS.md` ("database-per-tenant, no shared-database tenant layer"). This design fixes it before memory and RAG add more tenant data to the service.

## 2. Goals

1. All AI state of a tenant (runs, checkpoints, memory, RAG index) lives inside that tenant's own database.
2. The AI never reads Odoo tables directly. All company data reaches a model only through named tools executed by the Nuxt server with the user's own session.
3. An agent never sees more than its user can see in the UI; it may see less.
4. Company administrators control every agent from settings, within fixed platform limits, enforced on the server.
5. A new application joins the AI by declaring one file; nothing else needs to remember to change.
6. Employees can trust that their administrator does not read their conversations.

## 3. Non-goals

- Agents acting in the background without a user session (reminders, daily digests). Later phase; it needs a different authorization model.
- A shared knowledge layer across tenants.
- Replacing LangGraph, the tool executor or the claim-before-write flow of phase 1.
- Payroll operations through AI.

## 4. Anti-goals (a failure even if it works)

- Any path by which one tenant's data, memory or index can be read under another tenant.
- An agent setting that can widen what a user may see or do.
- A permission check that exists only in the model's instructions.
- Copies of company record text accumulating in the AI schema.
- Any model provider receiving a tenant's data before that tenant signed the current AI acknowledgement (§6.8).
- Any model provider receiving data that the outbound data policy blocks (§6.12), whoever's provider or key it is.

## 5. Current state (verified 2026-11-04)

- `liwan_ai` (rank 3): tool registry `liwan.ai.tool.registry`, audit `liwan.ai.audit`, usage `liwan.ai.usage`, routes `/api/v1/ai/{tools,audit,usage}`, capability `ai.use`, features `ai.enabled`, `ai.messages.monthly`, `ai.tool_calls.per_run`. No `sudo()`.
- `liwan_pmo_ai`: the only tool provider (4 read, `pmo.update_task_state` write_light, `pmo.draft_project` draft).
- Nuxt `server/utils/ai/*`: runs the tools with the request cookie; counts the message before reaching the service.
- `apps/ai-service`: FastAPI + LangGraph; one Postgres database per deployment (`ai_runs`, LangGraph checkpoint tables keyed by `run_id`); owner from `x-liwan-tenant`/`x-liwan-user`; `AI_SERVICE_TOKEN` optional (service accepts any caller when unset, `service.py:395`); provider, model and key are deployment-wide environment variables.
- `deploy/provision.sh:141-145` revokes CONNECT on every tenant database from the `liwan_ai` role.

## 6. Decided architecture

### 6.1 AI state inside the tenant database

- Each tenant database gets a schema `liwan_ai`. Every table holding tenant content moves there: runs, checkpoints, memory, RAG index. The run table loses its `tenant` column: the database is the tenant.
- Release control state that holds no tenant content (`ai_state_schema` with the deployment `state_id`, and `ai_generations` draining flags) stays in the small service database `liwan_ai`, so the blue/green release coordinator keeps one `sharedStateId`.
- The service maps a tenant to its database from the deployment, never from a request: dedicated reads one `AI_TENANT_DATABASE`; shared reads the same read-only tenant registry the guard and Nuxt read (`LIWAN_TENANT_REGISTRY_PATH`, `targets[].tenantId -> database`). An unknown tenant is refused.
- Postgres role `liwan_ai`: CONNECT on tenant databases; USAGE and CREATE on schema `liwan_ai` only; no privilege on `public` or any Odoo table. This replaces the CONNECT revoke in `provision.sh`.
- The service selects the connection by `owner.tenant` (database name validated against a strict pattern; never interpolated unvalidated), with `search_path=liwan_ai` and a bounded per-database pool that closes idle connections.
- Migrations, the blue/green release fencing and the retention job run per tenant database.
- Dedicated and sovereign deployments: the same code with one database.
- Consequence: tenant backup, restore and deletion include AI state with no separate path.

### 6.2 Access to company data

- Only through tools in `liwan.ai.tool.registry`, executed by the Nuxt server with the caller's cookie; Odoo applies capabilities, record rules and the current company.
- Tool kinds stay as in phase 1: `read` runs directly; `write_light` runs only after the user approves in the chat; `draft` prefills the real page and the user submits and attests.
- **Confirmation card (2026-12-20):** the card is the user's consent, so Odoo writes its sentence and the names and current values in it come from Odoo, never from the model's text. A `write_light` or `draft` descriptor declares `preview`: the name of a `_liwan_*` method of `liwan.ai.tool.registry`, defined in the owning addon, that takes the validated input and returns `{ar, en}`, reading with the caller's own environment (record rules and company apply, no `sudo()`). Registration refuses a write or draft without a callable preview and a read that declares one. `preview` is not part of the tool's wire shape. `POST /api/v1/ai/tools/preview` (body `{tool, input, mode?}`, answer `{summary: {ar, en}}`) has the gates of the catalog: a tool outside the caller's catalog for that mode, or a read tool, is 404 `not_found`; an input that breaks the tool's `input_schema` is 422 `invalid`. A read tool has no preview call: its card shows its catalog description. A record the caller cannot read, one that is missing and one of another company get the same sentence, which names the record by its number only. A task is named by its name, number and project (the project read as the caller; one the caller cannot read is left out), so tasks with the same name stay distinct. Text quoted from a record or from the model's input is shown as one line: control and format characters (bidi overrides, zero-width marks) are dropped, except a joiner between letters; the sentence's own quote characters are swapped for look-alikes so the value cannot close its quote; it is cut to 80 characters and wrapped in direction isolates; text with nothing visible left falls back to a plain wording that names no value.

### 6.3 Knowledge retrieval (RAG)

- The index in `liwan_ai` stores vectors and record references only (`model`, `res_id`, `company_id`, chunk number). It never stores record text.
- Query flow: the service finds candidate references by vector similarity; the Nuxt server sends them to an Odoo route (e.g. `/api/v1/ai/knowledge/resolve`) with the user's session; Odoo returns chunk text only for records the user can read, rebuilt from the source record; the model sees only those.
- Indexing: Odoo emits change events for indexed sources; the service chunks and embeds with the tenant's provider (local embedding model in sovereign deployments). Deleting a record deletes its vectors. Permission changes need no reindex.
- Which models are indexable is declared by each application (§6.6). Fields behind `hr.payroll.*`, bank data and private contact data are never indexed.
- Requires the `pgvector` extension in the deployment's Postgres image (to verify before work starts).

### 6.4 Memory

- **Employee memory:** the employee's style and preferences, keyed by tenant and user, in `liwan_ai`. Only that employee sees it; the employee can view and delete it. Contains references, never record copies.
- **Company memory:** identity, tone, terminology, per company inside the tenant. Proposed by agents, used only after an administrator approves it.

### 6.5 Agents

- New `liwan.ai.agent.registry` (composed through `super()` like the tool registry). Each agent: key, owner addon, instructions, its tools, RAG sources, sensitive fields.
- Each application registers its agent, tools, RAG sources and sensitive fields inside its own addon, in the `liwan_api` registries (`liwan.ai.tool.registry`, `liwan.ai.knowledge.registry`), without depending on `liwan_ai`. No AI bridge remains, keeping R3.
- **One smart conversation (owner decision 2026-11-04):** the user talks to one conversation, in `/ai` and in the header sheet. A router inside the run picks the specialist agent for each request and hands over between agents automatically within the same run; the user does not choose an agent. The current page is a routing hint, not a restriction. Each specialist uses its own app's tools plus the read tools of other apps the user can use; a write in another app is performed by that app's specialist after the same approval. The monthly message limit counts user messages, not agent turns.
- Agents and their tools exist only for applications the tenant has enabled (`<app>.enabled` entitlement); a disabled application contributes no agent, tool, setting or RAG source.
- **Settings registry (owner direction 2026-11-04):** a new registry where each application declares its settings (key, type, allowed values, default, scope, impact text, required capability), composed through `super()`. A selection setting also declares `option_labels`, an `{ar, en}` label for each of its options, which the confirmation card shows in place of the option key. An integer setting may declare `display`: a `scale` (a power of ten the stored value is divided by) with its `unit` `{ar, en}`, and `zero`, what a value of zero means (`{ar, en}`, or `'plain'` for a plain zero). An integer setting whose minimum is zero must state `zero`. The card shows the value in that unit without rounding (for example `5.00 USD`, never fewer digits than the value has) and the label for zero (for example "no ceiling"). Only enabled applications appear. The first release covers the applications that declare; the rest join as they are touched, and `tools/new_app.py` generates the declaration.
- **Setup agent** (`core.setup`, owned by `liwan_ai`): reads the settings registry of the enabled applications, proposes changes showing current value, new value and impact, and applies a change only after approval by a user holding that setting's capability. Roles and permissions: proposes only, never applies. Always runs on the platform provider, outside package message and token limits, against a vendor-managed budget; on the local model in sovereign deployments.

### 6.6 One file per application

A new application declares, inside its own addon: its agent, its tools, its RAG sources and its sensitive fields. `tools/new_app.py` generates the agent with one read tool and a ready test proving that a user without the capability neither sees nor runs the tool. A CI check fails on a tool without a registered capability, a route that does not exist, or a sensitive field appearing in a `result_summary`.

### 6.7 Control: two layers

**Platform constants (code, not settings):**
- never beyond the user's own permissions; never another tenant;
- no delete tools; no granting roles or permissions;
- no individual payroll, bank accounts or private phone numbers;
- every write needs a human approval; when any content from an external source (a customer message, an uploaded file, an inbound email) is in the run's context, every write tool needs approval regardless of the administrator's per-tool setting;
- the AI never executes code; if code execution is ever added, it runs only in a per-run isolated sandbox (gVisor or Firecracker class) with no network and no database access, destroyed after the run;
- administrators see agent actions (tools called, approvals, changes), never conversation text; employees are told so in `/ai`.

**Administrator settings (can only narrow), per agent:** enabled; which roles may use it; each tool: allowed, read only, needs approval, off; RAG sources; memory on/off; style instructions; monthly messages per user within the package; sensitivity switches (payroll aggregates for payroll-capable users, project finance visibility). General: provider, model, retention.

Enforced on the server: tools turned off are never sent to the model and are refused by the executor if requested. Managed by a new capability `ai.settings.manage`; every change is audited. Scope: enablement, provider, limits and privacy per tenant; style, identity and company memory per company.

### 6.8 Provider, acknowledgement and cost

- Per tenant: platform provider (default) or the tenant's own key. The key is written encrypted into the tenant's `liwan_ai` schema with a deployment encryption key, write-only (only `configured` and the last 4 characters are returned), set through a Nuxt route that first checks `ai.settings.manage` in Odoo. A failing tenant key is reported; the service never falls back silently to the platform key.
- **Any provider (owner decision 2026-11-05):** a tenant on its own key may use any provider, not only the ones the registry names today. Besides the named providers, the registry offers one generic OpenAI-compatible provider configured by a base URL and a key. Liwan does not review the tenant's provider or its terms; the tenant's choice and its contract with that provider are the tenant's responsibility. Which provider runs the platform option remains an operator choice.
- **No residency setting (owner decision 2026-11-05, replaces the 2026-11-04 residency decision):** what protects the data is the outbound data policy (§6.12), applied the same way to every provider, so a provider's processing location no longer changes what a tenant may do. The "inside the Kingdom / outside" setting, the per-provider `location` and the location badges are removed from the code and the UI, not kept beside the new policy.
- **One signed acknowledgement (owner decision 2026-11-05):** the AI, including the free setup agent, stays off for a tenant until an authorized user signs the current acknowledgement. It keeps the existing mechanism (`liwan.ai.consent`: signer, time, text version and its hash; revocable at any time, revoking stops every run at once; a new text version needs a new signature). One text covers the platform provider and the tenant's own key alike. It states, in legal form:
  - the roles: the tenant is the data controller, Liwan a processor, the model provider a sub-processor chosen by the tenant (own key) or by the operator (platform);
  - what is sent, for what purpose, and to which provider;
  - what is never sent and what is replaced before sending (§6.12), enforced on the server and not as a promise;
  - the other safeguards: database per tenant, egress allowlist, audit of every action, retention limits;
  - the tenant's duties: a lawful basis for the processing, informing its employees and customers in its privacy notice, and keeping its users from typing sensitive data into the conversation;
  - the liability disclaimer: Liwan is not liable for the provider's processing of what it receives, nor for data a user types into the conversation by hand. The disclaimer allocates liability between Liwan and the tenant; it does not remove Liwan's own duties as a processor under the PDPL, which the enforced policy is what fulfils.
- Sovereign deployments that run only their local model still sign the same acknowledgement; its provider section names the local model.
- **Read-only tenant (expired, or suspended for non-payment).** The tenant keeps what is a read or its own bookkeeping, and loses what spends or changes:
  - kept: the assistant page `/ai` with the conversation history and the caller's own notes (the web app reads `ai.use` at read level), the tool catalog, and the audit rows of a run the tenant may still make;
  - kept: the AI settings page (`/settings/apps/ai`), which opens for a holder of `ai.settings.manage` while `ai.enabled` is readable, and reading the company notes (`GET /api/v1/ai/company-memory/authorize`). Company notes belong to one company: both authorize routes need `ai.settings.manage` in the session's own company, so a grant held only in a branch below does not open the notes of the company above;
  - kept: withdrawing the acknowledgement (`POST /api/v1/ai/consent/revoke`), by any settings manager of the root company and not only the signer. It drops the knowledge index state as in an active tenant. A revocation is one-way: `liwan.ai.consent` accepts one write, the revocation of a live row, and nothing clears or restamps it afterwards. That write and the index reset it causes are the only ones of the consent and the knowledge index state that pass the read-only fence (a pass set by `liwan.ai.consent.write` around them), for a read-only tenant, seat or branch alike; a signature is a tenant write and is refused in each (403 `tenant_read_only`, `user_read_only` or `branch_read_only`). A rebuild of the index (`POST /api/v1/ai/knowledge/rebuild`) is a write too: `_liwan_rebuild` asks the fence for the session's company before it queues its reset in plain SQL, so a read-only tenant, seat or branch queues none even when no cursor or pending row is left to delete;
  - refused with 403 `tenant_read_only`: a paid assistant message and a setup run, started or resumed (the audit row that starts either, and the Nuxt pre-run check before a start or a resume, which reads `read_only` of the run policy in `GET /api/v1/ai/tools`), a help message while the help agent has no tool for the caller (§6.13), any tool audit row but one of the help agent's own tools in a help conversation the caller started in this company, renaming or archiving a conversation (`PATCH /api/ai/runs/{id}`, refused by the Nuxt server before the AI service stores it), deleting the caller's own notes (`DELETE /api/ai/memory` and `/api/ai/memory/{id}`, refused by the Nuxt server the same way), signing the acknowledgement, every settings change (`PATCH /api/v1/ai/settings`, the agents, the tenant key and retention), and approving or deleting company notes.
- **Read-only seat or read-only branch in an active tenant.** The same split holds for a caller whose seat is read-only (403 `user_read_only`) or whose current company is a read-only branch (403 `branch_read_only`): no paid assistant message or setup run starts or resumes, and the trail takes only the free help run (its `help` message and its own tools' rows in a help conversation the caller started in this company). `liwan.ai.audit.create` asks the platform's read-only fence (`write_refusal`) before the insert and refuses with the fence's own code; the run policy names the same code in `read_only`, so the Nuxt pre-run check refuses a resume the same way. Only the help trail the model admitted passes the fence, through a context token it sets around its own insert, and the limit warning that trail triggers, around whose delivery the bridge `liwan_ai_notify` sets the same token; the platform's generic `own` allowance does not cover `liwan.ai.audit`.
- **Receipts of calls already made.** A model call that was made is always charged, whatever the tenant's state became before its receipt arrived. `POST /api/v1/ai/usage/service` carries no feature gate of its own and passes the tenant lifecycle guard, a full suspension included. The start row is the message row that started the run in `liwan.ai.audit`: the user's own session writes it before the AI service is asked, and only while that run is allowed (a paid `message` needs a tenant that may write, the package and the balance). It proves admission, an allowed run of that user in that company and billing; it does not prove that a particular call happened or what it cost. The server stamps the start row's `billing` (a column of `liwan.ai.audit`, set on message rows only): a `message` row takes the tenant's provider mode at that moment (`platform` or `tenant_key`), a `setup` or `help` row takes `setup`. The call ids, tokens and amounts are the recorder's (the AI service's events, reported by the Nuxt server with the tenant's derived credential) and are trusted as before the start check existed. The batch's user must still be an internal user of the batch's company (`_liwan_ai_record_for`; a deactivated account still counts, so a leaver's calls are recorded), so a user who has lost membership of that company has their late receipt refused with 422 on `user_id`. Every receipt is bound to its own turn (owner decision 2026-11-30): the start row is the turn, `POST /api/v1/ai/audit` answers its `id`, the Nuxt server sends that id to the AI service as `turn_id` when it starts the run, and the service keeps it in the run state, so a resume continues the same turn and only the next message starts another. Every `model_call` the service reports names its `turn_id`, and the Nuxt spool forwards it unchanged. Every receipt row, in every tenant state, is then admitted only when its `turn_id` names a start row (a `message`, `setup` or `help` row) of the same user, the same company and the same conversation (the run id), whose `billing` is the receipt's billing (the service's statement of the provider that ran the call, trusted like its tokens and amounts). No time window is involved: a later start row in the conversation (another message, a provider switch while a run waited for an approval, a resume that writes no audit row) never changes which turn an earlier call is billed against. So a call of a turn started on the tenant's key is never charged to the balance as `platform`, and a free agent's call is never billed to the package. A row whose turn is missing, unknown, a tool row, another conversation's, user's or company's, or of another billing is refused with 422 `not_found` on its `turn_id`; the web spool keeps it until its age bound and sends the other rows. The turn proves admission and is not stored on the usage row. A call is recorded once (one row per user, conversation and call id). There is no per-run cost bound to check: the run reserve (`RUN_RESERVE`) is a reservation, not a ceiling. The usage row and the running total `ai_paid_total` are both recorded, and the empty probe sent before a run still requires the assistant as the policy has it now.
- **A run resumes in the company and under the billing it was admitted with.** The AI service continues a waiting run from its checkpoint, in the company of the run's latest message (`company` of `GET /v1/runs/{id}`, kept on the Nuxt server and never sent to the browser), while the resume runs the tool, writes the audit row and reports the usage in the session's company. A session switched to another company has no start row there to bill the resumed calls against, so `POST /api/ai/runs/{id}/resume` refuses it with 409 `run_company_mismatch` before any audit row, claim, tool call or service request, and the page asks the user to switch back to that company. A switch during the request is caught by Odoo: the Nuxt server pins the company the request's first `GET /api/v1/me` answered and sends it as `x-liwan-expected-company-id` on every later Odoo call of that request (the tool call, the audit rows, the catalog), whether or not the browser stated one, and Odoo refuses a call whose stated company is no longer the session's with 409 `request_context_changed`. A refused read or draft approval resumes nothing; a claimed write that Odoo refused this way is reported to the service as a failed result, because a claimed call is always settled. The usage report goes by the recorder's credential and names the run's user and company itself. The billing is held the same way: the service keeps the provider mode of the run's latest message (`billing` of `GET /v1/runs/{id}`, also kept on the Nuxt server), the Nuxt server refuses a resume whose current policy names another one with 409 `run_billing_changed` before any tool, audit or service write, and the service refuses such a resume with 409 too. A tenant that switched its provider while a run waited continues by sending a new message, which is a new admitted turn under the new billing with its own start row. A new message is held to the billing of its own start row the same way: the start row `POST /api/ai/runs` sends to `POST /api/v1/ai/audit` names in `expected_billing` (required on a `message`, `setup` or `help` row, refused on a tool row) the provider mode of the policy that request read, which is the one it sends the service. Odoo compares it with the billing it is about to stamp, in the transaction that stamps it, and refuses with 409 `run_billing_changed` when the provider was switched in between, before any quota is counted and before the row is inserted: the refused start writes no row, spends no message and holds no reserve, and the service is never asked. The page asks the user to send the message again. A message sent while the conversation's run is still going is written as its own start row and then refused by the service (the run is not finished); that row never takes over the run in flight, whose calls keep naming their own turn, so no refusal of its own is needed for billing. A run checkpointed before the turn was kept has none, and the service refuses its resume with 409 like a billing mismatch; the user continues with a new message. A new message in the conversation from the other company is likewise a new admitted turn there.
- Monthly token limit `ai.tokens.monthly` and a per-run output token cap, on the platform provider only; checked before a run starts (a tenant may exceed by at most one run). Tenants on their own key keep the message limit only.

### 6.9 Other decided policies

| Topic | Decision |
|---|---|
| Service token | `AI_SERVICE_TOKEN` mandatory outside explicit development mode; compose fails without it; `deploy/provision.sh` generates it (and `AI_DB_PASSWORD`) into `deploy/.env` (mode 600) when empty, never prints it, never rotates an existing one. One token per deployment, shared by Nuxt and the AI service; it is not a tenant identity |
| External channels (WhatsApp, email) | Per channel setting; default "draft only": the agent prefills the channel page, the employee sends |
| Employee leaves | Employee memory deleted at once; conversations after a configurable period, default 30 days |
| Monitoring | Short dashboard: usage per agent and user, bell alert at 80% of a limit, most used tools; actions only, no text |
| Chat attachments | For the conversation only, deleted with it, never in RAG; saved to a project or documents only on the user's request through that app's flow and permissions; type and size limits per tenant; scanned for malware before any use (see §9) |
| Multiple companies in one tenant | Enablement, provider, limits, privacy per tenant; style, identity, company memory per company |

### 6.10 Calls made by the design author (owner to check)

- **Schema bootstrap:** a privileged provisioning step (`deploy/provision.sh` and the operator `tenant.create` in `tools/liwan_cli/operator.py`, never the control plane) creates schema `liwan_ai` and its grants (and later `pgvector`), then runs the service's explicit operator bootstrap for that database. The runtime keeps its existing rule: it validates state and never runs DDL. The retention job and release readiness iterate the tenant databases from the same tenant directory the service uses.
- **Indexing identity:** Odoo builds index text with a dedicated technical user that holds read ACLs on the declared indexable models only; no `sudo()`. Only fields an application declares indexable are sent. Embedding calls obey the outbound data policy (§6.12) like chat calls, and no blocked field is ever declared indexable. Implemented in phase 5 (2026-11-06): the technical user `liwan_ai.user_ai_indexer` stays inactive, cannot be reactivated or given a password, and holds only the read capabilities each source declares (`indexer_capabilities`), computed while it runs as itself; chat attachments stay out of phase 5 until the platform malware scanner exists (§9).
- **Odoo to service events:** one durable outbox in the tenant database (`liwan_ai` schema), written by Odoo and drained by the service, carries both index changes and user deactivation; employee memory deletion uses it.
- **Encryption key:** an operator secret per deployment, versioned; each ciphertext stores its key id; rotation re-encrypts; restoring a tenant needs the matching key version, documented in `deploy/OPERATIONS.md`.
- **Setup agent budget:** a per-tenant monthly limit `ai.assist.monthly` in the feature registry, set by the vendor through the package and counted in the tenant database (no control-plane dependency, R5). In `non_saas` it runs on the local model with the same per-tenant limit.

### 6.11 Network egress (owner decision 2026-11-04)

- Finding: in the dedicated compose the `ai` container sits on the default network and can reach any internet host; in the shared compose it sits on internal networks only and cannot reach an external model provider at all.
- Decision: the `ai` container is on internal networks only in every deployment. All outbound traffic goes through an open-source forward proxy (`ai-egress`) that allows HTTPS CONNECT only to an explicit host allowlist (the configured provider hosts) and denies everything else, with each denial logged by host. The AI service uses it through `HTTPS_PROXY`; a local model host (Ollama) is reached on the internal network and listed in `NO_PROXY`.
- A tenant's own provider host (§6.8) joins the allowlist only from its saved key settings and only when it is an `https` URL whose host resolves to public addresses; private, loopback, link-local and internal service addresses are refused, both when saved and when the proxy connects. Implemented 2026-11-06: the AI service validates the base URL when the key is saved (https, port 443, no credentials, a host name, never a private resolved address) and publishes the key's host as one file per tenant database in a volume shared with `ai-egress`; the proxy reloads on change and denies a private destination at connect time. A host this process cannot resolve (Docker internal networks resolve no public name) is left to the proxy's connect-time check.
- Security layers, broad to narrow: server (restricted containers), network (egress allowlist), AI service (mandatory token), data (database per tenant, `liwan_ai` schema), tools (user session and approval), model (proposes only). Governance (agent settings, action audit, limits, kill switch) spans all layers.

### 6.12 Outbound data policy (owner decision 2026-11-05)

What may reach a model provider, the same for every provider and every key. Enforced on the server; no setting, agent or role can loosen it.

| Data | Treatment |
|---|---|
| PDPL sensitive data: health (including mental health, treatment and health services), biometric, genetic, credit, religious, intellectual or political belief, racial, ethnic or tribal origin, security and criminal data, data revealing unknown parentage | Never sent |
| National ID and iqama numbers, and official ID documents and their copies | Never sent |
| IBAN and bank account numbers | Never sent |
| Per-person salary and compensation (stored fields and payroll records) | Never sent |
| Mobile numbers and email addresses | Replaced with tokens before sending |
| Names | Sent |

- **Tokens:** the Nuxt server replaces each phone number and email with a token `[phone:…]` / `[email:…]` that carries the value encrypted (AES-256-CTR under a synthetic IV that also authenticates it, so one value always gets the same token) with keys derived from `NUXT_AI_TOKEN_KEY` (a secret only the Nuxt server holds) and the run's tenant and user, so a token restores only for the person it was issued to and one value gets different tokens for different owners. No map is stored: neither the AI service nor the provider can read a token, and the server restores the real value wherever it comes back (the streamed answer, piece by piece; a tool call's input and its audit; a draft; the run history and titles; the owner's own memory notes). A tool's error text is protected like its data, since the tool ran with the real value. A token the model altered, or one from another key, is shown as it is. The knowledge text Odoo indexes keeps markers for every kind, because Odoo holds no token key.
- **Layer 1, registration:** `liwan.ai.tool.registry` refuses to register a tool whose `result_summary` names a blocked field, and an application cannot declare a blocked field indexable. A tool exposing such a field cannot exist, whatever its route returns. The blocked names are a platform constant in groups: health (with treatment and mental health), biometric and genetic, credit, belief, origin and parentage, security and criminal, official ID documents and their copies, identity numbers, bank, compensation, private contact data, free text (notes, reasons, comments, bodies; `description` stays allowed and is scanned as prose) and file content (attachments, images, file data). Each agent adds its own `sensitive_fields`, and the Nuxt server strips every blocked key from a result at any depth. An agent can also declare `sensitive_capabilities`, keys or prefixes that bind every application: a tool of any kind whose capability falls under one, or a knowledge source that asks for one in `indexer_capabilities`, is refused when the registry loads (HR declares `hr.payroll`, `hr.warnings` and `hr.insurance`).
- **Layer 2, content scan:** the whole sentence that contains a term from one shared list (`odoo-addons/liwan_platform/data/sensitive_terms.json`, Arabic and English, by category) is replaced with `[sensitive text withheld]`, in the Nuxt server and in the Odoo indexing path. Words are matched without diacritics and with Arabic prefixes and endings, harmless phrases the list names are set aside first, a token this server issued is not read as a term, and nothing withheld is restored. When a user message or a tool result leaves with a sentence, an identity number, an IBAN or a card number withheld, the run stream carries a `withheld` event naming only which of the two it was, and the user sees a notice. When a stored conversation is loaded again only the notice for a user message is rebuilt; the notice for a tool result shows during the live run only, because tool traces are not rebuilt. HTML fields are indexed without image sources and without the addresses behind linked words; an address written as the visible text, or typed in plain text, is sent like any other text. After the sentences, before a tool result or a user message leaves the Nuxt server, the scanner removes or tokenizes values with a fixed shape found anywhere in the text: Saudi national ID and iqama numbers (10 digits starting with 1 or 2 that pass the check digit), IBANs (Saudi by shape, other countries by their check digits), payment card numbers (network prefix and Luhn check), Saudi mobile and landline numbers, international numbers (written with `+` or `00`) and email addresses. A date or time whose digits take one of these shapes is withheld too: a known false positive, because a leak is worse than over-masking. A company note that carries a token is not approved, because the token restores only for the person who proposed it.
- **Limit:** names, job titles and ordinary business text, including a salary or a passport number written in a sentence, still leave. The term scan cannot catch a condition that is not on the list, a misspelling, another language or a fact that is only implied, and it does not reach conversations stored before it applied. Multi-word Arabic terms match with up to three words in between, English terms match their regular plural, a verb form or a derivative of a listed noun passes when it is not listed itself (for example `انتحرت` or `schizophrenic`), and a value written on the line after a sensitive label is not withheld unless it carries its own term. In that count a value marker in the text Odoo indexes is two words, while a phone or email token on the web is one, so a sentence with an email inside a term can pass in indexed text and be withheld in a chat. These are handled by blocking the fields that hold such data (layer 1), by the tenant's duty in the acknowledgement, and by a short notice under the chat input asking users not to type health or other sensitive data.
- **Delivery order:** the first PR delivered the acknowledgement, the removal of the residency setting, layer 1 and layer 2 with markers for every kind. The restorable tokens land in their own PR after phase 5 (they touch the same executor and run routes); the generic OpenAI-compatible provider and the tenant host egress rule (§6.11) land in a parallel PR that owns the AI service, contract and deploy files.

### 6.13 Platform provider panel and the free help agents (owner decision 2026-11-06)

**Platform provider panel.** The vendor chooses the platform provider ("مزوّد ليوان") from a page in `apps/vendor-admin`, not from a deployment file edited by hand.

- **Catalog of presets.** The page lists provider presets: OpenAI, Anthropic, Google Gemini, DeepSeek, Mistral, Groq, xAI, Together, OpenRouter, a self-hosted Ollama, and a custom OpenAI-compatible endpoint. Every preset except Anthropic is the generic `openai_compatible` provider of §6.8 with a fixed base URL; Anthropic keeps its own provider. Adding a preset is one catalog entry, never a new code path.
- **Choosing.** The vendor picks a preset, writes the API key once (write-only: only `configured` and the last four characters come back), loads the preset's model list from the provider's own `/models` endpoint, picks a model, and runs "test connection" (one minimal completion) before saving. The control plane performs those calls; it holds the provider keys encrypted at rest with its own key. The panel needs its own vendor capability, `vendor.ai.manage` (owner only by default, passkey-confirmed), and every save, model-list and test call is audited without the key. Those calls go only to public addresses, checked where the connection is made so DNS rebinding cannot pass; the self-hosted Ollama preset is the one exception and may use a private host.
- **Delivery, one source.** The platform provider of an AI service is always read from one file, `AI_PLATFORM_PROVIDER_FILE` (JSON: provider, model, base URL, key, revision, and whether the provider's stream is asked for token counts, which the token limits and cost depend on; the provider panel shows a warning when a test reply carries none), mounted read-only into `ai`. In a dedicated or customer-hosted deployment it is mode 600 and owned by the ai user (uid 10001); in shared SaaS the control plane writes it mode 640 in a directory whose group is the ai group (gid 10001), so only the service reads the key in both. The AI service validates it at start and when it changes (same watch-and-rebuild discipline as the tenant hosts of §6.11), keeps the last valid configuration if a new one is invalid, and logs the rejection. In shared SaaS the control plane writes that file (the same one-way, file-based pattern as the tenant registry), so the product keeps running on the last configuration when the control plane is down (R5). In a dedicated or customer-hosted deployment `deploy/provision.sh` writes it from `deploy/.env`; there is no control plane there. `AI_PROVIDER`, `AI_MODEL`, `AI_API_KEY` and `AI_BASE_URL` are no longer read by the service itself.
- **Egress.** The platform provider's host is published like a tenant host (§6.11, file `platform.hosts`), so choosing a new public provider needs no manual allowlist edit. An internal host (a self-hosted Ollama on the internal network) stays an explicit `AI_EGRESS_HOSTS` entry.
- **Scope.** Embeddings stay operator-configured (§6.3). Routing several models by kind of task is deferred (see §6.14).

**Free help agents.** These agents are free for every tenant, billed to the vendor's monthly assistance budget and never to the package's messages:

- **Setup agent** (`ai`, §6.5, delivered in phase 4b): reads the declared settings of the enabled applications and applies a change only after the approval of a user who holds that setting's capability.
- **Help agent** (new): answers how-to questions about using LiwanOS ("how do I add an employee", "what is the difference between a stage and a milestone"). It reads only the LiwanOS user guide, never tenant records, and runs no write or draft tool; it may point to the page that does the task. The guide is Arabic-first Markdown under `odoo-addons/liwan_ai/data/help/<lang>/<app>.md`, one file per application section, shipped with each release; the help tool searches it on the Odoo side and returns the matching sections with their page links. A help conversation (`mode=help`) starts from the help entry on `/ai` or from "ask about this page" on any page, which passes the page as context.
- **Readiness check** (part of the setup agent): on request, the setup agent lists what is still missing for the tenant, each item with the page that fixes it and an offer to help: settings never set, users without a role, enabled applications not used yet, an unsigned AI acknowledgement, an incomplete ZATCA onboarding. It reads only what its user may see (the settings registry and the existing status routes) and changes nothing by itself.
- **Budget.** The free agents draw on one vendor-set monthly limit per tenant, renamed from `ai.setup.monthly` to `ai.assist.monthly`, counted in the tenant database; both run on the platform provider, whatever the tenant's own key.
- **Read-only tenant.** The help agent keeps running while the tenant may only read: its `help` message, its tool rows and its usage rows are recorded, and it still draws on `ai.assist.monthly`. That holds only while the agent has a tool for the caller. With none (the agent is off, kept from the caller's roles, or its tool is off) the AI service would answer from the general coordinator, so the message is refused like a paid one, in Odoo and in the Nuxt pre-run check. The setup agent does not start in that state, since it exists to change settings (§6.8).

### 6.14 Routing models by kind of task

No longer deferred (owner decision 2026-11-10). The design is [2026-11-10 AI prepaid balance and task router](2026-11-10-liwan-ai-plans-and-router-design.md) §5.5: one classification per user message, four capabilities, and a vendor map from capability to model in the provider panel. That document also replaces the monthly limits of §6.8 with a prepaid balance charged at provider cost plus a margin; §6.8 is edited in the change that implements it.

### 6.15 Deferred: more free assistance (owner decision 2026-11-06)

Planned next, each with its own design before it is built, all on the free assistance budget: an **import assistant** (maps the columns of a customer's spreadsheet of employees, customers or products to LiwanOS fields, reports the errors and prepares a draft the user reviews and confirms) and a **permissions assistant** (explains why a user does or does not see something from their roles and capabilities, and suggests a role in words only, never changing one). After launch: release notes explained per tenant through the help agent, and a feedback channel to the vendor, which must go through the customer-commercial path that R5 allows.

## 7. Constraints

- `AGENTS.md`: R1–R10, no new `sudo()` without a documented reason, clean pre-release codebase (replace, do not layer: the old shared-database store is removed, not kept beside the new one), configurable policies with explicit settings and server enforcement.
- No paid licenses. Open engines only (pgvector, ClamAV, local models).
- R8: every feature works in `saas` and `non_saas`.
- Arabic default, RTL, locale keys for all strings.

## 8. Left to the builder

- Exact table layouts, chunking strategy and embedding model choice.
- Connection pool sizes and idle timeouts.
- The Odoo change-event mechanism for indexing (queue model, cron, or bus).
- UI layout of the settings and monitoring pages, following DESIGN.md and Storybook.
- Order of applications for new tools, starting with tasks, HR, CRM, meetings, finance (read only first), operations.

## 8a. Delivery phases (owner decision 2026-11-04)

Each phase is one PR, independently mergeable and releasable:
1. **Isolation:** mandatory service token generated by provisioning; AI state moved to schema `liwan_ai` in each tenant database; the shared store removed; egress gateway.
2. **Settings, provider and limits:** general AI settings, tenant key, residency with signed consent, token limit, monitoring dashboard. (Delivered; its residency part is replaced by the 2026-11-05 decisions in §6.8 and §6.12, delivered as their own PR after phase 4.)
3. **Agents and tools:** agent registry, router, one file per application, `new_app.py` and CI check, agent settings page, tools for the enabled applications, external channel policy.
4. **Memory and setup agent:** employee and company memory, settings registry, setup agent and its limit, employee offboarding.
5. **Knowledge:** pgvector image change, indexing outbox, RAG resolve route, chat attachments (needs the platform malware scanner).

## 9. Related work outside this design

Recorded as separate problems in `.scratch/` because they are not AI-specific:
- No malware scanning exists for any upload in the platform. Chat attachments depend on a platform-level scanner.
- The project finance summary route requires only `pmo.projects.read` (`liwan_pmo/controllers/project_finance.py:30`), so every project member sees budget and spend.

## 10. Open items

- Legal text of the acknowledgement and disclaimer (§6.8): to be drafted or reviewed by a legal specialist before release; the text in the code stays marked as a draft until then.
- Default values proposed in discussion and not yet explicitly confirmed: setup agent applies with approval; company memory needs admin approval; employee memory saved automatically and deletable; payroll aggregates off by default; project finance visible to project manager and finance by default.

## 11. Amendments to the 2026-10-15 spec

- §2 "Providers": per tenant setting (§6.8), not deployment-wide only.
- §2 "Memory and knowledge" and §3.2 "Memory": long-term memory and RAG as in §6.3–6.4.
- §5 "never does": settings changes are allowed to the setup agent with approval (§6.5); the rest stands as platform constants.
- §8 "shared model: one service, isolation by tenant in state": replaced by §6.1.
