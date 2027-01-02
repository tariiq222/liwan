# Site connection: foundation design

Status: Approved by the owner on 2027-01-01, including the site-key exception to 'scopes fixed at create' (5.3)
and the compatibility obligation for website routes (5.4.7). The foundation is implemented in two PRs: the Turnstile move (section 9.5), then the site foundation.
The later projects listed here (components of other applications, the SDK and the guide) are not implemented.

Extends `docs/superpowers/specs/2026-12-21-integration-keys-and-events-contract.md` (decisions F and G).
Path class: sensitive (authorization, public browser access, tenant isolation).

## 1. Intent and why

A customer's public website is built outside LiwanOS, with any tool (an AI builder such as Lovable, an agency, a
template) and hosted anywhere. LiwanOS is its only backend: the site shows data the tenant chose to publish and
sends visitor actions (a lead, a ticket, a booking) into the tenant's applications. LiwanOS does not build a
site builder, does not host sites, and generated site code never runs on LiwanOS servers.

Why this shape (owner, 2027-01-01): more freedom for the customer than an in-product builder, far less to build
and operate, and the connection contract is needed by any later in-product builder anyway.

## 2. Goals, non-goals, anti-goals

Goals

- One connection per website that the tenant manages in one place: its domains, what it may do, its key.
- One repeatable pattern every application follows to expose a component to websites.
- A contract stable enough for sites LiwanOS cannot update.

Non-goals (this foundation)

- The application components themselves, except the existing lead form (section 7 lists the later projects).
- The public SDK package and the written guide (project 5; this document only fixes the contract they wrap).
- Visitor accounts (a visitor signing in to see "my bookings"). Anonymous visitors only.
- A site builder, site hosting, admin or dashboard screens outside LiwanOS.

Anti-goals

- A site reading anything the tenant did not explicitly publish.
- Card or payment data passing through site code.
- A second key or settings mechanism beside `liwan.integration.key`.
- Any session cookie, staff identity or `sudo()` path reachable from a website.

## 3. What exists today (verified in code, 2027-01-01)

- `liwan.integration.key` (`odoo-addons/liwan_integrations_sa/models/integration_key.py`): kind `secret` or
  `publishable`; `scopes` (JSON list); one `bound_model` + `bound_res_id`; `allowed_origins` (1 to 20, on the
  key); `rate_limit_per_minute`. Company, kind, scopes, binding and customer are fixed at create.
- A key may hold several scopes only when they share one binding model. A publishable key holds browser-safe
  scopes only, must be bound to a record and names no customer.
- `integration_route(...)` + `_auth_method_integration_key` (`liwan_integrations_sa/models/ir_http.py`): key by
  hash, active, scope, origin, lifecycle, `integrations.enabled`, the scope owner's feature, bound record alive
  and in the key's company; runs as the machine user without session or `sudo()`; every refusal is one 404.
- Only browser-safe scope today: `crm.leads.create`, bound to one `crm.lead.intake`, which owns the human check
  (Turnstile) setting and the per-client and per-intake limits.
- Settings: `/api/v1/integrations/keys*`, pages `apps/web/app/pages/settings/integrations/keys/`, zod
  `packages/contracts/src/integrations/keys.ts`.
- Public token pages already on LiwanOS's own origin (booking, queue entry, pay invoice or order, buy links,
  quotation, helpdesk ticket). A site can link to them today; they are not part of this contract.

## 4. Approaches considered

| Approach | What it is | Why not / why |
| --- | --- | --- |
| A. One key per component, as today | Strongest isolation per component | The tenant and the AI tool handle several keys per site and origins are repeated on each. Rejected: poor fit for "one site" |
| B. Site record (chosen) | A site record is the single binding; one publishable key per site holds every component scope of that site | Chosen by the owner, 2027-01-01: "one key for the site with scopes the customer picks" |
| C. Anonymous routes | `/api/v1/public/*` routes without a key | Rejected: no origin allowlist, no per-site limit or switch, and no way to turn one site off |

## 5. Design

### 5.1 The site record

A new model in `liwan_integrations_sa` (rank 3, the owner of keys), `liwan.integration.site`: one row per
customer website, per company. It is the binding record of every website scope.

- Fields owned here: name, company, active, the human-check connection used by the site's write routes, the
  per-visitor write limit, and the list of enabled components (see 5.3).
- Allowed origins stay on the key (existing field and checks); a site has one active publishable key.
- An application that needs its own per-site setting adds it to the site record from its own addon (for example
  CRM adds "leads of this site go to intake X"). Applications depend on the shared service directly; no bridge
  (R3, R4).

### 5.2 Scopes

