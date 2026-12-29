# LiwanOS runs on its own product

Status: approved direction (owner decisions 2026-12-21 and topology amendment 2026-12-29). Implementation statements and source inspections below are dated planning checkpoints, not a current runtime inventory. The 2026-12-29 amendment changes the target placement and retirement gates; it does not prove implementation or deployment.
Planned against `main` at `ffef2e135`; the demo parts were re-planned by DG0 against `main` at `bd8fed4cc`. Pre-release, no live tenants: replace, do not layer; no transition shims.

## 1. Target

1. The LiwanOS company works in ordinary product applications: CRM, Sales, Customers, Products,
   Subscriptions, Finance and Payments, Helpdesk, Tasks, HR. Sign-in is the product's OTP code only.
2. Everything the team needs that the product lacks is built as a general feature with settings in the
   owning application (R6): external lead and ticket intake, in-product feedback and requests,
   customer external reference, product code, Subscriptions, signed outbound events, integration keys,
   Moyasar, saved card and automatic renewal, gateway refund, statement portal, payment reminders,
   product buy link.
3. The control plane becomes an engine: tenant registry, entitlements and covered-until, lifecycle,
   provisioning, releases, AI metering. It consumes Liwan's signed events through an adapter (the
   billing instance is operator config), writes delivery state and usage back with an integration key,
   and runs a reconciliation pull so a lost event never suspends a paying customer. The Liwan instance
   never calls the control plane for business flows.
4. One Liwan-only application, the platform center, is the only code that reads the control plane.
   It lives in a new top rank `vendor`, outside customer images.
5. Restore of one workspace is a host command (`python3 -B -m deploy.restore`, `deploy/restore/cli.py`),
   not `approve-restore`. That CLI command (`apps/control-plane/src/admin.ts:189`) approves only a
   dedicated-lane restore from an `op_` backup receipt, cannot approve a shared-workspace restore, and
   goes with the console restore. Workspace deletion is never started by the team: the
   customer requests and confirms it on the tenant's subscription page, and the team can only withdraw
   a request on the customer's behalf (section 3, "Deletion"). The CLI is the break-glass entry when
   the Liwan instance is down.
6. The stable public entry opens a separate whole 24-hour demo service, initially on OVH alongside but isolated from the website. It owns form, verification, provisioning, per-trial database/files, expiry and purge. Only registration mobile/email as a demo-source sales lead go through an authenticated API to Saudi CRM; no lifecycle, quote or demo data go there. Paid workspaces start clean with no migration of demo data.
7. Retired only after the operating and role gates in section 1: `apps/vendor-admin` and the control plane's vendor login, control-plane leads and
   contact requests, the control-plane billing engine, the web contact relay.

### Host placement and continuity — owner amendment 2026-12-29

The [topology owner](../../operations/environment-bringup.md#liwan-topology) and [infrastructure diagram](../../operations/liwan-infrastructure.md) define the deployment target. One Liwan company, its staff's unified login/UI with distinct roles, vendor Odoo and Nuxt, and the primary control plane live on the dedicated ARM host in Jeddah. Odoo/Nuxt and the control plane remain separate services with separate databases. Customer production runs on Jeddah x86 only, with a database and filestore per tenant, a local executor and no vendor images. Jeddah x86 staging runs on demand for tests and isolated simulations. The separate public demo service initially targets OVH, isolated from the website; approved target changes apply only to new sessions, with no interruption, automatic migration or silent fallback for existing sessions. Existing Riyadh storage holds encrypted, environment- and customer-isolated backups with restore tests; ephemeral demo data remains excluded.

This supersedes the shared-production starting point of N1/M0 and the additional staging-host assumption of L. If an existing workspace must move, V5 applies only after the source and target are inventoried and the owner authorizes that operation. No transfer, new resource or deployment is authorized by this plan amendment.

An ARM outage must leave ordinary customer work running on production under the last still-valid grants. Sensitive support and new control decisions fail closed. A CLI on ARM cannot rescue a complete ARM outage; the surviving local executor may execute only its already-authorized scope, never invent or extend authority. Keep the legacy console until seven actual operating days without depending on it, role/capability and support-grant gates, and recovery evidence have passed. A merged center or local test is insufficient for D3.

## 2. Business rules that are requirements

Owner decisions of 2026-12-20 and 2026-12-21. The rule "the team serves the customer" and the founding
period are the owner decision of 2026-12-21, on `main` since PR #1218 (`AGENTS.md:52-53`, section
"تعريف المنتج المعتمد", and `apps/web/PRODUCT.md`).

| Rule | Owning part |
| --- | --- |
| Selling is by agreement per customer: no fixed plans, bundles or public prices | P3a (lines carry the agreed price) |
| The seller founds the customer once in Liwan: company identity, applications, prices, a free founding period whose end date the seller sets | P2, P3a |
| The founding period ends with its first invoice. There is no drop to a free base | P3a (policy), P4a (invoice), X1 (removes the old fields, M6) |
| The founding period has no hard maximum. When it ends and the first invoice is unpaid: a grace of 7 days (a setting) with notices to the customer and the seller, then read-only with data kept, then ended | P3a |
| The customer agrees to the contract or signs it online, and can pay it online | P4b on top of what Sales already does (section 3, "Contract") |
| No refund after the founding period | P3a (policy), P4a |
| A paid deal whose setup breaks is kept 72 hours with the team alerted, then refunded automatically | P3b (clock), P7g (gateway), P4d (credit note), P4e (hand-off). By hand until all four exist (M4) |
| A subscription ends one way: read-only, data kept | P3a (terminal `ended`), C1 |
| A cancelled customer returns on a new agreement | P3a (a new subscription record) |
| No company is deleted automatically; final deletion only at the customer's request, after a 90-day withdrawal window in which the workspace keeps working (`TENANT_DELETION_WINDOW_DAYS = 90`, owner decision 2026-11-13) and a final hold of 72 hours (`TENANT_DELETION_HOLD_HOURS`, owner decision 2026-11-14), both in `packages/commercial-contracts/src/commercial/tenant-deletion.ts` (hosting contract `docs/superpowers/specs/liwan-shared-saas-and-sovereign-deployment.md:91`, lifecycle item 5, "لا يجوز حذف شركة تلقائيًا") | C1 keeps `tenant-deletion*`; status-log row by part 0.2 |
| Unsubscribed applications are visible. A trial of one application is opened by the team after the customer's request | P6d, T1, P3a (line-level `free_until`) |
| Changes and additions are requests to the team; the customer is told what happens next | P6a, P6d, D2 |
| The tenant's subscription page shows all payments and lets the customer renew and pay | P7c, D2 |
| AI balance and storage are bought by the customer from the subscription page with no team action | P7f, P4c, C2, D2 |
| Sales works in each customer workspace through one unified, visible account with full administration while the customer's `support_access_enabled` switch is on | S1, C6 |
| The site contact form refuses free-mail domains | P5 |
| The Liwan instance is like any tenant: `saas`, normal roles, a permanent all-apps entitlement | M0 note, C4 |
| The 24-hour demo is a feature of the public site: a throwaway workspace with sample data for a visitor, and every demo request is a lead (owner, 2026-12-21; launch decision 2026-12-19: no public prices, a quote and a demo, the owner activates after a demo); the four outward applications are shown read-only (owner, 2026-12-22) | DG0 (design, done), DG1, DG2a, DG2b, DG2c, DG3, DG4a, DG4b, DG4c, DG4d |

Three different things, never mixed in code or wording:

| Thing | Who starts it | Where | Data | Ends |
| --- | --- | --- | --- | --- |
| Demo | A site visitor | A throwaway workspace | Seeded sample data, plus whatever the visitor types | After 24 hours the workspace is deleted (an exemption from the hosting contract, decision N11) |
| Founding period | The seller, per customer | The customer's real workspace | The customer's own | With the first invoice |
| Single-application trial | The team, on the customer's request | The customer's real workspace | The customer's own | At the line's `free_until` |

### Interim on `main` (decision A)

Until the new money path is live, `main` keeps today's billing and the team applies the rules by hand.
Behaviour on `main` that contradicts the rules in that interim:

| Contradiction | Evidence |
| --- | --- |
| A trial drops to a free base | `apps/control-plane/src/commercial/free-base.ts`, `free-base-lock.ts`, `customer-http.ts:163-166` |
| Fixed plans, bundles and quotes; the trial length comes from the plan | `commercial/plans.ts:16` (`trial_days`), `bundles.ts`, `quotes.ts` |
| A workspace manager starts a trial alone | `commercial/customer-http.ts:168`, `apps/web/app/pages/subscription/change.vue:74-75,161`, `apps/web/app/components/setup/SetupCapacityStep.vue` (removed by T1 in M2) |
| The customer changes the subscription alone | `apps/web/app/pages/subscription/change.vue` |
| No automatic refund exists in the product | `odoo-addons/liwan_payments/README.md:9,83` |
| Not verified on `main`: the refund rule after a trial, the 72-hour rule (a 72-hour constant exists under another name, `paid-fulfillment-recovery.ts:20`), one-way ending, the returning customer | the archive tags hold the intended behaviour |

The `cp-*` stack is stopped. Reference only: tags `archive/2026-12-21-cp-tenant-change-request`,
`-cp-charge-seam`, `-cp-agreements`, `-cp-tenants-board`, `-cp-customer-return`,
`-platform-drop-post-trial`. Nothing is merged from them.

## 3. Design choices

- **Subscriptions** is its own rank-4 application `liwan_subscriptions`. It owns the models, the state
  machine and every policy: when to invoice, covered-until arithmetic, the refund rules, the 72-hour
  clock and the renewal charge, which it starts through `liwan.payments.service` (rank 3) from inside
  its own addon. The bridge `liwan_subscriptions_finance` is only the link: it creates the cycle
  invoice through Finance and tells Subscriptions when that invoice is paid. It has no model and stays
  under 700 lines (R3). `liwan_sales_subscriptions` links an accepted quotation. It is its own sellable
  application, sold like every other one and priced per customer by sales (decision E). What is sold stays a product in the Products application
  (digital now, physical later); Subscriptions only repeats the billing of a product each cycle.
- **Events and integration keys** live in `liwan_integrations_sa`. Applications register event types
  and key scopes through its registry. The owner of a fact emits it: `liwan_subscriptions` emits
  `subscription.*`; `liwan_finance` emits `finance.invoice.paid` for every customer invoice, whatever
  created it.
- **One machine identity.** CRM and Helpdesk intakes are configuration records bound to a key scoped to
  that intake.
- **Stock columns** `res.partner.ref` and `product.product.default_code` carry the customer external
  reference and the product code, with a uniqueness rule.
- **Vendor layer** under a new root `vendor/` (`vendor/odoo-addons/liwan_platform_center`,
  `vendor/web-layer`), excluded from customer images by construction.
- **"Liwan first"** is a proof gate: a customer host refuses a commit unless the Liwan host's signed
  release proof for that commit is reachable (`deploy/release/pools.py:5-7`, `README.md:647`).
