# 24-Hour Disposable Demo System — Design Specification

> **Status — 2026-12-21:**
> - **Approved requirements:** Owner decisions recorded on 2026-12-21 (§1) and cross-layer contracts locked in §2.
> - **Implementation state:** Phase 1 foundation (`deploy-demo-foundation`, branched from `origin/main` at `66fab0085`) is in progress for this spec, the golden demo template builder, the Saudi Arabic demo seeder, `demo_effect`, and host-init / systemd `demo-registry` plumbing. Phases 2–4 are approved design targets queued behind active prerequisite branches (§3).
> - **Verification & release boundary:** No end-to-end live-stack demo acceptance has been recorded yet. Neither this specification nor local checks authorize a release tag, staging/production deployment, or enabling `LIWAN_DEMO_ENABLED=true` on a live host (see [Integration rules](../../agents/integration-rules.md)).
> - **Supersedes:** [AC-09 public signup](2026-11-09-ac09-public-signup-design.md) for the SaaS public visitor entry path (`/register` is removed by `cp-remove-self-signup` and replaced by `/demo`).
> - **Direction update — 2026-12-21:** the lead destination (control-plane `/leads`) and the vendor-admin `/demos` screens named in this specification are superseded by the owner's 2026-12-21 direction, which demolishes `apps/vendor-admin` and sends the demo lead to Liwan's own CRM; the remaining rows of the decision table await re-confirmation in the demo design pass; phase 1 (golden template builder, Saudi seeder, `demo_effect`) is unaffected.

---

## 1. Owner Decisions (2026-12-21)

| # | Area | Approved Decision |
| --- | --- | --- |
| D1 | Public visitor funnel | Single public visitor path: `/demo` (24-hour disposable demo workspace) leading to a Quote Request (`source = 'demo_quote'`) in `apps/vendor-admin` `/leads`. Legacy 14-day public self-signup (`/register`) is completely removed; paying tenants are created manually in `apps/vendor-admin`. |
| D2 | Visitor verification | Collect Name, Company, Email (**any valid email** — no free-mail block), and Saudi mobile (`+9665xxxxxxxx`), protected by Cloudflare Turnstile (fail-closed) + Authentica SMS OTP + PostgreSQL HMAC delivery budget. |
| D3 | Database topology & concurrency | One sealed golden demo template DB (`liwan_demo_template_<image_key>_<modules_key>`) per release image + up to **10 concurrent** ephemeral demo DBs (`liwan_demo_<12hex>` served on `demo-<12hex>.<domain>`, configurable via `LIWAN_DEMO_MAX_CONCURRENT = 10`), auto-dropped at 24h. |
| D4 | Same-mobile re-entry & capacity full | Returning with the same verified Saudi mobile within an active 24h demo mints a fresh 5-minute one-time handoff link into the **same** workspace without consuming a new slot. When all 10 slots are occupied, the verified visitor is still captured as a lead in `public_contact_requests` (`source = 'demo'`) with an owner email notice and shown a friendly busy screen with a direct quote CTA (no cooldown consumed). |
| D5 | Repeat cooldown & vendor override | 30-day cooldown per normalized mobile or email (`demo_claims`). Operators in `apps/vendor-admin` `/demos` can extend an active/expired demo or drop a demo immediately with an optional `clear_cooldown` override. |
| D6 | Demo workspace scope | All shipped core and business applications open with pre-seeded Saudi Arabic data (`شركة الروابي للحلول التقنية` + `فرع جدة`), **zero outward communications** across all 6 external channels, and **capped platform AI** (`5` assistant + `5` assist messages, `50,000` cost units / $0.50 hard ceiling, `5` tool calls/run, `1024` output tokens/run, `ai.knowledge = false`, zero BYOK or external sends). |
| D7 | Lead capture & urgent quotes | Every demo start creates a linked lead (`source = 'demo'`) + owner email notice. Submitting a quote from the in-demo countdown banner (`/demo/quote`) or `/demo-expired` creates or upgrades the lead to `source = 'demo_quote'` + urgent owner email notice. |
| D8 | Governance & architecture invariants | `commercial_mode` remains strictly `'saas'` / `'non_saas'` (R6); **zero** new `sudo()` sites (R7); **zero** additions to `tools/arch_layers.json` (`commercial.allowed`) or `tools/arch_baseline.json` (R1–R10, UI1, VA1); **zero** `<UModal>` business overlays ([DESIGN.md](../../../DESIGN.md) §5, `tools/ui_policy.py`); demo DBs are never backed up, upgraded, or included in paid-tenant health alerts. |

---

## 2. Architecture & Locked Cross-Layer Contracts

### 2.1 High-Level Flow & 12-Hex Identifier Binding

```mermaid
flowchart LR
  V["Visitor on /demo (Prospect Host)"] -->|"Turnstile + Authentica OTP"| CP["Control Plane (control-api + worker)"]
  CP -->|"demo_effect: clone / rotate / extend / drop"| EG["Effect Gate (liwan-effect.socket)"]
  EG -->|"FILE_COPY from liwan_demo_template_*"| PG["PostgreSQL + Filestore (liwan_demo_12hex)"]
  CP -->|"Atomic publish (snapshotRevision)"| REG["demo-registry/registry.json"]
  REG -->|"Read-only bind mount"| EDGE["Edge Guard + Web BFF + AI Service"]
  V -->|"5-min one-time #token -> /demo/enter"| EDGE
  EDGE -->|"2-hop auth + 24h __Host-session_id"| ODOO["Shared Odoo (is_demo=True, zero outward)"]
  V -->|"Quote CTA (/demo/quote or /demo-expired)"| CP
  CP -->|"Leads + /demos management"| VA["Vendor Admin"]
```

Every active disposable workspace binds one random lowercase 12-hex identifier (`[a-f0-9]{12}`) across all layers:

| Artifact | Canonical Format | Validation Regex |
| --- | --- | --- |
| Slug | `demo-<12hex>` | `^demo-[a-f0-9]{12}$` |
| Public host | `demo-<12hex>.<domainSuffix>` | `^demo-[a-f0-9]{12}\.[a-z0-9-]+(?:\.[a-z0-9-]+)+$` |
| Tenant ID | `demo_<12hex>` | `^demo_[a-f0-9]{12}$` |
| Database & filestore | `liwan_demo_<12hex>` | `^liwan_demo_[a-f0-9]{12}$` |
| Golden template DB | `liwan_demo_template_<img16>_<mod16>` | `^liwan_demo_template_([0-9a-f]{16})_[0-9a-f]{16}(?:_build)?$` (53 chars; `_build` = 59 ≤ 63) |

`'demo-'` is added to `RESERVED_PREFIXES` in `packages/commercial-contracts/src/workspace-slug.ts` so no paying tenant can claim a `demo-*` hostname.

---

### 2.2 Odoo Foundation, Outward Fences & Shared Contracts