- Every website scope is registered by its owning application with `browser_safe: True`. A publishable key is
  always bound to a site, so one key can hold all of a site's scopes under the existing one-binding rule.
- The registry allows one `binding_model` per scope, and it describes the secret key. A scope that names the
  site model there is browser-only.
- Naming: `<app>.<resource>.read` and `<app>.<resource>.create`. Read and write are always separate scopes.
- `crm.leads.create` moves to the site binding for publishable keys: a site key creates leads through the intake
  the site names. The intake keeps source, assignment and duplicate rules; human check and visitor limits move
  to the site so there is one place for them. No second lead scope is added (no parallel path). The
  server-to-server mode of the intake (secret key bound to the intake) is unchanged, so the scope's
  `binding_model` stays the intake.

### 5.3 Changing a site's components without changing its key

Owner-visible behaviour: the tenant switches components on or off for a site in settings and the deployed site
keeps working with the same key value. Today scopes are fixed at create, so this reverses one recorded rule of
the 2026-12-21 spec, for site keys only.

Mechanism: the site owns the component list, and it is the only source of truth.

- A site key stores `scopes = NULL`. A CHECK constraint makes `scopes` null exactly when `bound_model` is the
  site model.
- Auth replaces `scope in key.scopes` (`_liwan_integration_request` and `_liwan_integration_preflight` in `liwan_integrations_sa/models/ir_http.py`). Secret keys keep
  that test. For a site key, auth looks up an enabled component row whose definition lists the scope. The lookup
  runs on every path, because refusals must do equal work.
- `FIXED_FIELDS` (`liwan_integrations_sa/models/integration_key.py:32`) stays unchanged for both kinds. Secret
  keys stay fixed at create.
- Rejected: editable scopes on site keys (two copies of one fact, weakens the fixed rule).

### 5.4 Rules every website route follows

1. Route under `/api/v1/integration/<app>/...` with `integration_route(..., cors=True)`; same auth order and the
   same single 404 for every refusal.
2. Read routes: no human check; counted against the key limit and a per-visitor limit; answers carry only
   serializer-whitelisted public fields; lists are `{items, total}`.
3. Write routes: human check always on for a publishable key, per-visitor limit before it, key limit after it
   (the order `lead_intake.py` uses today). These helpers move from `liwan_crm` into the shared service so every
   application calls one implementation.
4. Published by choice: an application exposes a record only when the tenant marked it for the website; the
   default is not published. The mark is a field of the owning application, never free text.
5. Each scope is gated by its application's feature (R10); switching the application off stops its component.
6. No payment inside site code: a site may create an order or a buy link and then sends the visitor to the
   LiwanOS payment page.
7. Contract: zod in `packages/contracts`, additive changes only. After the first external site is live, a field
   or route is removed only through a new route and an announced retirement period. This is a new compatibility
   obligation the product does not have elsewhere; it applies to website routes only.

### 5.5 Settings surface

Under Settings > Integrations: a "Websites" list and a site page (routed page, not an overlay): name, domains,
components with their switches and per-component settings, human-check connection, the key (shown once, rotate,
disable), and a copyable connection snippet. Editor: `integrations.manage`; reader: `integrations.read`. Scope:
company. Default: no site exists and nothing is published.

## 6. The four design checks

| Check | Answer |
| --- | --- |
| Options as settings | Varies per company: which sites exist, their domains, enabled components, human-check connection, visitor limit; per application, which records are published. All structured fields on the site record or the owning application; default closed; editor `integrations.manage`; no effect on existing data except the lead-form move in 5.2. |
| Links between applications | `liwan_integrations_sa` (rank 3) owns sites and keys. Each application (rank 4) registers its scopes and its per-site fields in its own addon. No application imports another; no bridge is needed. |
| Base and modules | Website connection is omittable: sub-feature `integrations.sites` in the integrations registry, checked by the site settings routes and by website auth. Each component also needs its application's feature. It is not priced apart (8, item 6). |
| Architecture and clean code | Site model, auth and shared limit helpers in `liwan_integrations_sa`; scopes, routes, serializers and publish flags in each application; contracts in `packages/contracts/src/integrations/`; UI in `apps/web/app/pages/settings/integrations/`. The next component is a registry entry plus a route, with no edit to the shared service. The intake-bound browser path is replaced, not kept beside the new one. |

R8: works in `saas` and `non_saas`; the tenant's own Turnstile connection is the only outside dependency.

## 7. Order of the projects (each its own design and delivery)