- **Entitlement seam.** The control plane first gets a neutral seam that today's billing writes; the
  adapter writes the same seam later; demolition deletes the billing writers.
- **Unified team account.** It is the existing vendor-support identity (`liwan_core.group_vendor_support`,
  `role_vendor_support`): excluded from paid seats (`liwan_platform/models/entitlement_service_seats.py:27-34`),
  shown to the customer as role `vendor` (`liwan_api/serializers/user.py:68`), and usable only while
  the customer's `support_access_enabled` switch is on (`liwan_platform/models/entitlement_service.py:95-126`).
  The switch stays. The role is defined in `liwan_core` and names no application (R1). Each application
  adds its own administration capabilities to it from its own addon (R2): its permissions on the role
  and its manager group in the vendor-support group's `implied_ids`. The mechanism is the one
  `liwan_inbox/migrations/19.0.1.9.0/post-vendor-support-groups.py:18-21` uses, but that migration
  removed grants (INB-18, support limited to inbox channels and settings). S1 reverses INB-18 under the
  owner's decision of 2026-12-21. Payroll and compensation are included (decision N5): S1 grants the
  `hr.payroll.*` capabilities to the role explicitly (no other HR capability implies them), usable only
  while the switch is on, and the customer-facing text of the switch says the access includes payroll.
- **Deletion.** The customer's request and confirmation stay on the tenant's subscription page:
  `DeleteWorkspacePanel.vue` and the customer routes `/deletion`, `/deletion/request|confirm|withdraw`
  (`customer-http.ts:140-143`) survive D2 and D4 as lifecycle code owned by C1. The team's withdrawal
  on the customer's behalf (today `routes-b.ts:104-112`, behind a fresh passkey, shown in
  `apps/vendor-admin/app/pages/customers/[id].vue:229-230`) moves to the platform center as capability
  `workspaces.deletion.withdraw` (C3, V3) and to the CLI as `deletion-withdraw` (C4). The passkey
  step-up goes with the vendor login. The withdrawal records a reason (decision N4, closed 2026-12-22); starting a deletion or a restore stays outside the platform center.
- **Tenant subscription page.** The web server reads the customer's statement from Liwan through the
  statement portal's public API with the portal token the control plane delivers, and renders it
  natively. This stays inside the commercial paths of `apps/web` and is hidden in `non_saas`.
- **Contract.** Sales already covers most of it. The public quotation page records an acceptance, or
  an acceptance with a drawn or typed signature, with the signer's name, the method and the time
  (`liwan_sales/controllers/public.py:55-64`, `liwan_sales/models/customer_answer.py:69-85`,
  `sales_settings.py:8,70`), serves a signed PDF (`public.py:44-53`), carries terms text
  (`sales_settings.py:62`) and can ask for an online prepayment of 1 to 100 percent
  (`sales_settings.py:72-76`, `sale_order.py:218-267`). The gap is the link to Subscriptions, owned by
  P4b: the accepted quotation opens the subscription and stays attached to it as the contract; a
  prepayment taken at acceptance is counted against the first invoice, never charged twice; with a
  founding period the customer accepts now and pays the first invoice online at the founding end
  through the pay link and the statement portal (P7c).
- **Stopping renewal and cancelling.** After D2 the tenant page has no cancel or auto-renew control.
  The customer stops automatic charges by removing the saved card in the statement portal (P7c): with
  no card, P7e charges nothing and the invoice waits for a manual payment. Cancelling is a request to
  the team (`subscription_cancel`, P6a and P6d), and the customer is told what happens next.
- **Refund.** Three owners, by rank. `liwan_payments` refunds at the gateway (P7g). `liwan_finance`
  owns "refund an invoice": the credit note through its gates, then the gateway refund through
  `liwan.payments.service` (P4d). `liwan_subscriptions` owns the 72-hour clock and marks the refund due
  (P3b); the bridge `liwan_subscriptions_finance` hands it to Finance (P4e).