#### `liwan_platform` (`19.0.1.18.0`, layered on `platform-drop-post-trial` `19.0.1.17.0`)
- **Schema & constraints** (`odoo-addons/liwan_platform/models/tenant_profile.py`, with `migrations/19.0.1.18.0/README.md` per [Migrations](../../migrations.md) §3):
  - `is_demo = fields.Boolean(default=False, required=True, copy=False)`
  - `demo_expires_at = fields.Datetime(copy=False)` (naive UTC matching `fields.Datetime.now()`; `NULL` in the sealed golden template, stamped to `now + 24h` on clone).
  - SQL constraints:
    - `_demo_expires_requires_demo`: `CHECK (is_demo OR demo_expires_at IS NULL)`
    - `_demo_requires_saas`: `CHECK (NOT is_demo OR commercial_mode = 'saas')`
  - Both fields are added to `POLICY_FIELDS` in `entitlement_service.py` so `LiwanTenantProfile.write()` rejects any write outside `OPERATOR_CONTEXT` (`'liwan_platform.operator_policy'`).
- **Hard 24h lockout** (`entitlement_service.py`, `ir_http.py`, `ir_binary.py`, `ir_websocket.py`, `read_only_guard.py`):
  - `LOCKED_STATES = frozenset({'suspended', 'demo_expired'})` and `class LiwanDemoExpired(AccessDenied)`.
  - `_liwan_effective_state()` returns `'demo_expired'` whenever `profile.is_demo and profile.demo_expires_at and profile.demo_expires_at <= fields.Datetime.now()` (precedence: `suspended` → `demo_expired` → `payment_suspended` → `expired` → `active`). In the sealed template (`demo_expires_at = False`), effective state stays `'active'` so seeding works while outward comms are already blocked.
  - `_liwan_assert_login_allowed(user)` raises `LiwanDemoExpired` (after password verification, matching `LiwanTenantSuspended`).
  - `_liwan_session_forbidden`, `_liwan_guard_api`, `_liwan_assert_lifecycle`, `ir_http`, `ir_websocket`, `read_only_guard`, and `ir_binary` (including signed `access_token` attachment downloads) enforce `LOCKED_STATES` and emit `403 { code: 'demo_expired' }` on API/session/login paths (logging out the expired session).