1. This foundation, including moving the lead form to the site key. Sensitive path. Ships as the two PRs in 9.9.
2. Helpdesk ticket create, company branches and hours, services and prices list.
3. Booking from the site (slots read, booking create, then the existing public booking pages).
4. Healthcare listing on top of booking.
5. Buy links and subscription plans. Sensitive path (money).
6. SDK package and guide (human guide plus a short file for AI tools), written alongside 2 to 5.

## 8. Decisions derived from the rules

1. Who may publish: creating a site and its key needs `integrations.manage`. Switching on a component of an
   application, or changing that component's settings, also needs that application's own settings capability
   (R2; membership alone grants nothing). The server checks both.
2. Per-component settings are described by the owning application in the registry as a typed field list (type,
   label key, options source, default). The integrations service stores, validates and serializes them
   generically and the site page renders them generically. No application component is imported into the
   integrations pages (R3) and the shared service is not edited for a new component.
3. A site may have several forms. The site maps a form name to an intake; the lead request names its form. An
   unknown form is the same 404.
4. Reads and writes have separate budgets, per key and per visitor. Browsing never spends the form budget.
   Ceilings are in 9.4, within the existing 600 a minute key maximum.
5. The intake keeps its own rate limit (it protects CRM whatever the entry). The human check leaves the intake:
   a `web_form` intake is one reached through a site, and the site's write rule enforces the check. The
   Turnstile provider, its use key and the machine user's read rule move from `liwan_crm` to
   `liwan_integrations_sa`; CRM keeps no copy.
6. `integrations.sites` is on wherever `integrations.enabled` is on and is not priced apart (owner rule
   2026-11-20: the platform offers every integration to the tenant). Tenants with a web form today get it
   through the migration.

## 9. Architecture decisions

From the architect pass of 2027-01-01, read-only on `main` at 09c1e2e90; no tests were run. In this section S is
`odoo-addons/liwan_integrations_sa` and C is `odoo-addons/liwan_crm`. Lines were verified in code unless marked
as inference.

### 9.1 Source of truth

The site owns the component list; the mechanism is in 5.3.

### 9.2 Names

- `liwan.integration.site`: `name`, `company_id` (fixed), `active`, `human_check_connection_id`,
  `visitor_limit_per_minute` (1-60, default 5), `component_ids`, `revision`.
- `liwan.integration.site.component`: `site_id`, `component`; unique pair; a row means enabled.
- One publishable key per site: unique index on `bound_res_id` where `bound_model` is the site model. Site
  deletion deletes its key.
- Publishable keys are created, rotated and edited only through `/api/v1/integrations/sites*`; `/keys` becomes
  secret-only.
- Feature `integrations.sites`, parent `integrations.enabled`. Capabilities: `integrations.read`,
  `integrations.manage`, plus `crm.settings.manage` for the lead component.
- CRM owns `liwan.crm.site.form`: `site_id`, `name` (slug), `intake_id`; unique (site, name); same company;
  `web_form` intakes only.
- An omitted `form` means `default`; secret keys may not send `form`.
- Rejected: form mapping in the shared service (it would name an application, R1-R4).

### 9.3 Component registry: `_liwan_site_component_definitions()`

- Shape: `{key: 'crm.lead_form', owner, scopes, manage_capability, label, fields}`. Each field:
  `{name, type, label, required}`; types: boolean, integer, selection, relation, relations, rows (with columns).
- Label keys live under `integrations.sites.component.<component key>.*` in the web's `integrations` namespace, because
  the website pages load only that namespace (as `integrations.use.*` and `integrations.keys.scope.*` do).
- Each field names a real Odoo field the application adds to the site by `_inherit` (CRM: `crm_form_ids`). The
  service validates, writes and serializes through `_fields`. Options come from a `super()` hook, like
  S/models/key_registry.py:37.
- JSON stays only for existing scalar lists (secret `scopes`, `allowed_origins`).
- Rejected: a JSON settings blob or generic value table (no foreign keys; breaks the clean-schema rule).

### 9.4 Budgets

Counters live in `liwan.integration.key.bucket` with a new `budget` column (`requests`, `reads`).

| | Per visitor/min | Per key/min | Visitor rows/min |
| --- | --- | --- | --- |
| Write | site field, default 5, max 60 | key field, default 60, max 600 | 50 |
| Read | 120, constant | 600, constant | 200 |

- The count cap of 61 (S/models/constants.py:40) becomes limit + 1 per budget.
- Write overflow is charged to a shared budget of the key's size, replacing CRM's `overflow` kind
  (C/models/crm_lead_intake_bucket.py:26). CRM keeps only the intake's own limit.
- Auth charges reads itself. One service helper runs the write order: visitor, human check, key.
- Publishable 429s from auth must carry the origin; today's omits it (`_liwan_integration_request` in `S/models/ir_http.py`).
- Rejected: counters per application (one visitor would get several budgets).