- **Demo.** [Section 2.3 of the demo spec](../specs/2026-12-21-disposable-24h-demo-design.md#23-whole-service-placement-and-approved-crm-boundary) owns the revised whole-service and CRM boundary. Initial OVH placement remains portable to approved external or isolated domestic capacity after privacy/provider, purchase, transfer and deployment gates. The existing broader form/reference/quote calls in `demo/crm-client.ts` and `lead-delivery.ts` are source facts, superseded as target requirements: only mobile, email and demo source may reach Saudi CRM. Intake currently runs after the human check and before verification. DG3's general lead-reference feature is not a demo-transfer requirement. No foreign commercial service or automatic conversion-data path is allowed.
- **Term.** The contract and the UI say "founding period" (`founding`, `founding_ends_on`). "Trial"
  remains only for a single application's team-opened trial (`free_until` on a line).

## 4. Shared contracts

Each contract directory has one owning part; other parts consume it. The contract of every row is fixed in
`docs/superpowers/specs/2026-12-21-integration-keys-and-events-contract.md` (part 0.1).

| Contract | Content | Home and owner |
| --- | --- | --- |
| Event envelope | `{id uuid, type, version: 1, sequence, occurred_at, data}`; header `Liwan-Signature: t=<unix>,v1=<hmac-sha256(secret, t + "." + body)>`, five-minute tolerance; retries with backoff for 24 hours; one log row per attempt; manual redeliver; endpoint disabled after repeated failure with a bell notice | `packages/contracts/src/integrations/**`, part 0.1 |
| Key scopes | `crm.leads.create`, `helpdesk.tickets.create`, `subscriptions.read`, `subscriptions.delivery.write`, `subscriptions.usage.write`, `crm.leads.reference.write` (registered by `liwan_crm` in DG3; a key bound to an intake writes references only on leads that intake created or matched); a key is hashed, shown once, rotatable, optionally bound to one record, rate limited, with last-used time | same, part 0.1 |
| Event catalogue v1 | `subscription.created`, `subscription.updated`, `subscription.ended` (full snapshot); `finance.invoice.paid` `{invoice id, customer external_ref, lines[{product_code, quantity}]}`. The merged catalogue also holds `crm.lead.created` with its fixture; the demo does not consume it and no part emits it, and DG3 removes it | fixtures in `packages/contracts/fixtures/events/**`, part 0.1 |
| `SubscriptionSnapshot` | `id, revision (monotonic), external_ref, customer{id, external_ref}, company_profile{name, legal_name, tax_number, commercial_registration, address, phone, email, logo_url}, admin{name, login}, lines[{product_code, quantity, free_until?}], cycle, status(founding\|active\|suspended\|ended), founding_ends_on, renewal_date, covered_until, delivery_state(pending\|delivered\|failed), customer_portal_url, updated_at` | `packages/contracts/src/subscriptions/**`, part P3a (shape fixed in the 0.1 spec) |
| Write-back | `PUT .../subscriptions/{id}/delivery` `{state, reason?, workspace_url?, reported_at}`; `PUT .../subscriptions/{id}/usage` `{lines[{product_code, used, limit?}], reported_at}`; idempotent, last write wins by `reported_at` | same, part P3a |
| Request to the team | `{type(feedback\|issue\|app_trial\|subscription_change\|subscription_cancel), subject, body, application?, page}` plus tenant and user identity added by the server; the answer carries the ticket number, the follow-up link and the text of what happens next | `packages/contracts/src/helpdesk/**`, part P6a |
| Lead intake | `POST /api/v1/integration/crm/leads` `{name, email?, phone?, company?, message?, page_url?, human_check_token?}` answering `202 {status, lead_id?}` (the id goes to a secret key only); settings shape; the source is the intake's `source_id`; dedup fills empty fields, adds the message as a note and adds the intake's tags; the lead keeps every intake that created or matched it. Lead reference: `PUT .../crm/leads/{id}/reference` `{kind, id, title, state(pending\|active\|ended\|failed\|refused), detail?, url?, expires_at?, reported_at}` (`title` and `detail` are display text from the caller, never interpreted by CRM), answering `{applied}`, idempotent, last write wins by `reported_at`, one reference per lead and kind. Owners in sequence: P5 (intake), then DG3 (reference) | `packages/contracts/src/crm/**`, part P5 |
| Statement and buy link | portal read shapes; `/pay/buy/<link token>`: a priced product, optional customer binding, quantity bounds | `packages/contracts/src/payments/**`, the P7 chain (P7c writes the statement, P7f the buy link) |
| Machine auth | Decision F (closed 2026-12-21): auth method `integration_key`, a dedicated identity with ACLs and no `sudo()` (precedent `liwan_inbox/models/ir_http.py:12`), namespace `/api/v1/integration/*`, every refusal the same 404 | AGENTS.md "Product contracts", part 0.2 |
| Shape check across the boundary | The control plane does not import `@liwan/contracts`; both sides test against the fixtures | part 0.1 |
| Platform API | Control-plane routes `/v1/platform/*`, signed by the Liwan instance's service key, carrying `actor_user_id`; capabilities `workspaces.read`, `workspaces.suspend`, `workspaces.deletion.withdraw`, `operations.manage`, `releases.read`, `backups.read`, `health.read`, `ai_provider.manage`, `audit.read` | `packages/commercial-contracts/src/platform/**`, part C3 |

## 5. Parts

Size: S sensitive (money, authorization, schema, security, tenant isolation), O ordinary. Odoo
verification is the scratch block of `docs/agents/odoo-rules.md` with `--test-tags /<addon>`, written
`odoo:/<addon>`. Rules for every part:
- No two parts write the same files; parts that share an addon run in sequence.
- The orchestrator is the only writer of the shared registries `tools/arch_layers.json` (ranks for
  P3a, P4a, P4b, V2) and `tools/route_gate_allowlist.json` (entries for P1a, P5, P6a, P7c, P7f, P3b's write-back and pull routes, and DG3's reference route). A part
  states the entry it needs in its report and the orchestrator adds it in that part's branch. No demo part changes `tools/arch_layers.json`.
- Every Odoo schema or data change carries its version bump and `migrations/<version>/` in the same
  commit (`docs/migrations.md`); a removed addon or model follows the removal procedure there. This
  holds for the demolition parts too.
- Every new route without a session is added to `tools/route_gate_allowlist.json` with its reason, by
  the orchestrator in the branch of the part that adds the route.

Progress (2026-12-22, facts only): merged are 0.1 (PR #1221), 0.2 (PR #1220), P7a (PR #1223), P7d (PR #1224),
C0 (PR #1225), C1 (PR #1228) and the plan-decisions part 0.3 (PR #1231). Two parts were added during execution: G1 (PR #1230, open) and T0 (no pull request found for its branch `tools-test-helper-shadow-gate`).

### Product

| Part | Goal | Owns | Depends | Size, difficulty | Acceptance | Verify |
| --- | --- | --- | --- | --- | --- | --- |
| 0.1 | Spec of section 4; zod for keys and events; fixtures | spec doc, `packages/contracts/src/integrations/**`, `packages/contracts/fixtures/events/**` | F, G (closed 2026-12-21) | S, ordinary | Fixtures parse on both sides | `npm -w packages/contracts test` |
| 0.2 | AGENTS.md text for the machine-auth exception; the row "deletion only at the customer's request" (90-day withdrawal window, 72-hour hold) in `docs/project-closure/saas-hosting-direction-status.md`. Merged in PR #1220; the status-log row was later corrected to the code's deletion window by part 0.3 | those two files and the hosting contract (orchestrator) | F | S | Owner-approved text | `python3 -B tools/docs_policy.py` |
| P1a | Integration keys and the `integration_key` auth, settings UI | `odoo-addons/liwan_integrations_sa/**` (sole writer through P1a, P1b), `apps/web/app/pages/settings/integrations/**` | 0.1 | S, hard | Wrong, rotated or disabled key gives the same 404; scope and record binding enforced; secrets never logged | `odoo:/liwan_integrations_sa` |
| P1b | Outbound endpoints, signed delivery, retries, delivery log, redeliver | same addon | P1a | S, hard | Signature verifies against the fixture; a failed delivery retries and is logged; the delivery job sends nothing unless `_liwan_may_act_outward()` is true | `odoo:/liwan_integrations_sa` |
| P2 | Customer external reference, product code, and the company identity a founding needs (legal name, tax number, commercial registration, address, logo) as contract fields | `liwan_customers/**`, `liwan_products/**`, `packages/contracts/src/{customers,products}/**` | 0.1 | S (schema), ordinary | Duplicate reference or code refused 422; privacy erase still clears them | `odoo:/liwan_customers,/liwan_products` |
| P3a | Subscriptions application: customer, lines with agreed price and quantity, cycle, founding end date set by the seller (extend or end with a recorded reason), line-level `free_until`, the unpaid-first-invoice path (grace of 7 days as a setting, notices to the customer and the seller, then `suspended` read-only, then `ended`), status machine with terminal `ended`, delivery state, usage with last-update time, invoicing and refund policy, settings, pages. Scaffold with `tools/new_app.py` | `odoo-addons/liwan_subscriptions/**` (sole writer through P3a, P3b, P7e), `apps/web/app/{pages,components,modules}/subscriptions/**`, `packages/contracts/src/subscriptions/**`, locale file | 0.1, P2 | S, hard; design review of states first | Only legal transitions; `ended` never reopens; no refund is due after the founding end; `revision` bumps on every change; feature and capability on every route; works in `saas` and `non_saas` | `odoo:/liwan_subscriptions` |
| P3b | Emits the three events, write-back routes, pull `GET ...?updated_since=`, the 72-hour clock on `delivery_state = failed` (alert at once, refund due at 72 hours) | `liwan_subscriptions` | P1b, P3a | S, hard | One event per change with the snapshot; stale `reported_at` ignored; a key without the scope gets 404; the clock stops when delivery succeeds | `odoo:/liwan_subscriptions` |
| P4a | Bridge `liwan_subscriptions_finance`: creates the first invoice at the founding end and each cycle invoice through Finance, reports payment to Subscriptions | new bridge | P3a | S (money), hard | One invoice per cycle, idempotent; payment moves covered-until once; ZATCA and posting gates respected; no model, under 700 lines | `odoo:/liwan_subscriptions_finance` |
| P4b | Bridge `liwan_sales_subscriptions`: an accepted or signed quotation opens the subscription with its lines, agreed prices and founding end date; the quotation stays attached as the contract; a prepayment taken at acceptance is handed to Subscriptions as paid toward the first invoice | new bridge | P3a, P4a (runs after it) | S (money), hard | Accept creates one subscription, decline none; the contract PDF opens from the subscription; a prepaid amount is never invoiced for payment again; both features checked | `odoo:/liwan_sales_subscriptions` |
| P4c | Finance emits `finance.invoice.paid` for every customer invoice that becomes paid (subscription and buy-link alike) | `liwan_finance/**` (event registration and the paid hook; after P7d) | P1b, P2 | S, ordinary | One event per invoice, once; lines carry product codes; the customer's external reference is present | `odoo:/liwan_finance` |
| P5 | CRM lead intake: per-intake defaults, dedup by email or phone, rate limit, server mode; web-form mode (decision G): the website form posts browser-direct with a publishable key, an origin allowlist and a per-client limit, and web-form mode requires the human check; business-email rule (a per-intake setting that refuses free-mail domains, the list moved from `apps/control-plane/src/public-site/free-mail.ts`) | `liwan_crm/**`, `apps/web/app/pages/settings/apps/crm/**`, `packages/contracts/src/crm/**` (then DG3, in sequence), allowlist entry | P1a | S, ordinary | Dedup updates the lead; the request after the limit gets 429; disabled intake 404; a free-mail address is refused 422 when the setting is on; a secret key's create answers the lead id; a lead keeps every intake that created or matched it; a dedup match adds the intake's tags and overwrites no field | `odoo:/liwan_crm` |
| P6a | Helpdesk ticket intake, rate counter on the three portal routes, the request types | `liwan_helpdesk/**` (sole writer through P6a, P6b), helpdesk settings page, `packages/contracts/src/helpdesk/**`, allowlist entry | P1a | S, ordinary | A valid key creates the ticket on the key's customer; the body cannot name another customer; wrong key, disabled intake, disabled feature give the same 404 | `odoo:/liwan_helpdesk` |
| P6b | Requester emails: acknowledgement with the portal link, notice on agent reply | `liwan_helpdesk` | P6a | O | One mail each; setting off sends none; internal notes never leave | `odoo:/liwan_helpdesk` |
| P6c | In-product feedback form: the server route adds the user identity and calls the configured intake; the tenant is the key's customer | `apps/web/server/api/feedback/**`, `apps/web/server/utils/feedback-intake.ts`, `apps/web/app/pages/account/feedback*`, `AppUserMenu.vue` | P6a | S, ordinary | The body cannot choose the customer; unconfigured intake hides the entry; the success state says what happens next | `npm -w apps/web run lint` and `npm -w apps/web run test` |
| P6d | Request entries: "request a trial" on an unsubscribed application's locked page, "request a change" on the subscription page; both post through P6c | `apps/web/app/components/subscription/LockedApplication.vue`, `apps/web/app/pages/subscription/index.vue` (handed to D2 later), a request component under `apps/web/app/components/shell/` | P6c | O | Unsubscribed applications stay visible; a request shows its ticket number and next step | `npm -w apps/web run lint` and `npm -w apps/web run test` |
| T1 | Remove the tenant's own trial start only | the `POST /trial` branch of `apps/control-plane/src/commercial/customer-http.ts:168`, the start action in `apps/web/app/pages/subscription/change.vue`, the trial step of `apps/web/app/components/setup/SetupCapacityStep.vue`, their tests | P6d | S (authorization), ordinary | No customer route starts a trial. `POST /trial/convert`, `/trial/retry` and `/trial/end-preview` stay (they are how a trial customer pays on today's billing) and go with D2 and D4. The vendor routes `POST /customers/{id}/trial` and `/trials/{id}/extend|end` (`routes-b.ts:140-163`) stay | `npm -w apps/control-plane test`, `npm -w apps/web run lint`, `npm -w apps/web run test` |
| P7a | Moyasar as an ordinary provider for every tenant; check Odoo CE and OCA 19 for an engine first | `liwan_payments/**` and `packages/contracts/src/payments/**` (sole writer in this order: P7a, P7b, P7c, P7f, P7g), `liwan_integrations_payments/**` | none | S, hard | Checkout, webhook signature, reconciliation, encrypted keys at parity with Paymob | `odoo:/liwan_payments` |
| P7b | Saved card on stock `payment.token`, off-session charge service, card removal | `liwan_payments` | P7a | S, hard | A token is saved only with consent; a charge is idempotent per invoice; removal deletes it at the gateway | `odoo:/liwan_payments` |
| P7c | Statement portal: all invoices and payments, pay and renew, card management, by per-customer token; public read API for the tenant page | `liwan_payments`, `apps/web/app/pages/pay/**`, allowlist entry | P7b | S, ordinary | Constant-time token; rate limited; never another customer's rows | `odoo:/liwan_payments` |
| P7d | Payment reminders: schedule setting, mail from the tenant domain with the pay link | `liwan_finance/**` (reminder files and settings; before P4c) | none | S, ordinary | No reminder after payment; off sends none | `odoo:/liwan_finance` |
| P7e | Automatic renewal charge: Subscriptions asks `liwan.payments.service` to charge the cycle invoice the bridge reported | `liwan_subscriptions` (after P3b) | P4a, P7b | S, hard | One charge per invoice; a failure leaves the invoice open and notifies; never suspends by itself | `odoo:/liwan_subscriptions` |
| P7f | Buy link for a priced product (general feature): a link opens an online order for the bound customer, paid on the pay page, invoiced when paid | `liwan_payments`, buy-link settings page, allowlist entry | P7c | S, ordinary | A link bound to a customer cannot be used for another; quantity bounds enforced; a paid order yields one invoice | `odoo:/liwan_payments` |
| P7g | Gateway refund service in the product (the README says refunds come later): refund a captured payment at Moyasar or Paymob, idempotent, recorded on the stock transaction. No credit note here | `liwan_payments` (after P7f) | P7f | S (money), hard | A refund is idempotent per payment and never exceeds the captured amount; a gateway failure leaves the payment unchanged and is reported | `odoo:/liwan_payments` |
| P4d | Finance refunds an invoice: the credit note through its posting and ZATCA gates, then the gateway refund through `liwan.payments.service` | `liwan_finance/**` (refund files; after P4c) | P4c, P7g | S (money), hard | One credit note and one gateway refund per request; a gateway failure leaves the invoice state consistent and alerts | `odoo:/liwan_finance` |
| P4e | The bridge hands a refund that Subscriptions marked due (72 hours of failed setup) to Finance and reports the result back | `liwan_subscriptions_finance` (after P4a) | P3b, P4d | S (money), ordinary | The refund runs without team action at 72 hours and once only; the team is alerted at the failure and at the refund; the bridge stays under 700 lines with no model | `odoo:/liwan_subscriptions_finance` |
| S1 | Each application adds its own administration capabilities to the vendor-support role from its own addon (permissions on the role, its manager group in the group's `implied_ids`). Reverses INB-18. `liwan_hr` grants the `hr.payroll.*` capabilities explicitly (N5), and the customer-facing text of the `support_access_enabled` switch says the access includes payroll | one data file and one migration per application addon; scheduled by the orchestrator when no other part holds that addon | N5 (closed 2026-12-21) | S (authorization), ordinary | The role administers every application; `liwan_core` names none; the payroll capabilities are granted by explicit grant only, implied by no other HR capability; with the customer's switch off the account cannot sign in | `python3 -B tools/arch_policy.py` and `odoo:/<each addon>` |
| DG0 | Demo design pass, no code. Done: PR #1211 was fixed and merged with its code and the earlier draft of the spec, and DG0 rewrote the spec in place right after, together with the demo rows of this plan | the demo spec and the demo rows of this plan | none | S (design) | The rewritten spec replaces the earlier draft on `main`; no file is owned twice | `python3 -B tools/docs_policy.py` |
| DG1 | The demo's engine pieces are on `main`: golden template builder, sample-data seeder, demo effect. Done by PR #1211 (merge commit `9a1b89c11`), fixed and merged with its code and the earlier draft of the spec | the PR's 17 code files: `deploy/release/{demo_template,tenant_template,test_demo_template,test_tenant_template}.py`, `deploy/demo/seed_demo.py`, `deploy/{test_demo_seed,test_host_init,test_shared_worker_deployment}.py`, `tools/shared_saas_lifecycle/{demo_effect,effect_gate,effect_schema,test_demo_effect,test_effect_gate}.py`, `tools/shared_saas_lifecycle/README.md`, `apps/control-plane/src/shared/effect-channel.ts`, `deploy/control-plane/{init-host.sh,liwan-effect-network@.service}`. Leftovers: the seeder's two `is_demo` conditionals (`deploy/demo/seed_demo.py:643-645`, `:2040-2045`) and their test go in DG2a; the release calls and the hardening of the template build lock (the `flock` on the classification directory, `deploy/release/demo_template.py:68-70`, recorded under known limits in the PR) go in DG4b | DG0 | S (tenant isolation, provisioning), hard | Two clones that start with no template build it once; every `noqa` carries its reason; every action refuses a name outside `^liwan_demo_[a-f0-9]{12}$`; drop refuses a database whose profile is not a demo; the runtime gate is never taken | `python3 -B -m unittest discover -s deploy/release -t . -p 'test_*.py'` and `python3 -B -m unittest tools.shared_saas_lifecycle.test_demo_effect tools.shared_saas_lifecycle.test_effect_gate` |
| DG2a | The platform knows a demo workspace: `is_demo`, `demo_expires_at`, the locked state `demo_expired`, the outward predicate, the `me` fields, crons skip demo databases | `odoo-addons/liwan_platform/models/{tenant_profile,entitlement_service,ir_binary,access_service}.py`, new `models/{outbound_mail,sms_gateway}.py`, its migration and tests (before C6 and X1 on this addon); `odoo-addons/liwan_api/controllers/auth.py`, `serializers/user.py` (before C6); `odoo-addons/liwan_shared_dbselect/__init__.py` and a new test of `list_cron_dbs` in `odoo-addons/liwan_platform/tests/` (the module is server-wide and not installable, so it has no tests of its own); `packages/contracts/src/common/me.ts`, `src/auth/two-step.ts` and their fixtures; `apps/web/app/components/auth/loginFlow.ts` (the `demo_expired` key of `ERROR_KEYS`) with `auth.demoExpired` in `apps/web/i18n/locales/{ar,en}/common.json`; every fixture and mock that builds the `me` `platform` object, which `MeSchema.parse` in `apps/web/app/composables/useMe.ts:53` rejects once the two fields are required (the files holding `readable_features` under `apps/web/{app,stories,e2e,tests,server}` and `e2e/tests`, about 70); the two `is_demo` conditionals of `deploy/demo/seed_demo.py` and the test of them in `deploy/test_demo_seed.py` (made unconditional) | DG1 | S (schema, tenant isolation), hard | Only the operator context writes the two fields; at expiry login, API, websocket and signed downloads answer 403 `demo_expired`, for a support user too; `payment_suspended` and `expired` tenants still send login codes; `/api/v1/me` carries both fields in every mode; `list_cron_dbs` omits `liwan_demo_*`; no new `sudo()` | `odoo:/liwan_platform,/liwan_api`, `npm -w packages/contracts test`, `npm -w apps/web run lint` and `npm -w apps/web run test` |
| DG2b | A demo sends nothing outward: fences in the application addons | `liwan_notify/models/{mail_send,mail_mail,mail_domain,mail_domain_oci}.py`, `controllers/mail_domain.py`; `liwan_integrations_sa/models/{connection,connection_oauth}.py` (after P1a, before P1b); `liwan_inbox/models/{channel,channel_tiktok}.py`, `adapters/media_download.py` and its write controllers; `liwan_telephony/models/{agent_client,telephony_cron}.py`; `liwan_finance/models/{zatca_runtime,zatca_service}.py` (before P7d, P4c and P4d, which own the rest of the addon); `liwan_payments/models/{payment_provider,payer_service,payment_transaction}.py`, `controllers/providers.py` (before P7a); `liwan_ai/models/ai_audit.py`, `controllers/settings.py`; tests of each | DG2a | S (security), ordinary | In a demo database no SMTP, SMS, Meta, TikTok, PBX, ZATCA or gateway call leaves; the write endpoints of the applications that stay on (mail domain, ZATCA, AI) answer 403 `demo_external_disabled`, and those of the four read-only applications answer 403 `feature_not_included` from the feature gate first, so their fences are tested at the model level and on read routes that reach an outward call; a 15% VAT invoice posts with no `account.edi.document` row; AI runs inside its caps and refuses an own key, external send and knowledge; a fence never refuses plain row creation, so the seeder creates a channel, a connection and telephony rows with `is_demo=True` | `odoo:/liwan_notify,/liwan_integrations_sa,/liwan_inbox,/liwan_telephony,/liwan_finance,/liwan_payments,/liwan_ai` |
| DG2c | The four outward applications are readable and never writable in a demo: final policy, the roles `inbox_manager` and `telephony_manager`, sample rows, gate tests | `deploy/demo/seed_demo.py`, `deploy/test_demo_seed.py` (after DG2a, which edits both); one new test file in each of `odoo-addons/liwan_inbox/tests`, `odoo-addons/liwan_telephony/tests`, `odoo-addons/liwan_payments/tests` and `odoo-addons/liwan_integrations_sa/tests`, each with its import line (after DG2b, which owns the other tests there; before P7a and P1b, like DG2b) | DG2a (field and seeder conditionals), DG2b (fences must exist before read routes open; shared addons) | S (authorization, payments surface), ordinary | With the 14 boolean keys of the four applications `False` in `features` and present in `retained_read_features`: every read route of the four answers 200 for the demo admin and lists the sample rows; every session write route of the four, and the payer start and telephony event write routes, answer `403 feature_not_included`; the four ungated public payment and integration routes change nothing in a demo, and DG2c tests each: `gateway_callback` and `provider_callback` refuse an unknown or badly signed call; `moyasar_webhook` and `moyasar_return_from_checkout` acknowledge and change nothing, because the demo holds no checkout transaction, no enabled provider and no secret, and the payer start routes are closed by the feature gate. Each is tested; a static check finds no mutating route of the four addons with `operation='read'` outside the three named exceptions (the rule dry run and the two inbound hooks); a signed hook to the seeded channel is refused; the seeder leaves no secret row, no enabled provider and no pending outbox row, and sets no agent parameter; the seeded channel and connection are not connected | `python3 -B -m unittest deploy.test_demo_seed` and `odoo:/liwan_inbox,/liwan_telephony,/liwan_payments,/liwan_integrations_sa` |
| DG3 | General lead-reference feature; the final demo boundary does not use it or transfer demo lifecycle. Historical general-feature scope: an integration key attaches one external record per kind to a lead, and the lead page shows it. The same part removes the unused event `crm.lead.created`, because a contract with no emitter and no consumer is accumulation | in `liwan_crm` after P5: new `models/lead_reference.py`, `controllers/lead_references.py`, ACL and rule rows, scope registration, the reference list in `serializers/opportunity.py`, migration, tests; `packages/contracts/src/crm/reference.ts` and the `references` field of `opportunity.ts`; `apps/web/app/components/crm/opportunity/LeadReferences.vue` with its story under `apps/web/stories/crm/opportunity/`, its use in `apps/web/app/pages/crm/opportunities/[id].vue`, keys in `apps/web/i18n/locales/{ar,en}/crm.json`; allowlist entry. The removal, before P3a which tightens the same file: `packages/contracts/src/integrations/events.ts` (the type in `EventTypeV1Schema`, `LeadCreatedEventDataSchema`, its entry in `EventV1Schema`), `packages/contracts/src/integrations/__tests__/events.test.ts`, `packages/contracts/fixtures/events/crm.lead.created.json`, the draft-status comment on the reference scope in `packages/contracts/src/integrations/keys.ts`, the text about the event and the draft scope and reference shape in `docs/superpowers/specs/2026-12-21-integration-keys-and-events-contract.md` (line 20, line 29, line 99, lines 210 and 214, lines 289 to 292, lines 450 and 461 to 464, and section 16), and `docs/api/openapi.json` regenerated with `python3 -B tools/api_surface.py` | P1a, P5 | S (authorization, schema), ordinary | A key without the scope, a key whose intake did not create or match the lead, a disabled key and an unknown lead give the same 404; an older `reported_at` is ignored; a second write of the same kind updates in place; the card shows title, state, detail, expiry and link; deleting the lead deletes its references; no `sudo()`; no `crm.lead.created` remains in the contracts, fixtures or API surface | `odoo:/liwan_crm`, `npm -w packages/contracts test`, `npm -w apps/web run lint` and `python3 -B tools/api_surface.py --check` |
| X1 | Remove the free-base drop everywhere it remains after D4 (reference tag `archive/2026-12-21-platform-drop-post-trial`): the `post_trial_*` profile fields, their cron and settle code in the platform; the same fields in the provisioning contract and in the control-plane files that survive D4 | `odoo-addons/liwan_platform/**` trial-policy files (`tenant_profile.py`, `entitlement_service*.py`, `read_only_guard.py`, `data/trial_expiry_cron.xml`), migration; `packages/commercial-contracts/src/shared/provisioning.ts` (after C6); `apps/control-plane/src/shared/{subscription-reconcile,subscription-reconfigure,commercial-recovery}.ts`, `src/commercial/{delivery-target,fulfillment,usage-collector}.ts` as far as D4 kept them; `tools/shared_saas_lifecycle/{subscription_effect,effect_schema}.py` and their tests; runs after DG2a and C6 on the `liwan_platform` files | D4 (it deletes the senders `trial*.ts`, `free-base*.ts`), C6 | S (schema), hard | No `post_trial` name remains outside old migrations; a founding end leaves the tenant on its entitlement until coverage lapses | `odoo:/liwan_platform`, `npm -w apps/control-plane test`, `npm test` |

### Control plane

| Part | Goal | Owns | Depends | Size, difficulty | Acceptance | Verify |
| --- | --- | --- | --- | --- | --- | --- |
| C1 | Neutral entitlement seam: revision store, covered-until, lifecycle (grace, suspend, one-way end read-only, deletion on the customer's request after the 90-day withdrawal window and the 72-hour hold). Delivery reads the seam, not orders. Deliverable includes a keep-or-delete table of every file in `src/commercial/` for D4. The keep table keeps `mail-adapter.ts`, `mail-layout.ts` and `outbox.ts`, which the demo engine uses | `src/commercial/delivery-target.ts`, `lifecycle.ts`, `suspension.ts`, `expiry-push.ts`, `tenant-deletion*.ts`, new `src/entitlements/**`, one migration | none | S, hard | Delivery tests pass through the seam; no delivery query names `orders`; the deletion plan no longer needs billing tables to run | `npm -w apps/control-plane test` |
| C0 | Event receiver core: one signed endpoint for Liwan's events, signature check, idempotency by event id, dispatch by type. C2 registers its handlers on it | new `src/events/**`, `src/config.ts` keys (source URL and secret), one migration | 0.1 | S (security), ordinary | A bad signature or an old timestamp is refused; a replay is a no-op; an unknown type is acknowledged and ignored | `npm -w apps/control-plane test` |
| DG4a | Demo engine: the six demo routes, email and SMS proofs, contact-only Saudi sales-lead delivery (mobile, email, demo source), provisioning through `demo_effect`, the demo registry, expiry and drop, operator CLI. No screen | new `apps/control-plane/src/demo/**`, one migration, `packages/commercial-contracts/src/demo.ts` with its export in `src/index.ts` (after D1), the `demo-` prefix in `packages/commercial-contracts/src/workspace-slug.ts`, demo actions in `packages/commercial-contracts/src/audit.ts`; registration lines in `apps/control-plane/src/http.ts` and `src/shared-worker-main.ts` (after D1, before C0 and C3) and `src/admin.ts` (before C4); keys in `src/config.ts` and `deploy/control-plane/{env.example,env.production.example,shared-worker.env.example}` (before C0 and C2) | DG1; the 0.1 contracts and a P5 intake limited to mobile/email/demo source; DG2a and the narrowed contact API accepted in isolated testing and on the selected demo target | S (tenant isolation, security), hard | Turnstile failure stops before any CRM call, mail budget or mail; a free-mail address gets no code; mail budgets and five code attempts hold; a full pool answers `busy` and leaves a lead with no claim; the same email inside 24 hours re-enters the same workspace; a second demo inside the cooldown answers `cooldown`; redeem works once and wipes both boxes; the host is unpublished before the drop; a failed clone revokes the claim; an `active` session whose database is missing is marked dropped, its claim revoked and its host never republished, and a `provisioning` session is never reconciled this way; no quote, lifecycle, behavior, setting, record, file or database reaches CRM; the accepted service replaces the existing broader delivery; visitor fields are cleared when the session ends, and 24 hours after a request that has no session or lead; a mail budget refusal after the intake call keeps the lead; CRM unreachable at `start` sends no code and keeps the request for retry | `npm -w apps/control-plane test` and `npm -w packages/commercial-contracts test` |
| DG4b | Demo hosts are served and isolated: demo registry read in the guard, the web host utilities and the AI service; 24-hour session on demo hosts only; expired-host redirect; Caddy zone; compose mounts; host checks; session-preserving release admission/drain, template build and prune; the hardened template build lock | `deploy/shared/{guard,start}.mjs` (after D1); `apps/web/server/utils/{tenantHostResolver,tenantRequest,prospectHost}.ts`, `server/middleware/tenant-boundary.ts`; `apps/ai-service/src/liwan_ai_service/{settings,tenancy,service}.py`; `deploy/stack/{Caddyfile,compose.yml,golden/deltas.json}` (the Caddyfile after D1), `deploy/environments/**` (before D3), `deploy/release/bringup.py`; `deploy/host_checks.py`, `deploy/control-plane/host-checks.env.example`; `deploy/release/release.py` (before V4) and `deploy/release/demo_template.py`; `deploy/control-plane/init-host.sh` and `deploy/test_host_init.py`; tests of each | DG1 | S (tenant isolation), hard | A missing demo registry blocks nothing; a demo target that clashes with a tenant or restore target is refused; paying tenants keep the 1-hour session; sibling demo sessions survive a start or a drop; an unknown non-demo host still gets the AC-01 403; a release preserves live demo sessions, files and expiry, or waits after closing new admission; it never drops an active demo to proceed; host checks flag an orphan `liwan_demo_*` database; the template build lock is a path created by host init with a fixed owner and group, and an account outside that group cannot hold it; `LIWAN_DEMO_ENABLED` is turned on nowhere before this part is released | `python3 -B -m unittest discover -s deploy/release -t . -p 'test_*.py'`, `python3 -B -m unittest deploy.test_host_init` and `npm test` |
| DG4c | The web side of a demo: the relay, entry by one-time link, the banner, the quote page, expiry handling | new `apps/web/server/api/commercial/demo/**`; relay helpers and the demo 404 of `customerPrincipal` in `apps/web/server/utils/customer-commercial.ts` (after D1, before D2); new `apps/web/app/pages/demo/{enter,quote}.vue` and `app/middleware/demo.ts` (for `quote.vue` only; `enter.vue` is a public page gated by host in the guard and `tenant-boundary.ts`); `apps/web/app/utils/customerCapabilities.ts` and `app/middleware/customerCommercial.ts`; the demo notice in `apps/web/app/utils/shellNotices.ts` and `app/composables/useShellNotice.ts` with its story in `apps/web/stories/shell/ShellNoticeBar.stories.ts`; `demo_expired` handling in `server/utils/apiSessionAdmission.ts`, `server/api/auth/login.post.ts`, `app/components/auth/loginFlow.ts` (after DG2a), `app/composables/{useMe,useApi}.ts`, `app/utils/tenantSuspension.ts`, `app/plugins/vue-query.ts`, `app/middleware/auth.global.ts`; the banner's sentence on routes of a readable, not writable application; the notice on `app/pages/login.vue` on a demo host; `apps/web/nuxt.config.ts` runtime config for the two site URLs (after P6c); `i18n/locales/{ar,en}/demo.json` and the error keys in `common.json` (after DG2a) | DG2a, DG4a, DG4b | S (security), ordinary | The token leaves the URL at once and is never rendered or logged; a replayed token is refused; the relay refuses an origin outside the site list and forwards no cookie; the banner shows the time left and cannot be closed; `/subscription*` is 404 in a demo; a quote request needs a demo session and a CSRF token; `/demo/enter` is a public page that is 404 outside a demo host; `/demo/quote` is 404 outside a demo session and in `non_saas`; on a route of a readable, not writable application the banner says the application is shown for reading | `npm -w apps/web run lint` and `npm -w apps/web run test` |
| DG4d | The web opens the four outward applications read-only for everyone (D18) and offers no write action | `apps/web/app/modules/{inbox,telephony,payments}/manifest.ts` (the Payments comment at `:3-6` is rewritten to the new rule) and their tests; `apps/web/app/utils/lockedApplication.ts`, `apps/web/app/components/subscription/LockedApplication.vue`, `apps/web/stories/subscription/LockedApplication.stories.ts`; the `platform` type in `apps/web/app/utils/accessPolicy.ts` and `apps/web/app/modules/registry.ts`; pages and components under `apps/web/app/pages/{inbox,calls}/**`, `apps/web/app/pages/settings/apps/{inbox,telephony,payments}/**`, `apps/web/app/pages/settings/integrations/**`, `apps/web/app/components/{inbox,telephony}/**` where an action lacks the write-level check; `subscription.locked.*` keys in `apps/web/i18n/locales/{ar,en}/subscription.json` | DG2a (`is_demo` in `me` and its fixtures). Parallel with DG2b, DG2c, DG4a, DG4b: no shared file. Before D2, which edits the same components folder and locale file. No shared file with DG4c; the `/demo/quote` link of the `demo` cause resolves once DG4c lands | O, ordinary (presentation; the server enforces) | With a `me` whose four features are readable and not writable, in a demo or not: the list, record and settings pages of the four open; no create, save, send, connect or call control is offered; a `/new` or `/edit` path shows the locked page, with the demo cause and no plans button when `is_demo`; the Payments manifest no longer states that a read-only tenant does not reach the page; `ar` and `en` parity; no `<UModal>` | `npm -w apps/web run lint` and `npm -w apps/web run test` |
| C2 | Billing-source adapter: handlers on C0 for the subscription and invoice events (revision ordering), product-code mapping from operator config, activation both ways from the start (a paid invoice activates automatically; the team can also activate by hand, decision D), write-back client, reconciliation pull, AI balance and storage credit from `finance.invoice.paid` | new `src/billing-source/**`, `src/config.ts` keys, one migration | 0.1, C0, C1 | S, hard | Replay is a no-op; an older revision is ignored; a dropped event is repaired by the pull; no suspension while the pull has not succeeded since the last covered-until; one paid pack credits once | `npm -w apps/control-plane test` |
| C6 | Founding at provisioning: the job carries the company profile and admin from the snapshot; the workspace is created filled; the unified team account is created with the vendor-support role | `src/shared/onboarding.ts`, `provisioning.ts`, `packages/commercial-contracts/src/shared/**`, the bootstrap code of `liwan_platform` and `liwan_api` (before X1) | C2, P2, S1 | S, hard | A provisioned workspace shows the logo, names, tax number and address; the customer admin signs in; the team account exists, is visible to the customer, holds no paid seat, administers every application including payroll (N5), and stops working when the customer turns the switch off | `npm -w apps/control-plane test`, `odoo:/liwan_platform,/liwan_api` |
| C3 | Platform API and actor authorization: `platform_actors` per Liwan user id and capability, Liwan service identity, audit of every call, deletion withdrawal with a recorded reason | new `src/platform/**`, `packages/commercial-contracts/src/platform/**`, one migration | 0.1 | S, ordinary | Ungranted or revoked actor gets 403 and an audit row; no route starts a deletion or a restore | `npm -w apps/control-plane test` |
| C4 | Break-glass CLI: `suspend`, `resume`, `operation-retry`, `operation-cancel`, `actor-grant`, `actor-revoke`, `deletion-withdraw`, `entitlement-grant --permanent` | `src/admin.ts`, new `src/admin-cli/**` | C1, C3 | S, ordinary | Each works with the Liwan instance unreachable and writes audit | `npm -w apps/control-plane test` |
| C5 | Read models for the platform center: workspace technical state, demo workspaces, operations, backups and restore drills, component health, host release status | `src/platform/read/**`, a host reporter under `deploy/release/` if needed | C3 | S, ordinary | Scoped and paged; host status marked stale when old | `npm -w apps/control-plane test` |

Migration numbers are allocated by the orchestrator.

### Vendor layer

| Part | Goal | Owns | Depends | Size, difficulty | Acceptance | Verify |
| --- | --- | --- | --- | --- | --- | --- |
| V1 | Rank `vendor`; rule that only `vendor/**` uses the control-plane client; check that customer images lack `vendor/`; `vendor/*` added to the root `package.json` workspaces (`package.json:4-7`) and the web layer's tests added to the root `test` script (`package.json:11`) | `tools/arch_layers.json`, `tools/arch_policy.py`, `tools/test_arch_policy.py`, root `package.json`, AGENTS.md, `docs/agents/repository-layout.md` (orchestrator) | none | S, ordinary | Policy fails on a control-plane import outside `vendor/`; baseline not grown; `npm test` runs the layer's tests | `python3 -B tools/arch_policy.py` |
| V2 | Odoo addon: feature `platform_center.enabled`, capabilities matching C3, built-in role | `vendor/odoo-addons/liwan_platform_center/**` | V1 | S, ordinary | No capability implied by `system_admin` | `odoo:/liwan_platform_center` |
| V3 | Web layer: workspaces, operations, releases, backups, health, AI provider, audit, deletion withdrawal; server routes check session and capability and sign to C3 with the user id. The legacy console remains a temporary recovery surface until the seven-day operating and role/support/recovery gates pass; its removal is D3, not an automatic consequence of adding the center | `vendor/web-layer/**`; in `apps/vendor-admin/app/pages`: `operations/**`, `catalog/**`, `catalog.vue`, `tenants/**`, `ai-provider.vue`, `audit.vue`, `overview.vue`, and their BFF routes | V1, V2, C3, C5; merges only after V5 | S, hard | A user without the capability gets 403 from the server route; the client never supplies the actor id; the retained console still builds and its recovery entry points remain available until D3's gates pass | `npm test` and `npm -w apps/vendor-admin run lint` |
| V5 | Establish the one Liwan company on dedicated Jeddah ARM with vendor Odoo/Nuxt and primary control as separate services/databases. Inspect the actual source before deciding whether any existing workspace needs an owner-authorized transfer. Keep customer production on x86 without vendor images and independent staging test control; use existing Riyadh backup storage | `docs/operations/environment-bringup.md` (orchestrator); protected host config (operator) | V4, C4; fresh inventory and operational authorization | S, hard | Isolation, consistent backup/restore, customer continuity during ARM loss, session-preserving demo release, and intake/event reconciliation proved before any switch; retain the old source safely until the owner confirms the outcome | [Approved topology and operational gates](../../operations/environment-bringup.md#liwan-topology); no transfer or deployment authorized by this row |
| V4 | Vendor artifacts `liwan-odoo-vendor` and `liwan-web-vendor` for ARM, customer artifacts for x86, in the same signed release document with explicit platform digests, image set per pool by config, upstream-proof gate | `deploy/odoo/Dockerfile`, `apps/web/Dockerfile`, `deploy/production-images.json`, `deploy/image_pins.py`, `deploy/test_image_pins.py`, `deploy/ci/publish.sh`, `deploy/release/{manifest,release,pools}.py` and their tests, `deploy/release/README.md` | V1 | S, hard | The customer image has no `vendor/`; a customer host refuses a commit without the Liwan proof | `python3 -B -m unittest discover -s deploy/release -t . -p 'test_*.py'` and the `deploy/test_image_pins.py` run of `docs/testing.md` |

### Added during execution

| Part | Goal | Owns | Depends | Size, difficulty | Acceptance | Verify |
| --- | --- | --- | --- | --- | --- | --- |
| G1 | Added during execution: the edge guard forwards the integration key (PR #1230, open) | shared edge guard files, as in PR #1230 | not recorded | not recorded | as in PR #1230 | as in PR #1230 |
| T0 | Added during execution: the test-helper shadow gate | not recorded | not recorded | not recorded | not recorded | not recorded |

### Demolition

Each is its own PR. D4a and D4 take the full sensitive path (implementer, tester, critical reviewer).

| Part | Removes | Size | Condition | Verify |
| --- | --- | --- | --- | --- |
| D1 | `apps/control-plane/src/leads/**`, `src/public-site/**` except the Turnstile verifier, which moves to `apps/control-plane/src/human-check.ts` with its test and keeps serving find-workspace and the demo, their tables; `sales_manager`, `vendor.leads.manage`, `vendor.deals.approve` in `src/admin-auth/roles.ts` and `packages/commercial-contracts/src/admin.ts`; `packages/commercial-contracts/src/leads.ts`; `apps/web/server/api/commercial/public/contact.*` (the `human-check.post.ts` relay stays, `find-workspace.vue:73` uses it) with the contact route of the edge: `publicContactApi`, its `prospectRoutes` entry and the contact address handling in `deploy/shared/guard.mjs` (`:106-107`, `:113`, `:126-127`) and `@publicContact` in `deploy/stack/Caddyfile` (`:92-96`, `:240`); `forwardPublicContact` in `apps/web/server/utils/customer-commercial.ts`; `apps/vendor-admin/app/pages/leads/**`, `leads.vue` | S (authorization, schema) | P5 live on the Liwan workspace and the site posts to it | `npm -w apps/control-plane test` and `npm test` |
| D2 | Reshapes `/subscription`: status, all payments, renew and pay (P7c), the purchase panel (P7f), request entries (P6d), the deletion panel. Deletes pages `change.vue`, `branches.vue`, `branches/new.vue`, `invoices/index.vue`, `invoices/[id].vue`, `invoices/print/[id].vue`, `pay/[order].vue`; components `AutoRenewControl.vue`, `BranchSummary.vue`, `CancelPanel.vue`, `PaymentForm.vue`, `PaymentMethodPanel.vue`, `TrialEndPanel.vue`; the matching parts of `useSubscription.ts`, `utils/subscription.ts`, stories and locale keys. Keeps `index.vue`, `status.vue`, `UsagePanel.vue`, `LockedApplication.vue`, `DeleteWorkspacePanel.vue` | S (money, authorization) | P7c and P7f live; the snapshot delivers `customer_portal_url`; C2 delivering | `npm -w apps/web run lint`, `npm -w apps/web run test`, `python3 -B tools/arch_policy.py --write-baseline` |
| D3 | `apps/vendor-admin/**`; `apps/control-plane/src/admin-auth/**` and its tables; `deploy/vendor-admin/**`; `packages/commercial-contracts/src/admin.ts` and `packages/commercial-contracts/src/__tests__/admin.test.ts` (and vendor-admin notes in `packages/commercial-contracts/src/{ai-provider,leads}.ts` and `packages/ui/{i18n/localeFiles.ts,app/types/shell.ts,app/components/shared/layout/PageHeader.vue}`); CI: `.github/workflows/ci.yml` (`vendor-admin` job and the `needs` lists of `control-plane` and `ci-result`), `deploy/ci/vendor-admin.sh`, vendor-admin parts of `deploy/ci/{image,static}.sh`, `deploy/test_ci_stages.py`, `tools/{ci_scope,test_ci_scope,test_ci_stage_cache,test_ci_workflow,check_fast,test_check_fast,release_timings}.py`, `tools/ci_not_run.json`, root `package.json` and `package-lock.json`; policy and tooling: VA1 in `tools/arch_policy.py` and `tools/test_arch_policy.py`, `commercial.pages.vendor` in `tools/arch_layers.json`, `tools/vendor_admin_local_check.mjs`, vendor-admin entries in `tools/{ui_policy,test_ui_policy,test_ui_templates,hooks,test_hooks,no_external_refs,test_no_external_refs,undeclared_imports,test_playwright_forbid_only,e2e_scenario_coverage}.py`, `tools/ui_templates.mjs`, `tools/audit/{audit,coverage,discover,stages}.py`, `tools/audit/.dependency-cruiser.json`; images and release: `deploy/production-images.json`, `deploy/test_image_pins.py`, `deploy/release/{release,test_release,test_image_prune}.py`; stack, sizing and alerts: the `vendor-console` service and admin edge host in `deploy/control-plane/{compose.production.yml,test_production_compose.py}`, `deploy/stack/{compose.yml,Caddyfile,render.py}`, `deploy/stack/golden/{production,staging}.json`, `deploy/{test_commercial_edge,odoo_sizing,test_odoo_sizing,alerts}.py`; control-plane build and tests: `deploy/control-plane/Dockerfile` (`apps/vendor-admin/package.json`), `apps/control-plane/src/__tests__/business-time-zone.test.ts` (reads `apps/vendor-admin/{app,server}`), vendor-admin references in `apps/control-plane/src/{http.ts,ai-provider/client.ts}` and `apps/control-plane/src/__tests__/{ai-provider,audit-actions}.test.ts`; environment examples: `deploy/environments/{production,staging,local}.env.example`, `deploy/environments/{README.md,test_environments.py}`, `deploy/control-plane/env.example`; Storybook story contexts: `apps/web/stories/shared/{ErrorSummary,FormField,MoneyField,MoneyListField}.stories.ts`, `apps/web/stories/shell/ShellBreadcrumb.stories.ts`; `.claude` settings and scripts: `.claude/settings.json`, `.claude/scripts/session-start.sh`, `.claude/skills/user-test/references/stack.md`; Odoo tests: vendor-admin mention in `odoo-addons/liwan_pmo/tests/test_project_finance.py`; docs: `AGENTS.md` (VA1, R5's "only vendor client", vendor-admin check commands and stage count), `README.md`, `DESIGN.md` (section 9 and scope notes), `deploy/security/edge-rate-limit.md`, `deploy/release/README.md`, `apps/web/{AGENTS.md,PRODUCT.md}`, `docs/{testing.md,WORKSPACE.md}`, `docs/agents/odoo-rules.md`, `docs/design-system/{components,nuxt-ui-reference}.md`, `docs/finance/refund-policy.md`, `docs/operations/{control-plane-deployment,control-plane-backup-restore,environment-bringup,odoo-sizing,saas-commercial-runbook}.md`, `tools/shared_saas_lifecycle/README.md`, `e2e/scenarios/{README,saas}.md` (D5 owns the vendor paragraphs of `docs/agents/web-rules.md` and `docs/parallel-work.md`) | S (authorization, security) | Seven actual operating days without console dependence and role/capability/support-grant gates recorded; V3 has moved every technical page; C4 proven on staging; C2 activates on a paid invoice; the switch and rollback commands of `deploy.restore` are on `main` and were used once on staging, because D3 deletes the only approver of the console restore | `python3 -B tools/arch_policy.py --write-baseline` and `npm test` |
| D4a | Export of the old billing engine's records before any drop (decision J, closed 2026-12-22): every non-draft invoice with its lines, seller snapshot, adjustments, payment attempts and events, uploaded receipts and orders, written to an archive kept inside the Kingdom, readable without the old engine, with a recorded row count and checksum. A database that holds test data only is dropped after the evidence of that is recorded. Owned files: `apps/control-plane/src/billing-archive/**`, its tests and fixtures `apps/control-plane/src/__tests__/billing-archive-*.ts`, the `billing-archive` script line of `apps/control-plane/package.json`, and the section "Billing archive before the D4 drop" of `deploy/control-plane/OPERATIONS.md`. Acceptance: the archive verifies on a seeded scratch database; a changed or deleted file, line or receipt, and an invoice missing from the source, make verify fail and name it; draft invoices are left out and counted; only allow-listed columns are written and no credential is; the data checksum is the same on two runs of the same state; the export works with a read-only role that has column-level grants only | S (money records, schema), full path with tester and critical reviewer | None; D4 depends on it | `npm -w apps/control-plane test`, `npm test`, `python3 -B tools/arch_policy.py`, `python3 -B tools/docs_policy.py` |
| D4 | The billing engine in `apps/control-plane/src/commercial/`, by the keep-or-delete table C1 delivers ([table](../specs/2026-12-21-control-plane-commercial-keep-or-delete.md)). At least: `invoices.ts`, `invoice-*.ts`, `payments.ts`, `payment-*.ts`, `form-payment*.ts`, `moyasar-adapter.ts`, `bank-transfer.ts`, `transfer-review*.ts`, `receipts.ts`, `saved-card-*.ts`, `auto-renew.ts`, `renewals.ts`, `renewal-void.ts`, `refund-credit.ts`, `stuck-refund.ts`, `settlements.ts`, `billing-notices.ts`, `billing-settings.ts`, `notice-timings.ts`, `plans.ts`, `bundles.ts`, `default-bundles.ts`, `quotes.ts`, `quote-sources.ts`, `customer-terms.ts`, `free-base*.ts`, `trial*.ts`, `paid-fulfillment-recovery.ts`, `cancellation*.ts`, `ai-topup.ts`, the customer routes for them in `customer-http.ts` (including `/trial/convert`, `/trial/retry`, `/trial/end-preview`), `apps/web/server/api/commercial/payment-callback.ts`, their tables in forward migrations | S (money, schema), full path | D2 and D3 merged; C2 automatic with the pull proven; D4a merged and its archive evidence recorded on every live control database | `npm -w apps/control-plane test` |
| D5 | Exports of `packages/commercial-contracts/src/{receipts.ts,commercial/**}` and components of `packages/commercial-ui` that nothing imports after D4; `docs/agents/web-rules.md` vendor paragraph; the vendor rows of `docs/parallel-work.md`; `docs/agents/repository-layout.md` | O | D4 merged | `npm test` and `python3 -B tools/docs_policy.py` |

## 6. Milestones

### M0: the dedicated Liwan company is ready
- Target: one Liwan company on ARM, staff roles and the company channel. Actual setup or transfer follows the topology gates and its own operational authorization; it is not a new shared-production workspace.
- Historical entitlement procedure recorded for the shared-production M0 design (superseded in placement on 2026-12-29; not an instruction to set up ARM):
  1. Create the Liwan customer alone. The console form cannot do it in shared mode: it forces a public,
     non-trial plan and a first order (`apps/vendor-admin/app/pages/customers/new.vue:32,59`), and
     production is shared mode by template (`deploy/control-plane/compose.production.yml:52`). The
     signed-in owner calls `POST /v1/commercial/customers` (`apps/control-plane/src/commercial/routes-b.ts:63-80`;
     body `name`, `admin_name`, `admin_login` as an email, `request_id` uuid; no passkey step-up),
     reached from the console at `/api/vendor/v1/commercial/customers` (`apps/vendor-admin/server/utils/proxy.ts:35`).
     `admin_login` must be set, or the first order releases with `enrollment_admin_missing`
     (`fulfillment.ts:176`).
  2. Publish a zero-total plan whose audience is that customer only (`PlanForm.vue:45` needs the
     customer id). Every bundle is "included" (an optional bundle is charged, `plans.ts:123-126`) and the
     user and storage unit prices are zero. Never publish a zero-total plan with a public audience: every
     public published plan is listed to every customer (`apps/control-plane/src/commercial/customer-http.ts:47`).
     A customer-audience plan is hidden from other customers (`customer-http.ts:47`) and refused in their
     quotes (`commercial/quotes.ts:44`).
  3. Place the order on that plan from the vendor's change page, which lists the customer's own
     plans and handles a first order (`apps/vendor-admin/app/pages/customers/[id]/change.vue:16,29`).
  A zero-total order activates with no payment step and creates no invoice (`orders.ts:272,288`,
  `invoices.ts:72`). It renews automatically at `renewal_at` as a `not_required` order
  (`renewals.ts:144-157`); `term_end` is only recorded. A manual suspension, a cancel request or a
  deletion request stops that renewal (`renewals.ts:205-209`), and withdrawing the plan later keeps the
  subscription alive (`quote-sources.ts:28-30`). The workspace slug is `w` plus 12 hex characters
  (`fulfillment.ts:197`) and cannot be chosen or renamed in the console.
- Liwan is one company on its dedicated ARM host under the 2026-12-29 topology. The former shared-production start is superseded; M0 is not authorization to create that old layout.
- After it: the team works in CRM, Helpdesk, Tasks and HR as they are.
- Decisions: none. Unlocks: nothing.

### M1: website requests land in Liwan CRM
- Parts: 0.1, 0.2, P1a, then P5. The website repository is repointed. Then D1. DG0 is done.
- After it: a site visitor's request is a CRM lead with dedup and the business-email rule; the team no
  longer opens the control-plane leads inbox.
- Decisions: F, G and N6 to N15 are closed (2026-12-21), and N16 and N17 (2026-12-22). Unlocks: D1.

### M2: tickets and feedback reach Liwan Helpdesk; the site demo works
- Parts: P6a, then P6b and P6c in parallel, then P6d, then T1.
- Demo source parts DG1–DG4d and WS1 describe the earlier implementation sequence. Revised acceptance requires the separate whole service, target selection and contact-only API of demo spec section 2.3; DG3 lifecycle references are not a dependency for the approved target. Reuse existing fences, verification and template/effect modules without extending primary-control or commercial authority to the demo service.
- Demo, after it: a visitor verifies both codes and runs a 24-hour isolated session. Saudi CRM receives only mobile/email marked demo source. Protect the current staging trial until expiry. On-demand staging proofs and simulations precede a separately approved live proof on the selected OVH target; no service, purchase, transfer or deployment is authorized by this plan. P1b and C0 are not demo dependencies.
- After it: a customer user sends feedback, an issue, a trial request or a change request from the
  product and gets a ticket number, a follow-up link and mail. The tenant can no longer start a trial
  alone.
- Decisions: none. Unlocks: T1.

### M3: subscriptions and invoices live in Liwan Finance
- Parts, first wave in parallel: P2, P7a, P7d. Then P3a; P7b after P7a. Then P4a, then P4b;
  P7c after P7b.
- After it: the seller founds a customer, prices the applications and sets the founding end date in
  Liwan; invoices, Moyasar, saved card, reminders and the statement portal work.
- Until C2 lands in M4 the control plane cannot read Liwan's payments, so the team switches the
  entitlement on by hand, and two records exist. The Liwan subscription is the source of truth for the
  deal, the price, the invoices and the money. The control-plane customer with a zero-total order on a plan
  whose audience is that customer alone (the M0 procedure) is only the entitlement switch, entered by the team in vendor-admin; suspension for non-payment is
  also by hand there. The 72-hour refund is by hand.
- The customer agrees to or signs the contract online on the quotation page and pays online: at
  acceptance when the seller asks for a prepayment, or at the founding end through the first invoice's
  pay link.
- Decisions: E is closed (2026-12-21). Unlocks: nothing; the control-plane billing engine stops receiving new money.

### M4: activation by events, purchase panel, founding data at provisioning
- Parts in parallel: C0, C1, P7f, S1. P7g after P7f. P1b, then P3b and P4c; C2 after C0 and C1; P7e
  after P3b, P4a and P7b; P4d after P4c and P7g; P4e after P3b and P4d; then C6; then D2.
- After it: a paid invoice activates automatically (a card payment online, or a bank transfer the team
  records in Finance), and the team can also activate by hand (decision D); paying or signing founds the workspace filled with the company data and the unified team
  account; renewals charge the saved card and extend coverage without team action; a failed setup is
  refunded automatically at 72 hours; the customer buys AI balance or storage from the subscription
  page and sees all payments there.
- Decisions: D, L and N5 are closed (2026-12-21). Unlocks: D2.
- Order note: P7e moved here from M3 because it needs the events-era Subscriptions code (P3b) to be
  the single writer of that addon in sequence. Renewal in M3 is by pay link.

### M5: platform center, dedicated Liwan company and verified console retirement
- Parts: V1 first; then V2, V4, C3 in parallel; C4 and C5 after C3. Then V5 establishes the dedicated ARM target, including a move only if fresh inventory shows it is needed (the owner's words for each deployment or transfer). Then V3. D3 remains held until seven actual operating days and the role, support and recovery gates pass.
  D3 waits until the switch and rollback commands of `deploy.restore` are on `main` and were used once
  on staging, because D3 deletes the only approver of the console restore.
- After it: the team sees workspaces' technical state, operations, releases, backups, health, AI
  provider and audit inside Liwan and withdraws a deletion request there; the Liwan instance is
  upgraded before customer pools; the CLI covers its authorized emergency scope; it does not replace an unavailable primary authority for new decisions.
- Decisions: none open (N4 closed 2026-12-22); V5 follows the [current topology and operational gates](../../operations/environment-bringup.md#liwan-topology), not the superseded B1–B8 checklist. D3 stays held for the actual operating and role gates.
- Order note: C3 does not depend on M4 and may start earlier.

### M6: the control-plane billing engine demolished
- Parts: D4, then X1 and D5 in parallel.
- After it: the control plane holds no money logic and no free-base field remains anywhere.
- Decisions: none open (J closed 2026-12-22, with the precondition of D4a).

## 7. Decisions

Closed: N4 (2026-12-22: a team member with the capability `workspaces.deletion.withdraw` withdraws a customer's deletion request in the platform center with a recorded reason; the CLI command `deletion-withdraw` stays for emergencies; starting a deletion or a restore stays outside the platform center), J (2026-12-22, owner's word «اعتمدها»: before any drop migration of the old billing engine's tables runs on a live control database, every non-draft invoice with its lines, seller snapshot, adjustments, payment attempts and events, uploaded receipts and orders is exported to an archive kept inside the Kingdom, readable without the old engine, with a recorded row count and checksum; a database that holds test data only is dropped after the evidence of that is recorded; then forward drop migrations, not a squashed baseline; the export is part D4a), N1 (2026-12-21 shared-production start, superseded in placement by the dedicated ARM target of 2026-12-29), N2 (no hard maximum; unpaid first invoice: 7 days of grace as a setting with notices, then
read-only with data kept, then ended; the customer agrees or signs and pays online), A, B, C, H, I, K (a single application's trial is opened by the team on request; `free_until`
on the line is the mechanism), N3 (the customer's switch stays; the team account has full
administration while it is on), the 72-hour rule (automatic refund, team alerted), Moyasar in
`liwan_payments`, OTP only, F (2026-12-21: a dedicated `integration_key` auth method with its own identity and
ACLs and no `sudo()`, namespace `/api/v1/integration/*`, every refusal the same 404), G (2026-12-21: the
website form posts browser-direct to the CRM intake with a publishable key, an origin allowlist and a human
check as a per-intake setting), E (2026-12-21: Subscriptions is its own sellable application, sold like every other
one and priced per customer by sales; what is sold stays a product in Products, and Subscriptions only repeats its billing each cycle), N5
(2026-12-21: the unified team account includes payroll and compensation by an explicit grant, only while
the customer's switch is on, and the switch text says so), D (2026-12-21: both activation ways from the
start; a paid invoice, by card online or a bank transfer the team records in Finance, activates
automatically, and the team can also activate by hand), L (2026-12-21 additional staging-host proposal, superseded in placement by 2026-12-29: use the independent x86 staging test control; its readiness and C2's staging proof remain gates), and the demo decisions of 2026-12-21: N6 (PR #1211 was fixed and merged with its
code and the earlier draft of the spec, and DG0 rewrote the spec in place right after), N7 (business
email only, the CRM intake's rule), N8 (updated by the owner on 2026-12-28 to require a human check, email code and independent SMS code), N9
(10 live demos, 30 days per email, re-entry with both original contacts verified again, and a busy screen that keeps the
lead), N10 (the CLI now, the platform center at M5), N11 (the exemption is written into the hosting
contract and the status log, landed in PR #1220), N12 (the code typed on the site, a 5-minute one-time
link, a 24-hour session, nothing sent from inside a demo), N13 (a demo never becomes a customer
workspace), N14 (2026-12-21 shared service choice, superseded on 2026-12-29 by the separate portable demo service, initially isolated on OVH; staging is on demand for tests only), N15 (5 and 5 messages and
50,000 cost units), N16 (2026-12-22: the four outward applications, Inbox, Telephony, Payments and Integrations, are shown read-only in a demo; the outward fences are unchanged), N17 (2026-12-22: one rule for everyone, the web rule that opens an application for reading is general, so a paying customer whose application left the subscription also sees its pages for reading; D18 of the demo spec), and the existing intake timing (form submit after the human check, before code confirmation); the final 2026-12-29 transfer is limited to mobile/email and demo source, replacing earlier reference/quote/lifecycle delivery. The values are operator config in the demo spec.

Open: none.

## 8. Verified and not verified

Verified in the code:
- Demo: the 17 code files of PR #1211 and the earlier draft of its spec are on `main` (merge commit
  `9a1b89c11`); `is_demo` is absent from `odoo-addons` (its only hits are the seeder, `demo_effect` and
  their tests); the tenant-deletion runner depends on customer and payment records
  (`apps/control-plane/src/commercial/tenant-deletion-plan.ts:32-41,61-77`); the restore-registry
  pattern the demo registry copies (`apps/web/server/utils/tenantRequest.ts:35-41`,
  `deploy/shared/guard.mjs:162-179`); the mail path
  (`apps/control-plane/src/public-site/contact-requests.ts:5-6,66`); the Turnstile verifier is used by
  find-workspace (`apps/control-plane/src/http.ts:14,414-419`, `apps/web/app/pages/find-workspace.vue:73`);
  `pages/demo/` needs no entry in `tools/arch_layers.json`; backup database lists come from the tenant
  registry file (`deploy/backup/cli.py:323`).
- Demo, read-only applications: the read and write levels of a feature already exist
  (`liwan_platform/models/entitlement_service.py:266-329`), every session route of the four outward
  addons declares its operation, and `/api/v1/me` carries `readable_features` and `writable_features`
  (`liwan_api/serializers/user.py:129-130`). Only two administrator roles of the four exist, `inbox_manager`
  (`liwan_inbox/models/access_service.py:83`) and `telephony_manager`
  (`liwan_telephony/models/access_service.py:63`); Payments and Integrations permissions sit on
  `system_admin`, which is always open (`liwan_payments/models/access_service.py:40`,
  `liwan_integrations_sa/models/access_service.py:33`, `entitlement_service.py:743-745`). The seeder on `main` still turns the four applications off
  (`deploy/demo/seed_demo.py:108-126`, `:639`), and DG2c changes it.
- A control-plane outage cannot lock a `saas` instance by itself. The effective state is computed
  locally from the stored profile (`liwan_platform/models/entitlement_service.py:72-83`); empty dates
  and no `trial_ends_at` never expire.
- `saas` requires `entitlement_source = control_plane` (`tenant_profile.py:55-56`), so the Liwan
  instance is a registered control-plane tenant.
- Deletion entry points today: customer `customer-http.ts:140-143` and `DeleteWorkspacePanel.vue`;
  vendor withdrawal `routes-b.ts:104-112`; the CLI has no deletion command (`admin.ts:53-214`).
- The team's trial tools are vendor routes `routes-b.ts:140-163`.
- The product has no gateway refund (`liwan_payments/README.md:9,83`).
- Root workspaces are `apps/*` and `packages/*` (`package.json:4-7`); the web image builds from
  `apps/web/Dockerfile`; `deploy/web` does not exist.
- `release.py` cannot order pools across hosts.
- Historical M0 source inspection: the console form cannot create a customer without a first order in shared mode, but
  `POST /v1/commercial/customers` can (`routes-b.ts:63-80`); a zero-total order activates with no payment
  step and no invoice, renews itself at `renewal_at`, and survives withdrawing its plan (section 6, M0).

Not verified:
- Demo: that no backup selects a `liwan_demo_*` database (no test proves it), that the device token
  skips the code step at entry (checked in the staging proof, AC-DEMO-11), the CRM parts P5 and DG3 as
  built (the demo spec section 3.3 states what the demo needs from them), the separate whole-service deployment and narrowed mobile/email/source API, the website repository, whether `me.capabilities` depends on a
  feature being writable, and that the edge routes inbound hook paths on a demo host.
- Open point for C6: the first admin's invitation sets a password on `/invite/accept`
  (`invitations.ts:48-50,170-184`, `apps/web/app/pages/invite/accept.vue:27,36`), against the OTP-only
  decision. Not checked: what `/login` asks for afterwards.
- Until D2 a tenant can still move itself to any public plan from its change page; only the absence
  of a public free plan protects M0 and M3.
- Historical inspection, 2026-12-22: no shared-to-dedicated re-registration tooling was found then. This is not a current source inspection or a mandate to move a workspace; V5 uses fresh inventory and the current operational gates.
- Whether Finance already has a customer-refund path that P4d extends, and how stock treats a
  prepaid quotation amount when the bridge creates the first invoice later (P4b).
- Whether vendor-admin shows a button for the vendor trial routes; the routes exist.
- Historical inspection, 2026-12-22: the shared worker could not deliver entitlement/status to a dedicated host then. Current delivery and the local-executor boundary require fresh evidence under the approved topology; that old gap number is not a current rule.
- Runtime proof of the 2026-12-29 outage contract: ordinary customer work survives loss of ARM under still-valid grants, while sensitive support and new control decisions fail closed; AI and commercial control functions must state their unavailable behavior.
- Whether the vendor-support account is created at provisioning today, and how one shared account
  signs in under OTP only (a shared mailbox or number, a security trade-off).
- Refund after a trial, the 72-hour rule, one-way ending and the returning customer on `main`.
- A Moyasar engine in Odoo CE or OCA 19; Paymob and Moyasar tokenization and refund on the accounts.
- The exact file list of D4 until C1 delivers its table; the exact trial-policy files of X1.
- The tenant page reading the statement through the portal token is a design choice of this plan; the
  alternative is a plain link to the portal.
- For the owner or his accountant to settle, not assumed by this plan: whether the company is still not
  VAT-registered (owner decision 2026-11-06, `docs/project-closure/saas-hosting-direction-status.md:147-150`),
  whether any real invoice was issued from the old billing engine on production, and the retention periods
  of the Commercial Books Law and the Zakat rules.
- C1 (PR #1228): `ended` is terminal in the entitlement seam and refuses delivery with `tenant_ended` (restore jobs excepted);
  nobody writes it yet and it is not pushed to Odoo. The customer-facing "ended, read-only" reason needs
  wording from the owner and belongs to parts C2 and P3a.
- `codex/helpdesk` and `codex/deploy-unified-backups` are live lanes of other sessions and may overlap
  P6a, C5 and V4.

## 9. Changes that need the owner

`Architecture-approved-by:` trailer (the owner adds it; agents never do):
1. V1: the `vendor` rank and the control-plane exception for `vendor/**` in `tools/arch_layers.json`.
2. D3: removal of the `vendor` entry from `commercial.pages`.
3. D2: only if it changes `commercial.pages.subscription` or moves a web folder
   (`tools/arch_policy.py --base` settles it).

Owner approval of the text, without a mechanical gate:
4. D3: retiring the hard rule VA1 in `tools/arch_policy.py` and in AGENTS.md (`AGENTS.md:247-248`, section
   "Architecture rules (R1–R10)"), R5's "`apps/vendor-admin` is the only vendor client" (`AGENTS.md:214`,
   same section), the vendor-admin check commands (`AGENTS.md:459-461`, section "Check commands") and
   the stage count (`AGENTS.md:289`, section "Git workflow", and `AGENTS.md:447`, section "Check commands").
5. 0.2: the machine-auth exception in "Product contracts".

Registering `liwan_subscriptions` (rank 4) and its two bridges (rank 5) is not a weakening.

## 10. PR grouping

- Sensitive, own PR each on the sensitive path: 0.1, 0.2, P1a, P1b, P2, P3a, P3b, P4a, P4b, P4c, P4d,
  P4e, P5, P6a, P6c, P7a, P7b, P7c, P7d, P7e, P7f, P7g, T1, S1, X1, DG1, DG2a, DG2b, DG2c, DG3, DG4a, DG4b, DG4c, C0, C1, C2, C3, C4, C5, C6, V1, V2, V3,
  V4, D1, D2, D3, D4a, D4.
- Ordinary, own PR each: P6b, P6d, DG4d, the V5 runbook.
- DG0's output is one docs PR: the rewritten demo spec and the demo rows of this plan. PR #1211 had
  merged with its code and the earlier draft of the spec, and DG0 rewrote the spec in place right after.
- The V5 move itself is an operation, not a PR.
- D5 carries the remaining documentation.

Execution constraints (owner, 2026-12-21: the fastest with the fewest errors):
- The independent review before every push stays, the owner's word for every deployment stays, and
  no secret goes to an external model. Speed comes from starting each part's review as soon as that
  part is finished and running reviews in parallel, never from skipping one.
- The shared worker slots are 16. When a wave needs more than the 13 existing lanes, the orchestrator
  adds lanes with `npm run wt -- lane add`; the owner authorized this for this plan.

## 11. Risks

- The control plane trusts the Liwan instance's claim of the acting user. Mitigation: no route starts
  a deletion or a restore, per-actor grants, audit, CLI revoke, a network allowlist in operator config.
- One unified team account is a single credential across every workspace whose switch is on. Rotate
  it, audit its sessions, keep the customer's switch.
- `customer_portal_url` carries a token inside an event and inside the entitlement delivery.
- Any authorized move of an existing Liwan workspace to the dedicated ARM target changes intake and event URLs; inventory and reconciliation must cover the source, target and switch window. New setup must not first create the superseded shared-production layout.
- V3 moves technical pages to the platform center; removal of the legacy console and its recovery paths remains blocked on seven actual operating days and verified role/support/recovery gates, not merely the center being served.
- In M3 the deal is recorded in Liwan and switched on by hand in the control plane; a missed manual
  step leaves a paid customer without access or an unpaid one with it.
- Dropping the old billing tables before the archive of D4a is verified would lose any issued invoices; D4 may not run on a live control database until the archive's row count and checksum are recorded.
- An Odoo addon outside `odoo-addons/` needs the catalog check, sudo gate, CI addons path and
  `tools/new_app.py` updated in V1.