- **Two-predicate outward model (zero new `sudo()`, R7-clean)**:
  - `_liwan_external_comms_allowed(profile=None) -> bool`: returns `False` **only** when `profile.is_demo` is `True` (reuses `_liwan_profile()`'s existing documented `sudo()`, with `try/except UserError` when `not self.env.registry.ready`). Paid tenants in `payment_suspended` or `expired` states keep `_liwan_external_comms_allowed() == True` so login codes and password resets continue to work.
  - `_liwan_may_act_outward() -> bool`: `self._liwan_external_comms_allowed() and self._liwan_effective_state() == 'active'`. Automatically fences all background/business outward callers in demo DBs as well as non-active paid tenants.
- **R1/R4 layering (`liwan_core` untouched)**:
  - `liwan_platform` inherits `liwan.outbound.mail` and `ir.mail_server` (`models/outbound_mail.py`), `liwan.sms.gateway` (`models/sms_gateway.py`), and `liwan.access.service` (`models/access_service.py`, overriding `_liwan_mobile_required` to return `False` when `profile.is_demo` so visitor-created demo users are not trapped by the SMS mobile gate).

#### Zero-Outward Fence Matrix (All 6 External Channels + AI & Cron)

Every external channel is guarded at both the API/controller surface (`403 { code: 'demo_external_disabled' }` or graceful skip) and the low-level transport layer:

| Channel | Primary Transport Fence | Secondary / API / Cron Guard | Demo Behavior |
| --- | --- | --- | --- |
| 1. Email (Account SMTP & Business / OCI Mail) | `liwan_platform/models/outbound_mail.py` blocks `ir.mail_server.send_email` **before** stock `_connect__()` opens a TCP socket; `_liwan_sender() -> None`; `_liwan_send_after_commit` no-op. | `liwan_notify/models/{mail_send,mail_mail,mail_domain,mail_domain_oci}.py`; `controllers/mail_domain.py` returns `403 demo_external_disabled`. | Zero SMTP sockets or OCI HTTP calls; business actions (`sales`, `helpdesk`, `meetings`, `hr`, `telephony`) skip mail cleanly; mail domain config/test returns `403`. |
| 2. SMS & OTP (Authentica) | `liwan_platform/models/sms_gateway.py`: `_liwan_sms_available() -> False`; `_liwan_send` & `_liwan_send_authentica` raise `ValidationError('channel_unavailable')`. | `_liwan_mobile_required() -> False` in demo (`liwan_platform/models/access_service.py`). | Zero outbound SMS HTTP calls; internal demo users are never blocked by the mobile verification gate. |
| 3. Social & Messaging (`liwan_integrations_sa`, `liwan_inbox`) | `liwan_integrations_sa/models/{connection,connection_oauth}.py` and `liwan_inbox/models/{channel,channel_tiktok}.py` refuse OAuth/probe/connect/bind. | `messaging`/`message`/`voice`, `message_outbox`/`channel_health`/`catalog_sync`/`tiktok_*` gated by `_liwan_may_act_outward()`; `adapters/media_download.py` guarded; write controllers return `403 demo_external_disabled`. | Zero Meta/WhatsApp/TikTok/Twilio HTTP or media fetches; `inbox.enabled` and `integrations.enabled` set `False` in demo policy. |
| 4. Telephony PBX (`liwan_telephony`) | `models/agent_client.py`: `_liwan_config() -> (None, None)`, `_liwan_request()` raises `403 demo_external_disabled`, `_liwan_request_after_commit()` no-op. | `models/telephony_cron.py` guarded by `_liwan_may_act_outward()`. | Zero PBX HTTP calls or post-commit hooks; `telephony.enabled` set `False` in demo policy. |
| 5. ZATCA Phase-2 / Fatoora (`liwan_finance`) | `models/zatca_runtime.py`: `AccountEdiFormat._is_compatible_with_journal` returns `False` and `_get_move_applicability` returns `None` for `sa_zatca` when demo; `ZatcaOtpWizard.validate` raises `UserError`. | `models/zatca_service.py` (`_liwan_request_environment`, `_liwan_onboard`, `_liwan_submit`) returns `403 demo_external_disabled`. | Saudi 15% VAT invoices & credit notes post cleanly with Phase-1 TLV QR codes and zero `account.edi.document` rows; onboarding/submission returns `403`. |
| 6. Payment Gateways (`liwan_payments`) | `models/payment_provider.py`: `_send_api_request` (all providers) and `_liwan_payments_sync` raise `UserError` when demo. | `controllers/providers.py` checks `_liwan_external_comms_allowed()` upfront before `SYNC_FAILURES` catches `ValidationError`/`LiwanAccessRule` and returns `403 demo_external_disabled`; `payer_service.py` (`_liwan_options() -> []`, `_liwan_start()` → `403`); `payment_transaction.py` reconcile cron no-op. | Zero Paymob/gateway HTTP calls; `payments.enabled` set `False` in demo policy. |
| Capped Platform AI (`liwan_ai`) | `models/knowledge_indexer.py` stays gated by `_liwan_may_act_outward()` + `ai.knowledge = False` + `knowledge_enabled = False`. | `models/ai_audit.py` switches from `_liwan_may_act_outward()` to `_liwan_effective_state() == 'active'`; `controllers/settings.py` refuses `provider_mode='tenant_key'`, `external_send='approve'`, `knowledge_enabled=True`, and `POST /api/v1/ai/config/authorize` with `403 demo_external_disabled`. | Platform AI assistant runs in active demos strictly within caps (`5+5` msgs, `50,000` cost units / $0.50, `5` tool calls, `1024` output tokens); zero indexing, BYOK, or external sends. |
| Odoo Cron Worker (`liwan_shared_dbselect`) | `odoo-addons/liwan_shared_dbselect/__init__.py`: `list_cron_dbs()` skips every database with prefix `liwan_demo_` **before** calling `database_schema_problem()`. | `list_connectable_dbs()` continues serving `liwan_demo_<12hex>` over HTTP. | Cron workers never connect to demo DBs or emit schema-gate warnings for them. |

#### `/api/v1/me`, Auth Controller & `@liwan/contracts`
- `odoo-addons/liwan_api/controllers/auth.py`: maps `LiwanDemoExpired` → `ApiError(403, 'demo_expired', 'this demo workspace has expired')`.
- `odoo-addons/liwan_api/serializers/user.py`: `dump_platform()` always emits `is_demo: bool` and `demo_expires_at: string | null` (ISO-8601 UTC via `iso()`), and `state` emits `'demo_expired'` once expired.
- `packages/contracts/src/common/me.ts`: `TenantStateSchema` adds `'demo_expired'`; `MePlatformSchema` (`.strict()`) adds `is_demo: z.boolean().optional()` and `demo_expires_at: z.string().nullable().optional()` (explicitly **without `.default()`** so legacy fixtures in `packages/contracts/src/common/__tests__/commercial.test.ts` retain exact round-trip equality).
- `packages/contracts/src/auth/two-step.ts`: `DOUBLE_STEP_ERROR_CODES` adds `'demo_expired'`.

---

### 2.3 Golden Template, Seeder & `demo_effect`

#### Prerequisite Sealing Fix (`deploy/release/tenant_template.py`)
- Seeding meetings and appointments creates `calendar.attendee` rows with a stored callable-default `access_token` field. Without listing it, `tenant_template.build_check_script()` fails sealing with `template_identity_unlisted`.
- Add `('calendar.attendee', 'access_token')` to `IDENTITY_RECORD_TOKENS` in `deploy/release/tenant_template.py` so `build_check_script()` allows it at seal time and `identity_script()` regenerates every `calendar.attendee.access_token` on every clone.

#### Golden Demo Seeder (`deploy/demo/seed_demo.py`)
- Executed by piping `deploy/demo/seed_demo.py` on stdin to `odoo shell -c /etc/odoo/odoo.conf -d <build_db> --no-http` with a `saas` `LIWAN_COMMERCIAL_CONFIG` JSON (matching `release.py`'s stdin script pattern since `deploy/odoo/Dockerfile` does not bake `deploy/demo/` into the image). Pure constants/helpers (`DEMO_FEATURES`, `DEMO_USERS`, `SEED_MARKER = 'LIWAN_DEMO_SEED:ok'`, IBAN check) remain importable without Odoo for static unit tests (`deploy/test_demo_seed.py`).
- **Tenant policy & AI caps**: writes `commercial_mode='saas'`, `entitlement_source='control_plane'`, `is_demo=True` (when the field exists on `liwan.tenant.profile`), `demo_expires_at=False`, `status='active'`, `solution='platform'`, `tier='enterprise'` under imported `OPERATOR_CONTEXT`, validating `DEMO_FEATURES` against `env['liwan.feature.registry']._liwan_feature_map()`:
  - Platform limits: `users.limit=25`, `branches.extra_limit=5`, `storage.limit_mb=2048`.
  - Open business applications (`platform_v5.json`): `pmo.*` (`projects.max_projects=100`), `tasks.enabled`, `hr.*` (all sub-features), `crm.*`, `sales.enabled`, `finance.enabled`, `inventory.enabled`, `purchase.enabled`, `helpdesk.*`, `meetings.enabled`, `appointments.enabled`, `chat.enabled`, plus base apps `liwan_documents` & `liwan_operations` and shared services `liwan_customers` & `liwan_products`.
  - External-only channels disabled in demo policy: `inbox.enabled=False`, `telephony.enabled=False`, `payments.enabled=False`, `integrations.enabled=False` (still transport-fenced by §2.2).
  - Capped AI: `ai.enabled=True`, `ai.messages.monthly=5`, `ai.assist.monthly=5`, `ai.balance.granted=50000`, `ai.allowance.trial=0`, `ai.allowance.monthly=0`, `ai.tool_calls.per_run=5`, `ai.output_tokens.per_run=1024`, `ai.tokens.monthly=0`, `ai.knowledge=False`.
- **19-step deterministic Saudi Arabic dataset**:
  - Root company `شركة الروابي للحلول التقنية` (Riyadh, SAR, Saudi 15% VAT `310123456700003`, `l10n_sa_api_mode='sandbox'`) + active branch `فرع جدة — شركة الروابي` (`liwan.tenant.branch`).
  - 8 internal users (`base.user_admin` + 7 colleagues) with `@alrawabi.demo.liwanos.com` logins, `Asia/Riyadh`, verified synthetic Saudi mobiles (`+966500000001`..`+966500000008`), and ISO 13616 (`mod 97 == 1`) synthetic Saudi IBANs. `base.user_admin` is active, **stripped of `liwan_core.group_vendor_support`** (so it never bypasses `demo_expired`), and holds all `_liwan_entitled_admin_roles()` + `role_employee` across root and Jeddah branch.
  - Relative-dated records across all open apps: 6 customers + 3 vendors (`liwan_party=True`), 8 products/services (`liwan_product=True`), validated stock receipts/deliveries, 3 purchase orders, posted 15% VAT invoices/bills/payments + annual `mis.budget.by.account`, 5 sales orders (`liwan_staff_document=True`), 6 CRM leads (unique phones), 3 PMO projects + objectives/milestones/tasks + pending change request for `admin`, 4 personal tasks created as `env(user=admin.id)` (not `SUPERUSER_ID`), 4 HR departments + 8 employees + compensation + leaves + payroll run + pending expense claim, 5 support tickets, 4 `liwan.document` records with small UTF-8 `.txt` files (<100 KB), 2 approval processes + 3 operation requests, 3 meetings + resolutions, 2 booking types + 3 appointments, 3 chat channels + messages, `liwan.ai.settings` (`provider_mode='platform'`, `monthly_spend_ceiling=50000`, `external_send='draft_only'`, `knowledge_enabled=False`) + pre-signed `liwan.ai.consent`.
- **Sealing hygiene & exit contract**: never writes `web.base.url`, `web.base.url.freeze`, or any secret `ir.config_parameter`; verifies non-empty counts across every seeded app, AI caps, `mail.mail.search_count([]) == 0`, and `account.edi.document.search_count([]) == 0`; commits only after all assertions pass and prints `LIWAN_DEMO_SEED:ok` as its final stdout line.

#### Golden Demo Template Builder (`deploy/release/demo_template.py`)
- Reuses `deploy/release/tenant_template.py` primitives (zero duplication) to build and prune `liwan_demo_template_<image_key:16>_<modules_key:16>` (container suffix `-demo-template-build`, ending with `-template-build` so `odoo_effect.assert_no_effect_containers()` detects active builds).
- **`ensure()` pipeline**:
  1. Ensure base sealed `liwan_template_<image>_<modules>` exists first.
  2. Clone base template → `<name>_build` (`STRATEGY FILE_COPY`) + copy filestore + write temporary `saas` classification JSON.
  3. Pipe `deploy/demo/seed_demo.py` via stdin into `odoo shell` and require `LIWAN_DEMO_SEED:ok`.
  4. Run `tenant_template.build_check_script(modules)` and `tenant_template.require_build(...)`.
  5. Bootstrap AI tenant schema **once in the golden template** (`deploy/ai/tenant_schema.sql` + conditional `ai` `--initialize-control` and `--initialize-tenant <build>` when the `ai` service has `AI_DATABASE_URL`; `apps/ai-service/src/liwan_ai_service/store.py` writes only schema DDL and DB-independent defaults).
  6. Seal via `demo_seal_sql(build, name)`: set `ALLOW_CONNECTIONS false`, terminate backends, revoke `CONNECT` from **both** `odoo` and `liwan_ai`, rename `<build>` → `<name>`, and seal the filestore.
- **`demo_clone_sql(name, database)`**: executes `CREATE DATABASE "<database>" TEMPLATE "<name>" STRATEGY FILE_COPY`, applies `tenant_isolation_sql(database, ODOO_RUNTIME_ROLE)`, and conditionally re-grants `CONNECT ON DATABASE "<database>" TO "liwan_ai"` — giving every clone a ready `liwan_ai` schema in seconds with **zero** per-demo `ai` container spin-up.
- **`prune(keep_tags)`**: drops unkept `liwan_demo_template_*` databases and filestores using the same `keep_image_keys` resolution as `TenantTemplates.prune`, never touching `liwan_demo_<12hex>` or `liwan_template_*`.

#### `demo_effect` & Effect Gate (`tools/shared_saas_lifecycle/demo_effect.py`, `effect_schema.py`, `effect_gate.py`)
- Registered in `effect_gate.py` as `'demo_effect': 'tools.shared_saas_lifecycle.demo_effect'` in `EFFECTS` (with `local` scope enforced in `check_effect_scope()`) and classified under `NOT_A_DELETION` in `test_effect_gate.py` (separate from `tenant_drop_effect`'s 72h deletion ledger because every action is strictly regex-locked to `^liwan_demo_[a-f0-9]{12}$` and `drop` verifies `is_demo = true` inside PostgreSQL).
- **Host/isolation safety**:
  - Never acquires `<stateDir>/runtime-gate` (a failed demo never blocks paying tenants or releases), and refuses `runtime_busy` before mutating (including immediately after any lazy template build) if `runtime-gate` already exists.
  - One-off containers (including any lazy template build invoked from `demo_effect`) carry `-effect-demo-` in their name so `release.py` `drain_worker()` detects and drains them, and the signal handler blocks re-entrant termination signals so rollback/cleanup finishes cleanly.
  - Validates `host == f'demo-{hex12}.{domain_suffix}'` against `shared-runtime.json`, derives release modules from `catalog_check.current_release(root)`, and never logs raw stdout containing credentials.
  - `effect_gate.check_state_dir` validates `demo-registry` identically to `restore-registry`; `deploy/control-plane/init-host.sh` provisions `$STATE/demo-registry` (`0775 $EFFECT:$WORKER_GROUP`); `deploy/control-plane/liwan-effect-network@.service` adds `-/srv/liwan/control/state/demo-registry` to `InaccessiblePaths=`.
- **Locked 4-action schema (`effect_schema.py` → `demo_effect`)**:

| Action | Request Payload | Behavior & Response (`{"result": ...}`) |
| --- | --- | --- |
| `clone` | `database` (`DEMO_DATABASE`), `host` (`DEMO_HOST`, matching 12-hex), `expires_at` (`DEMO_EXPIRES_AT` UTC ISO), optional `login`, `admin_name`, `company_name` | Ensures golden template exists, re-checks `runtime-gate`, writes classification JSON, executes `demo_clone_sql` + `copy_filestore_script`, runs static stdin-piped `build_clone_script()` (inlining identity regeneration using shared `tenant_template` constants for `database.secret`/`database.uuid`/`discuss.channel.uuid`/`calendar.attendee.access_token`, writing `is_demo=True` & naive-UTC `demo_expires_at` under `OPERATOR_CONTEXT`, calling `_liwan_set_public_origin(host)`, generating `password = secrets.token_urlsafe(32)`, revoking prior devices, and issuing `liwan.login.device._liwan_issue(admin, 'demo')` capped to `demo_expires_at`). Rolls back DB/filestore/classification on any error. Returns `{ database, host, expires_at, login, password, device_token }`. |
| `rotate_credentials` | `database` (`DEMO_DATABASE`) | Refuses `demo_database_missing` if DB absent; asserts `is_demo=True` and unexpired; rotates `base.user_admin` password (intentionally invalidating older sessions), revokes prior devices, issues fresh `demo` device token capped to `demo_expires_at`. Returns `{ database, login, password, device_token }`. |
| `extend` | `database` (`DEMO_DATABASE`), `expires_at` (`DEMO_EXPIRES_AT`) | Asserts `is_demo=True`, updates `demo_expires_at` under `OPERATOR_CONTEXT`, extends active unrevoked `demo` devices to `new_expires_at`. Returns `{ database, expires_at }`. |
| `drop` | `database` (`DEMO_DATABASE`) | If DB exists and `datallowconn='t'`, connects as `odoo` role (never superuser into a tenant DB) and asserts `SELECT count(*) FROM liwan_tenant_profile WHERE is_demo = true` == `'1'` (else refuses `demo_drop_refused_not_demo`). Fences (`ALLOW_CONNECTIONS false`, `REVOKE CONNECT` from `PUBLIC`/`odoo`/`liwan_ai`, `pg_terminate_backend`, `DROP DATABASE ... WITH (FORCE)`), removes filestore atomically by piping `tenant_drop_files` with `filestore_payload(...)` (using a deterministic UUIDv5 per database for crash-resumable retries), and removes classification JSON. Idempotent when DB is already absent. Returns `{ database, dropped: true, database_state: 'dropped' | 'absent' }`. |

---

### 2.4 Edge Guard, `demo-registry`, AI Service, Host Checks & Release Lifecycle

#### `demo-registry/registry.json` Contract
- Published atomically by the control-plane worker (`.pending` barrier + temp file + `fsync` + `rename` + directory `fsync`, mode `0o644`) into `<stateDir>/demo-registry/registry.json`, completely separate from paying-tenant `registry.json` and `restore-registry`.
- **Empty snapshot rule**: when zero active demos exist, MUST write `{"schemaVersion":1,"snapshotRevision":0,"targets":[]}` (required by `apps/web/server/utils/tenantRegistry.ts`). When non-empty, `snapshotRevision >= 1`.
- **Per-target `registryRevision: 1` invariant**: every demo target carries a stable `registryRevision: 1` for its lifetime (never set to `snapshotRevision`), because `deploy/shared/guard.mjs` validates `data[3] !== tenant.registryRevision` on every request — mutating sibling targets' `registryRevision` when another demo starts or expires would drop live demo sessions.

#### Edge Guard, Security Headers, Caddy, Compose & Nuxt Host Utilities
- **`apps/web/server/utils/tenantHostResolver.ts`**: adds `isDemoHost(host)` and `isDemoTarget(target)` enforcing exact 12-hex match across `host`, `tenantId`, `database`, and `filestore`.
- **`deploy/shared/guard.mjs` & `deploy/shared/start.mjs`**:
  - Optional `LIWAN_DEMO_REGISTRY_PATH` (missing file = zero active demos; never blocks startup or paying tenants).
  - `readDemoTargets()` clash-checks every demo target against **both** main and restore registries; `demoRegistryPath` is wired into both `plan(req)` and `socketStillAllowed(req, p)` (keeping demo WebSockets alive past `SOCKET_RECHECK_MS`); `releaseRoutesDir` rejects demo targets (`demo_release_routes_unsupported`).
  - **Session cookie TTL**: `DEMO_SESSION_TTL = 86400` (24h) for `isDemoHost` targets while paying tenants stay strictly at `SESSION_TTL = 3600` (1h).
  - **Expired/dropped `demo-*` redirect preserving AC-01**: when `plan(req)` throws `tenant_host_unavailable` on a non-internal HTTP `GET`/`HEAD` request whose host matches `isDemoHost(host)` and `prospectHost` is configured, reply `302 https://<prospectHost>/demo-expired` (`Cache-Control: no-store`, without `auditRefusal`). All non-demo unknown hosts, `POST`s, internal hops, WebSocket upgrades, and `demo_registry_unavailable` errors keep AC-01 `403 tenant_boundary_rejected` byte-for-byte.
  - **`prospectPlan`**: admits `GET|HEAD` `/demo`, `/demo-expired` and `POST /api/commercial/demo/(start|resend|verify|status|quote)` with `X-Liwan-Client-Ip`, no query strings, cookie stripping preserved (`delete headers.cookie`), and body caps of `4096` B (`start|resend|verify|status`) and `12288` B (`quote`, matching `PUBLIC_CONTACT_BODY_LIMIT`).
  - **Demo-host `requestPlan`**: adds `GET|HEAD /demo/enter` and `POST /api/commercial/demo/enter` to `recovery`; adds `POST /api/commercial/demo/enter` to `writeDevice` (strictly scoped to `isDemoHost`) so `__Host-liwan_device` + `__Host-session_id` issue atomically; adds `/api/commercial/demo/{enter,quote}` to `clientAddressPaths`.
- **`deploy/shared/securityHeaders.mjs`**: extends Turnstile CSP (`https://challenges.cloudflare.com`) to `/demo` and `/demo-expired` only (never emitted in `non_saas`).
- **`apps/web/server/utils/{tenantRequest,prospectHost}.ts` & `middleware/tenant-boundary.ts`**: resolves `LIWAN_DEMO_REGISTRY_PATH` for `isDemoHost` (mapping `demo_registry_unavailable` to `403`, never `503`); admits `/demo`, `/demo-expired`, and public demo APIs on prospect host; returns `404` for `/demo` and `/demo-expired` on tenant hosts, and `404` for `/demo/enter` and `/demo/quote` on non-demo tenant hosts.
- **`deploy/stack/Caddyfile`**: adds `@demoApi path /api/commercial/demo/*` `X-Liwan-Client-Ip {client_ip}` and `zone liwan_demo` (`30 events / 1m` per client IP / IPv6 `/64`, 12 zones total). Existing `*.<domain>` wildcard TLS serves `demo-<12hex>.<domain>` automatically.
- **`deploy/stack/compose.yml`, `golden/deltas.json`, `deploy/environments/*` & `deploy/release/bringup.py`**:
  - Adds tracked `deploy/data/demo-registry/.gitkeep`.
  - Mounts `${LIWAN_DEMO_REGISTRY_DIR:-./data/demo-registry}:/etc/liwan-demo:ro` and sets `LIWAN_DEMO_REGISTRY_PATH: /etc/liwan-demo/registry.json` on `guard` (`volumes[2]`), `web` (`volumes[3]`, placed **after `# @endif`** so `control-ca.pem` stays at `[2]`), and `ai` (`volumes[3]`), declared solely in `deploy/stack/golden/deltas.json` (zero edits to `golden/{production,staging}.json`).
  - Adds `LIWAN_DEMO_REGISTRY_DIR` to `staging.env.example`, `production.env.example`, `deploy/environments/README.md`, `test_environments.py` (`VALUE_ALLOWLIST`), and `bringup.py`.

#### AI Service (`apps/ai-service`)
- `settings.py`, `tenancy.py`, `service.py`: adds optional `LIWAN_DEMO_REGISTRY_PATH` (shared mode only). `RegistryDirectory.database_for(tenant)` resolves main registry first, then falls back fail-closed to `demo-registry` for `^demo_[a-f0-9]{12}$` → `^liwan_demo_[a-f0-9]{12}$` (checking `.pending` barrier, 12-hex match, and no clash against main registry; a missing/corrupt demo registry returns `None` for demos without ever affecting paying tenants).
- `RegistryDirectory.databases()` stays **main-tenants-only** so `cleanup.py` and `tenant_egress.py` never trip on ephemeral demo DBs or create orphaned egress `.hosts` files; idle demo DB pools evict naturally via LRU (`idle_seconds = 300`, `MAX_OPEN_POOLS = 32`).

#### Host Checks (`deploy/host_checks.py`) & Release Lifecycle (`deploy/release/release.py`)
- **`deploy/host_checks.py`**: adds optional `LIWAN_DEMO_REGISTRY_PATH` (`host-checks.env.example`), unioning validated `^liwan_demo_[a-f0-9]{12}$` names into `registered_databases()` **only** (never `registered_tenants()`). Active demos suppress false `unbound_database_granted` alerts while orphaned `liwan_demo_*` DBs still alert, and demos never trigger paid-tenant queue/cron/checkout/backup alerts. `is_template_build()` and `worst_case_seconds()` recognize `liwan_demo_template_*_build` with `DEMO_BUILD_WORST_CASE_SECONDS`.
- **`deploy/release/release.py`**:
  1. **`drop_ephemeral_demos(run)`** runs in **both** `quiesce(run)` and `roll_back(run)` (essential for `emergency-restore` hours after commit), immediately after `drain_worker()` and before `assert_runtime_role`: executes best-effort `control-admin demo-drain`, atomically resets `demo-registry/registry.json` to `EMPTY_DEMO_REGISTRY` (`snapshotRevision: 0`), and drops all `liwan_demo_<12hex>` DBs plus stray `liwan_demo_template_*_build` DBs, filestores, and classifications (never dropping sealed `liwan_demo_template_*`).
  2. **`build_demo_template(run)`** runs best-effort in `prepare_commit(run)` right after `build_tenant_template(run)` (failures log a warning and never fail a committed release).
  3. **`prune_demo_templates(run, keep)`** runs best-effort in `prune(run)` alongside `prune_tenant_templates(run, keep)`, before `image_prune.prune_images(...)`.

---

### 2.5 Control Plane, Customer Web UI & Vendor Admin

#### `packages/commercial-contracts`
- `src/workspace-slug.ts`: add `'demo-'` to `RESERVED_PREFIXES`.
- `src/commercial/demo.ts` (new): `demoMobileSchema` (Saudi E.164 `+9665xxxxxxxx`, normalizing Arabic/Persian digits), `demoEmailSchema` (any valid email, trimmed/lowercased), `demoStartSchema`, `demoStartResponseSchema`, `demoResendSchema`, `demoVerifySchema`, `demoVerifyResponseSchema` (`preparing | busy | cooldown`), `demoStatusRequestSchema`, `demoStatusResponseSchema`, `demoRedeemRequestSchema`, `demoRedeemResponseSchema`, `demoSessionQuoteSchema`, `demoPublicQuoteSchema`, `demoQuoteResponseSchema`, and vendor `/v1/demos` schemas (`demoListQuerySchema`, `demoSessionItemSchema`, `demoListResponseSchema`, `demoExtendBodySchema`, `demoDropBodySchema`).
- `src/leads.ts`: extend `LEAD_SOURCES` to `['website', 'tenant_change', 'demo', 'demo_quote']`; add `leadDemoSummarySchema` (`{ id, host, state, expires_at }`) and `demo` field on `leadListItemSchema` / `leadDetailSchema`.
- `src/audit.ts`: add `'demo.extended'`, `'demo.dropped'` to `AUDIT_ACTIONS` and `'demo'` to `auditSubjectKindSchema`.

#### `apps/control-plane`
- **SQL migration** (`apps/control-plane/src/migrations/schema_<NEXT>.sql`, assigned next free sequential slot post-`schema_097.sql` on the target merge base — `schema_099.sql` on `design-p2` or `schema_103.sql` after `acct-w1`):
  - `demo_deliveries`: PG HMAC SMS delivery budget (`channel='sms'`, `destination_key`, `source_key`, `issued_at`).
  - `demo_challenges`: 30-min OTP challenges (name, company, email, mobile, lang, utm, HMAC `sms_digest`, 5-min `sms_expires_at`, `sms_attempts` 0..5, `verified_at`).
  - `demo_sessions`: `slug`, `host`, `tenant_id`, `database_name`, visitor fields, `state` (`provisioning | active | expired | dropping | dropped | failed`), `registry_revision` (default `1`), `registry_published`, HMAC `status_digest` + 30-min `status_expires_at`, `expires_at`, `applied_expires_at`, `extended_count`, `drop_requested_at`, `dropped_at`, `last_error`.
  - `demo_handoffs`: ephemeral 5-min one-time handoffs (`purpose`: `initial | reenter`, `state`: `pending | ready | consumed | expired | failed`, `token_hash` SHA-256 unique, AES-256-GCM `credentials_box` sealing `{ login, password, device_token }` and `enter_token_box` sealing raw token, `expires_at`, `consumed_at`).
  - `demo_claims`: 30-day cooldown per normalized mobile & email (`cooldown_until`, `revoked_at`).
  - `demo_registry_state`: singleton monotonic revision counter (`revision >= 0`).
  - `ALTER TABLE public_contact_requests`: drop and recreate `public_contact_requests_source_check` with `('website', 'tenant_change', 'demo', 'demo_quote')` (never re-adding `source`, which landed in `schema_097.sql`) and add `demo_session_id uuid REFERENCES demo_sessions(id) ON DELETE SET NULL` with a unique partial index.
- **Configuration** (`src/config.ts`, documented across `deploy/control-plane/{env.example,env.production.example,shared-worker.env.example}` with `# [SECRET]` above secret keys to satisfy `test_production_compose.py`):
  - `LIWAN_DEMO_ENABLED` (default `'false'`, allowed in `shared` tenancy mode only), `LIWAN_DEMO_SECRET` (`# [SECRET]`, ≥ 32 bytes, distinct from service/effect keys), `LIWAN_DEMO_AUTHENTICA_KEY` (`# [SECRET]`), `LIWAN_DEMO_AUTHENTICA_TEMPLATE_ID`, `LIWAN_DEMO_MAX_CONCURRENT` (default `10`, `1..50`), `LIWAN_DEMO_SMS_DAILY_LIMIT` (default `100`, `1..10000`), `LIWAN_DEMO_REGISTRY_PATH` (defaults to `<stateDir>/demo-registry/registry.json`). Reuses existing `LIWAN_SIGNUP_TURNSTILE_SITE_KEY`, `LIWAN_SIGNUP_TURNSTILE_SECRET_KEY`, `CONTACT_NOTIFY_EMAIL`, and `LIWAN_SHARED_RUNTIME_CONFIG`.
- **Service, crypto, worker & CLI** (`src/demo/{authentica,crypto,registry,service,worker,http}.ts`, `src/admin.ts`, `src/public-site/contact-requests.ts`):
  - `start` / `resend`: verifies Turnstile fail-closed first, reserves PG HMAC SMS budget (`1/min`, `3/hr`, `5/day` per mobile; `10/hr`, `20/day` per IPv4 `/32` or IPv6 `/64`; global daily cap), sends 6-digit OTP via `AuthenticaSmsAdapter` (`POST https://api.authentica.sa/api/v2/send-otp`, 8s timeout, `redirect: 'error'`; on `resend`, sends before rotating `sms_digest`).
  - `verify`: commits mismatched `sms_attempts` increments before throwing `422 invalid_code`; on match acquires `DEMO_ALLOCATION_LOCK` and resolves in strict order: (1) existing active/provisioning session for same mobile → `purpose = 'reenter'` handoff (no new slot), (2) active 30-day `demo_claims` → `cooldown`, (3) `active_count >= maxConcurrent` → capture lead (`source = 'demo'`) + owner email + return `busy` (no cooldown), (4) allocate new `demo_<12hex>` slot + `demo_handoffs(initial)` + 30-day `demo_claims` + lead (`source = 'demo'`) + owner email → return `preparing` with `status_secret`.
  - `redeem`: single `FOR UPDATE OF h` transaction verifying `token_hash`, `tenant_id`, active unexpired session, and unexpired unconsumed handoff; decrypts AES-256-GCM `credentials_box` (AAD `demo-handoff|creds|<handoff_id>|<session_id>`) and **immediately wipes** `state = 'consumed', consumed_at = now(), credentials_box = NULL, enter_token_box = NULL` before returning `{ login, password, device_token, expires_at }`.
  - Worker fast pass (2s when pending, gated by `ReleaseAdmission` and `runtime-gate`): dispatches `demo_effect` (`clone` / `rotate_credentials` / `extend` / `drop`); on `clone`, publishes `demo-registry/registry.json` **before** flipping `registry_published = true` so the browser never races `guard.mjs`; on clone failure, revokes `demo_claims` so visitors are never penalized for infra errors; on `rotate_credentials` returning `demo_database_missing`, marks stale session `dropped` and revokes its claim cleanly.
  - 60-second `demo-expiry` scheduler job: scrubs expired/consumed handoff boxes, prunes old challenges/deliveries, and executes safe drop order: **mark `dropping` + `registry_published = false` → publish `demo-registry` (immediately removing host) → `demo_effect(drop)` → mark `dropped`**.
  - `control-admin demo-drain`: marks all non-dropped `demo_sessions` `dropped`, wipes all handoff boxes, and publishes empty `demo-registry` (`snapshotRevision: 0`).
  - Bilingual email notices (`contact-requests.ts` via `commercial/mail-layout.ts`): distinct templates for `demo` started, `demo` capacity-full (`busy`), and urgent `demo_quote` requests. Vendor mutations (`demo.extended`, `demo.dropped`) write `audit_events` with host/hours/reason only (zero PII) and resolve in `audit-feed.ts`.

#### `apps/web` (R5-Clean & `DESIGN.md` / `tools/ui_policy.py` Compliant)
- **BFF routes (all inside already-allowed `apps/web/server/api/commercial/`, zero `tools/arch_layers.json` edits)**:
  - `apps/web/server/api/commercial/demo/[action].post.ts`: proxies prospect-host actions (`start | resend | verify | status | quote` → CP `/v1/customer/demo/*`, cookie-free, `Origin`/`Sec-Fetch-Site`/IP checked) and authenticated demo-host `quote` (verified via Odoo `/api/v1/me` `platform.is_demo === true` + CSRF double-submit).
  - `apps/web/server/api/commercial/demo/enter.post.ts`: validates `demo_<12hex>` host, redeems one-time token via CP `POST /v1/customer/demo/redeem`, executes the exact two-hop `signInDemoUser` flow (`/web/session/authenticate` → `/api/v1/auth/device`), forwards auth cookies (`__Host-session_id`), sets `liwan_device` (`__Host-liwan_device`, 24h `maxAge`), ensures CSRF cookie, and returns `200 { ok: true }` without echoing any secret.
  - `customerPrincipal()` in `customer-commercial.ts` returns `404` when `me.platform?.is_demo === true`, blocking all `/api/commercial/v1/**` subscription calls.
- **Pages & UX (zero `<UModal>` business overlays)**:
  - `/demo` (`apps/web/app/pages/demo/index.vue`): `SharedStandalonePage variant="split"` with 4-state flow (`form` with Turnstile → 6-digit `otp` → `preparing` polling `status` using `sessionStorage` `status_secret` so prospect host stays cookie-free → redirect to `enter_url`, or `busy`/`cooldown`/`failed` with direct quote CTA).
  - `/demo/enter` (`apps/web/app/pages/demo/enter.vue`): `Referrer-Policy: no-referrer`, `Cache-Control: no-store`; reads `#token=` on mount, strips hash immediately via `history.replaceState`, never renders token in template (`SECRET_RENDER`), POSTs `/api/commercial/demo/enter`, hard-loads `/`.
  - `/demo/quote` (`apps/web/app/pages/demo/quote.vue`): routed authenticated page inside demo shell (`SharedPageContainer` + `SharedPageHeader` + `SharedFormSection` + `SharedFormActions` + `SharedUnsavedChanges`), 404 outside demo sessions.
  - `/demo-expired` (`apps/web/app/pages/demo-expired.vue`): `SharedStandalonePage variant="split"` with Turnstile-protected quote form (forwarding optional validated `?demo=<uuid>` to link the quote to the expired demo session).
  - `/login` on a `demo-*` host shows an informational alert linking back to `${prospectOrigin}/demo` to re-enter via SMS OTP.
- **In-app countdown banner (`ShellNoticeBar`) & `/subscription` hiding**:
  - `shellNotices.ts` / `useShellNotice.ts`: top-priority, non-dismissible `demo_active` notice with live `HH:MM` countdown (30s ticker, switches `info` → `warning` ≤ 2h, triggers `reportDemoExpired()` at 00:00, links to `/demo/quote`, bypasses `commercialMode === 'non_saas'`); adds `DemoActive` story in `apps/web/stories/shell/ShellNoticeBar.stories.ts`.
  - `sessionCustomerCapabilities()` returns `[]` and `customerCommercial.ts` middleware aborts `/subscription*` with `404` when `me.platform?.is_demo === true`.
- **`403 demo_expired` propagation**: wired across `apiSessionAdmission.ts`, `login.post.ts`, `loginFlow.ts` (`ERROR_KEYS['demo_expired']`), `useMe.ts`, `tenantSuspension.ts`, `useApi.ts`, `vue-query.ts`, and `auth.global.ts`, clearing session caches/drafts/toasts and redirecting to permanent `${prospectOrigin}/demo-expired` (`external: true` when cross-origin) so quote submission never fails during subdomain teardown.
- **Locales**: `apps/web/i18n/locales/{ar,en}/demo.json` (strict `ar`/`en` parity, zero forbidden Arabic glossary terms) and `common.json` additions (`errors.codes.demo_expired`, `errors.codes.demo_external_disabled`, `auth.demoExpired`).

#### `apps/vendor-admin` (VA1-Compliant)
- `server/utils/proxy.ts`: allowlists and method-binds `GET /v1/demos`, `POST /v1/demos/:id/extend`, `POST /v1/demos/:id/drop`.
- `app/utils/adminNav.ts`: adds `demos` entry (`vendor.leads.manage`) directly below `leads`.
- `/leads` (`vendorLeads.ts`, `pages/leads/[id].vue`): adds `demo` (`primary`) and `demo_quote` (`warning`) badges, filter values, and linked demo section pointing to `/demos?q=<host>`.
- `/demos` (`pages/demos/index.vue`): `SharedListPage` with `SharedKpiStrip` showing active slots (`N / 10`), search/state filters, table linking each row to `/leads/[id]`, and inline `<SharedInlineConfirm>` actions for **Extend +24h** (required reason) and **Drop Now** (required reason + optional `clear_cooldown` checkbox) — zero `<UModal>`, zero native `confirm()`.

---

## 3. Phased Delivery & Acceptance Criteria

### 3.1 Phased Delivery Plan & Status Separation

Per [AGENTS.md](../../../AGENTS.md), approved requirements, branch implementation, and verification evidence are tracked separately:

| Phase | Scope & Target Base | Status |
| --- | --- | --- |
| **Phase 1 — Foundation** (`deploy-demo-foundation` on `origin/main`) | This specification; `deploy/release/tenant_template.py` (`calendar.attendee.access_token`); `deploy/release/demo_template.py`; `deploy/demo/seed_demo.py` + `deploy/test_demo_seed.py`; `tools/shared_saas_lifecycle/demo_effect.py` + `effect_schema.py` + `effect_gate.py`; `init-host.sh` & `liwan-effect-network@.service` `demo-registry` plumbing. Zero file overlap with active commercial or backup trains. | Implementation & scratch-DB verification in progress on `deploy-demo-foundation`. |
| **Phase 2 — Odoo Demo Mode, Outward Fences & Contracts** (stacked on `platform-drop-post-trial` / `liwan_platform 19.0.1.17.0`) | `liwan_platform 19.0.1.18.0` (`is_demo`, `demo_expires_at`, `LiwanDemoExpired`, two-predicate outward guards, `outbound_mail`, `sms_gateway`, `_liwan_mobile_required`); outward fences in `liwan_notify`, `liwan_integrations_sa`, `liwan_inbox`, `liwan_telephony`, `liwan_finance`, `liwan_payments`, `liwan_ai`; `liwan_shared_dbselect`; `liwan_api`; `packages/contracts`. | Approved requirement; not yet implemented or verified. |
| **Phase 3 — Edge Guard, Stack, AI Service, Host Checks & Release** (stacked post-`cp-remove-self-signup`, `tools-restore-large-workspace`, `codex/deploy-unified-backups`) | `deploy/shared/guard.mjs`, `start.mjs`, `securityHeaders.mjs`; Nuxt `tenantHostResolver.ts`, `tenantRequest.ts`, `prospectHost.ts`, `tenant-boundary.ts`; `apps/ai-service`; `deploy/stack/{Caddyfile,compose.yml,golden/deltas.json}`; `deploy/environments/*` + `bringup.py`; `deploy/host_checks.py`; `deploy/release/release.py`. | Approved requirement; not yet implemented or verified. |
| **Phase 4 — Control Plane, Customer Web UI & Vendor Admin** (stacked post-commercial SQL migration train) | `packages/commercial-contracts`; `apps/control-plane` SQL migration (`schema_099.sql` or `schema_103.sql`), `src/demo/*`, `control-admin demo-drain`, lead email templates & audit feed; `apps/web` `/demo*` pages, BFF routes, `ShellNoticeBar` countdown, `/subscription` hiding, `403 demo_expired` propagation; `apps/vendor-admin` `/leads` updates & `/demos` console. | Approved requirement; not yet implemented or verified. |

### 3.2 Acceptance Criteria

Every criterion below requires fresh automated test evidence (unit/integration/scratch-DB) in its phase PR, plus a separate staging live-stack proof before any owner authorization to enable `LIWAN_DEMO_ENABLED=true` in production (mirroring [Hosting and acceptance contract](liwan-shared-saas-and-sovereign-deployment.md)):

1. **AC-DEMO-01 — Verification, Abuse Budget & Free-Mail Acceptance**: `/demo` accepts any valid email (including free-mail domains) + Saudi mobile, fails closed when Turnstile is unavailable or rejected before reserving SMS budget, enforces PostgreSQL HMAC per-mobile/per-IP/daily SMS limits, preserves existing OTP codes on SMS transport failure, and commits failed OTP attempt counts.
2. **AC-DEMO-02 — Concurrency Cap, Same-Mobile Re-Entry & 30-Day Cooldown**: At `active_count == LIWAN_DEMO_MAX_CONCURRENT`, verified visitors are captured in `public_contact_requests` (`source = 'demo'`) with an owner email and receive `outcome = 'busy'` without creating a `demo_claims` cooldown. Re-verifying the same mobile during an active 24h demo triggers `rotate_credentials` and enters the same workspace without consuming a slot. A second demo within 30 days for the same mobile or email returns `outcome = 'cooldown'` unless cleared by vendor-admin `drop(clear_cooldown=true)`.
3. **AC-DEMO-03 — Ephemeral 5-Minute Handoff & 24h Demo Session**: `demo_handoffs.credentials_box` and `enter_token_box` (AES-256-GCM) are wiped to `NULL` atomically on first `POST /v1/customer/demo/redeem` (rejecting replay with `400 invalid_handoff`) or by the 60s expiry sweep. `/demo/enter` strips `#token=` from the URL hash immediately, never echoes secrets, and establishes a 24h `__Host-session_id` + `__Host-liwan_device` while paying tenants remain on a 1h session TTL and sibling demo sessions survive concurrent starts/drops (`registryRevision: 1`).
4. **AC-DEMO-04 — Hard 24h Lockout, Safe Drop Order & AC-01 Non-Enumeration**: At `demo_expires_at <= now`, Odoo refuses logins (`LiwanDemoExpired` → `403 demo_expired`), API/session calls, websockets, and signed `ir_binary` downloads; the web UI redirects to `${prospectOrigin}/demo-expired`. The 60s `demo-expiry` job unpublishes the host from `demo-registry/registry.json` **before** running `demo_effect(drop)`. Dropped `demo-<12hex>.<domain>` `GET`/`HEAD` visits receive `302 https://<prospectHost>/demo-expired` (`no-store`), while unknown non-demo hosts, `POST`s, and WebSocket upgrades continue returning AC-01 `403 tenant_boundary_rejected`.
5. **AC-DEMO-05 — Zero Outward Communications & Paid-Tenant Parity**: In a demo DB (`is_demo=True`), zero SMTP sockets, OCI mail calls, Authentica SMS calls, Meta/WhatsApp/TikTok/Twilio calls, PBX calls, ZATCA Fatoora submissions, or Paymob gateway calls can execute (external endpoints return `403 demo_external_disabled`), Saudi 15% VAT invoices post cleanly with zero `account.edi.document` rows, `liwan_shared_dbselect` excludes `liwan_demo_*` from `list_cron_dbs`, and `payment_suspended` / `expired` paid tenants still send login codes and password resets.
6. **AC-DEMO-06 — Capped Platform AI & `ai-service` Isolation**: Active demos run the platform AI assistant strictly within `5+5` messages, `50,000` cost units ($0.50), `5` tool calls/run, and `1024` output tokens/run, with `ai.knowledge=false` and BYOK/external-send writes returning `403 demo_external_disabled`. `apps/ai-service` resolves `demo_<12hex>` fail-closed from `LIWAN_DEMO_REGISTRY_PATH` (clash-checked against main registry) while keeping `databases()` main-only.
7. **AC-DEMO-07 — Golden Template Sealing, Seeder Completeness & `demo_effect` Safety**: `deploy/demo/seed_demo.py` seeds all shipped apps on a real Odoo 19 scratch DB, strips `group_vendor_support` from `base.user_admin`, leaves zero queued `mail.mail` / `account.edi.document` / secret params, emits `LIWAN_DEMO_SEED:ok`, and passes `tenant_template.build_check_script(modules)` (with `calendar.attendee.access_token` regenerated on clone). `demo_effect` rejects any DB outside `^liwan_demo_[a-f0-9]{12}$`, verifies `is_demo = true` as the `odoo` role before dropping, respects `runtime-gate`, and drops DB + filestore + classification cleanly.
8. **AC-DEMO-08 — Release & Host-Checks Safety**: `release.py` invokes `drop_ephemeral_demos()` in both `quiesce()` and `roll_back()`, builds the golden demo template best-effort in `prepare_commit()`, and prunes old demo templates in `prune()`. `host_checks.py` unions active demo DBs into `registered_databases()` without adding them to `registered_tenants()`, suppressing false unbound-DB alerts while catching orphaned `liwan_demo_*` DBs.
9. **AC-DEMO-09 — Funnel, Banner, `/subscription` Hiding & Vendor Admin**: Active demos show a non-dismissible `ShellNoticeBar` `HH:MM` countdown linking to `/demo/quote` and hide all `/subscription*` navigation and endpoints (`404`). Quotes create or upgrade `public_contact_requests` to `source = 'demo_quote'` with an urgent bilingual email notice. Vendor-admin `/leads` displays `demo` and `demo_quote` badges + linked demo cards, and `/demos` shows `N / 10` capacity and executes audited `extend` and `drop` actions (zero PII in `audit_events`).
10. **AC-DEMO-10 — Static & Governance Gates**: All phases pass `tools/arch_policy.py --base origin/main` (zero `commercial.allowed` growth), `tools/sudo_gate.py --base origin/main` (zero new `sudo()`), `tools/ui_policy.py` (zero `<UModal>` business overlays, strict RTL/locale parity), `tools/docs_policy.py`, `tools/forbidden_terms.py`, `tools/secret_guard.py`, `deploy/stack/test_golden.py`, and `deploy/control-plane/test_production_compose.py`.
11. **AC-DEMO-11 — Live-Provider & Staging Proof Gate**: Simulated OTP/Turnstile tests remain separate from live staging verification with real Authentica SMS, Cloudflare Turnstile, golden template build/clone, 24h expiry teardown, and release cutover drain before any production enablement.