### 9.5 Turnstile move

- Moves to S: `providers/turnstile.py`, the provider definition, the use (renamed `turnstile.human_check`,
  feature `integrations.enabled`), ACL rows C/security/ir.model.access.csv:28-29, and both
  `*_turnstile_integration_key` rules.
- CRM deletes its probe override, and later `human_check`, `per_client_limit_per_minute` and ACL row 30.
- S 19.0.1.7.0 `pre` calls `hand_over_xml_ids` (`odoo-addons/liwan_api/models/removed_addons.py:43`).
  C 19.0.1.16.0 carries a README.
- Connection rows do not change.
- Rejected: CRM keeps the provider (other applications would depend on CRM).
- Two visible changes are accepted with this move: Turnstile is offered to a tenant that has integrations on and CRM off, and the label of the use no longer names CRM.

### 9.6 Migration

One site per publishable key, same row and hash, so the key value survives.

- `docs/operations/environment-bringup.md:712`: the marketing site (separate repository) uses a `liwan_pk_`
  key. The control plane accepts secret keys only (`apps/control-plane/src/config.ts:132, 247`).
- To confirm on LiwanOS's own database:

  ```sql
  SELECT k.id, k.name, k.active, k.allowed_origins, k.bound_res_id, u.last_used_at
  FROM liwan_integration_key k
  LEFT JOIN liwan_integration_key_usage u ON u.key_id = k.id
  WHERE k.kind = 'publishable'
  ```

- C 19.0.1.17.0 `post` creates the site, component and `default` form, copies the visitor limit, sets the
  lowest-id connected Turnstile connection (today's runtime choice), then rebinds the key by SQL.
- It raises on a missing or `server`-mode intake. An S `end` script raises if any publishable key is still not
  site-bound.
- S 19.0.1.8.0 copies `integrations.enabled` to `integrations.sites` in all three stored policy lists, as
  `liwan_inbox` 19.0.1.35.0 does.
- Rejected: reissuing keys (breaks the live form for no gain).

### 9.7 Preflight and caching

- The CORS preflight is evaluated as a write for any publishable key today (`_liwan_integration_preflight` in `S/models/ir_http.py`);
  read routes must pass preflight for a tenant in a read-only lifecycle.
- Derive read or write from the route's declared methods, not `Access-Control-Request-Method`: the web tier
  drops that header (`apps/web/server/utils/tenantTransport.ts:319`).
- A CORS route may not mix reads and writes, and no two scopes share a URL.
- Read 200s: `Cache-Control: private, max-age=60`, `Vary: Origin, Authorization`; per-route `no-store` option
  for slots. Refusals and 429s: `no-store`.
- Rejected: public caching (it outlives unpublishing).

### 9.8 Rotation

Keep no overlap (2026-12-21 spec line 258). The value is public, so rotation exists to stop abuse. The UI must
warn that the site stops until updated. Rejected: two active keys per site.

### 9.9 Split: two sensitive PRs

- PR1, behaviour-neutral: Turnstile and human-check helper move (S and C, one writer).
- PR2: contract, server and UI land together.
  - A. `packages/contracts/src/integrations/*`, `crm/intake.ts`. First.
  - B. S, `deploy/catalog/solutions/platform_v5.json`, catalog tests. Sensitive.
  - C. C, after B. Sensitive.
  - D. Web: `settings/integrations/sites/`, `IntegrationSite*`, key form, CRM intake cards, both locale files.
  - E. Orchestrator: AGENTS.md, REVIEW.md, spec, READMEs, allowlist, OpenAPI.

## 10. Rule files to update with the implementation

- AGENTS.md:341-343 and REVIEW.md:68 require the intake's origins and human check. Reads have no human check, so
  both need rewording.
- AGENTS.md:94 states there is no backward-compatibility obligation, which 5.4.7 contradicts. Record the
  exception there, limited to website routes. The owner approved the exception on 2027-01-01.
- `docs/superpowers/specs/2026-12-21-integration-keys-and-events-contract.md`: record the site-key exception to
  scopes fixed at create (5.3) and the site binding of publishable keys (5.2).
- R10 (AGENTS.md:208) wants `requires_registered_feature` in rank-3 services; S already uses `requires_feature`.
  Existing deviation; the tool accepts it.
- `tools/arch_layers.json`: no conflict (lines 21, 43); no new addon.

Risk for the first read route (project 2, not this foundation): site reads would share the web tier's
`integration` pool (2 active, 16 queued; `apps/web/server/utils/bufferAdmission.mjs:37`) with billing and demo
calls. Give `liwan_pk_` traffic its own pool in project 2.
