# LiwanOS runs on its own product

Status: approved direction (owner decision 2026-12-21), implementation not started. Plan with the owner decisions of 2026-12-21 applied. Planned against `main` at `31a2c1f2a`.
Pre-release, no live tenants: replace, do not layer; no transition shims.

## 1. Target

1. The LiwanOS company works in ordinary product applications: CRM, Sales, Customers, Products,
   Subscriptions, Finance and Payments, Helpdesk, Tasks, HR. Sign-in is the product's OTP code only.
2. Everything the team needs that the product lacks is built as a general feature with settings in the
   owning application (R6): external lead and ticket intake, in-product feedback and requests,
   customer external reference, product code, Subscriptions, signed outbound events, integration keys,
   Moyasar, saved card and automatic renewal, statement portal, payment reminders, product buy link.
3. The control plane becomes an engine: tenant registry, entitlements and covered-until, lifecycle,
   provisioning, releases, AI metering. It consumes Liwan's signed events through an adapter (the
   billing instance is operator config), writes delivery state and usage back with an integration key,
   and runs a reconciliation pull so a lost event never suspends a paying customer. The Liwan instance
   never calls the control plane for business flows.
4. One Liwan-only application, the platform center, is the only code that reads the control plane.
   It lives in a new top rank `vendor`, outside customer images.
5. Tenant deletion and restore stay CLI-only. The control-plane CLI is the break-glass entry when the
   Liwan instance is down.
6. Demolished: `apps/vendor-admin` and the control plane's vendor login, control-plane leads and
   contact requests, the control-plane billing engine, the web contact relay.

## 2. Business rules that are requirements (owner, 2026-12-20 and 2026-12-21)

| Rule | Owning part |
| --- | --- |
| Selling is by agreement per customer: no fixed plans, bundles or public prices | P3a (subscription lines carry the agreed price) |
| The seller founds the customer once in Liwan: company identity, applications, prices, a free founding period whose end date the seller sets | P2, P3a |
| The founding period ends with its first invoice. There is no drop to a free base | P4a |
| No refund after the founding period | P4a (no refund path on a subscription invoice once the period has ended) |
| A paid deal whose setup breaks is kept 72 hours, then refunded | P4a with P3b (delivery state `failed` for 72 hours makes the refund due and alerts the team) |
| A subscription ends one way: read-only, data kept | P3a (terminal `ended`), C1 (lifecycle) |
| A cancelled customer returns on a new agreement | P3a (a new subscription record; `ended` never reopens) |
| Deletion only at the customer's request, after a 30-day window | C1 keeps `tenant-deletion*`; the status log gains the row (section 9) |
| Unsubscribed applications are visible. A trial of one application is opened by the team after a request | P6d, T1, P3a (line-level free-until) |
| Changes and additions are requests to the team; the customer is told what happens next (PR #1218) | P6d, D2 |
| AI balance and storage are bought by the customer from the subscription page, with no team action | P7f, D2, C2 |
| Sales works in each customer workspace through one unified, visible account | C6 |
| The Liwan instance is like any tenant: `saas`, normal roles, a permanent all-apps entitlement | C4, section 8 |

### Interim on `main` (decision A)

Until the new money path is live, `main` keeps today's billing and the team applies the rules by hand.
Behaviour on `main` that contradicts the rules in that interim:

| Contradiction | Evidence |
| --- | --- |
| A trial drops to a free base | `apps/control-plane/src/commercial/free-base.ts`, `free-base-lock.ts`, route `customer-http.ts:163-166` |
| Fixed plans, bundles and quotes with a trial length taken from the plan | `commercial/plans.ts:16` (`trial_days`), `bundles.ts`, `quotes.ts` |
| A workspace manager starts a trial alone | `commercial/customer-http.ts:168`, `apps/web/app/pages/subscription/change.vue:74-75,161`, `apps/web/app/components/setup/SetupCapacityStep.vue` (removed early by T1) |
| The customer changes the subscription alone | `apps/web/app/pages/subscription/change.vue` |
| Not verified on `main`: the refund rule after a trial, the 72-hour rule (a 72-hour constant exists with another name, `paid-fulfillment-recovery.ts:20`), one-way ending, the returning customer | read the archive tags for the intended behaviour |

The `cp-*` stack is stopped. Reference only: tags `archive/2026-12-21-cp-tenant-change-request`,
`-cp-charge-seam`, `-cp-agreements`, `-cp-tenants-board`, `-cp-customer-return`,
`-platform-drop-post-trial`. Nothing is merged from them; a worker may read a tag to copy a rule's
logic into the part that owns it.

## 3. Design choices

- Subscriptions is its own rank-4 application `liwan_subscriptions`. It has models, a state machine,
  capabilities, a feature key and settings, so it cannot be a bridge (R3). It links through bridges
  `liwan_subscriptions_finance` and `liwan_sales_subscriptions`, and reaches Customers, Products and
  Payments (rank 3) from inside.
- Events and integration keys live in `liwan_integrations_sa`, which already owns
  `/api/v1/integrations`, secrets and `settings/integrations`. Applications register event types and
  key scopes through its registry.
- One machine identity. CRM and Helpdesk intakes are configuration records bound to a key scoped to
  that intake.
- Customer external reference and product code reuse stock `res.partner.ref` and
  `product.product.default_code` with a uniqueness rule. No second column.
- The vendor layer lives under a new root `vendor/` (`vendor/odoo-addons/liwan_platform_center`,
  `vendor/web-layer`), so customer images exclude it by construction. Its control-plane calls go
  through the web layer's server routes.
- "Liwan first" is a proof gate: a customer host refuses a commit unless the Liwan host's signed
  release proof for that commit is reachable. `release.py` orders pools inside one host only
  (`deploy/release/pools.py:5-7`, `deploy/release/README.md:647`).
- The control plane first gets a neutral entitlement seam that today's billing writes; the adapter
  writes the same seam later; demolition deletes the billing writers.
- The unified sales account reuses the existing vendor-support identity
  (`liwan_core.group_vendor_support`, `role_vendor_support`). It is already excluded from the paid
  seats (`liwan_platform/models/entitlement_service_seats.py:27-34`), shown as role `vendor`
  (`liwan_api/serializers/user.py:68`) and gated by the tenant's `support_access_enabled`
  (`liwan_platform/models/entitlement_service.py:95-126`).
- The tenant's subscription page reads the customer's statement from Liwan through the statement
  portal's public API with the portal token the control plane delivers, and renders it natively.
  This stays inside the commercial paths of `apps/web` and is hidden in `non_saas`.

## 4. Shared contracts (fixed before parallel work)

| Contract | Content | Home |
| --- | --- | --- |
| Event envelope | `{id uuid, type, version: 1, sequence, occurred_at, data}`; header `Liwan-Signature: t=<unix>,v1=<hmac-sha256(secret, t + "." + body)>`, five-minute tolerance; retries with backoff for 24 hours; one log row per attempt; manual redeliver; endpoint disabled after repeated failure with a bell notice | `packages/contracts/src/integrations/events.ts` |
| Event catalogue v1 | `subscription.created`, `subscription.updated`, `subscription.ended` (full `SubscriptionSnapshot`); `finance.invoice.paid` `{invoice id, customer external_ref, lines[{product_code, quantity}]}` | same |
| `SubscriptionSnapshot` | `id, revision (monotonic), external_ref, customer{id, external_ref}, company_profile{name, legal_name, tax_number, commercial_registration, address, phone, email, logo_url}, admin{name, login}, lines[{product_code, quantity, free_until?}], cycle, status(trial\|active\|suspended\|ended), founding_ends_on, renewal_date, covered_until, delivery_state(pending\|delivered\|failed), customer_portal_url, updated_at` | `packages/contracts/src/subscriptions/` |
| Write-back | `PUT .../subscriptions/{id}/delivery` `{state, reason?, workspace_url?, reported_at}`; `PUT .../subscriptions/{id}/usage` `{lines[{product_code, used, limit?}], reported_at}`; idempotent, last write wins by `reported_at` | same |
| Key scopes | `crm.leads.create`, `helpdesk.tickets.create`, `subscriptions.read`, `subscriptions.delivery.write`, `subscriptions.usage.write`; a key is hashed, shown once, rotatable, optionally bound to one record, rate limited, with last-used time | `packages/contracts/src/integrations/keys.ts` |
| Machine auth | Decision F. Default: auth method `integration_key`, a dedicated identity with ACLs and no `sudo()` (precedent `liwan_inbox/models/ir_http.py:12`), namespace `/api/v1/integration/*`, every refusal the same 404, listed in `tools/route_gate_allowlist.json` | AGENTS.md "Product contracts" |
| Request to the team | `{type(feedback\|issue\|app_trial\|subscription_change), subject, body, application?, page}` plus tenant and user identity added by the server; the answer carries the ticket number, the follow-up link and the text of what happens next | `packages/contracts/src/helpdesk/` |
| Buy link | `/pay/buy/<link token>`: a priced product, optional customer binding, quantity bounds; a visit opens an online order for that customer | `packages/contracts/src/payments/` |
| Shape check across the boundary | The control plane does not import `@liwan/contracts`; both sides test against JSON fixtures in `packages/contracts/fixtures/events/` | fixtures |
| Platform API | Control-plane routes `/v1/platform/*`, signed by the Liwan instance's service key, carrying `actor_user_id`; capabilities `workspaces.read`, `workspaces.suspend`, `operations.manage`, `releases.read`, `backups.read`, `health.read`, `ai_provider.manage`, `audit.read` | `packages/commercial-contracts/src/platform/` |

## 5. Parts

Size: S sensitive (money, authorization, schema, security, tenant isolation), O ordinary. Odoo
verification is the scratch block of `docs/agents/odoo-rules.md` with `--test-tags /<addon>`, written
`odoo:/<addon>`. No two parts write the same files; parts that share an addon run in sequence.

### Product

| Part | Goal | Owns | Depends | Size, difficulty | Acceptance | Verify |
| --- | --- | --- | --- | --- | --- | --- |
| 0.1 | Spec and zod contracts of section 4, fixtures; split by milestone (keys and intake for M1, requests for M2, subscriptions and buy link for M3, events for M4) | `packages/contracts/src/{integrations,subscriptions}/**`, fixtures, spec doc | F, G | S, ordinary | Fixtures parse on both sides | `npm -w packages/contracts test` |
| 0.2 | AGENTS.md text: machine-auth exception | AGENTS.md (orchestrator) | F | S | Owner-approved text | `python3 -B tools/arch_policy.py` |
| P1a | Integration keys and the `integration_key` auth, settings UI | `odoo-addons/liwan_integrations_sa/**` (sole writer through P1a, P1b), `apps/web/app/pages/settings/integrations/**` | 0.1 | S, hard | Wrong, rotated or disabled key gives the same 404; scope and record binding enforced; secrets never logged | `odoo:/liwan_integrations_sa` |
| P1b | Outbound endpoints, signed delivery, retries, delivery log, redeliver | same addon | P1a | S, hard | Signature verifies against the fixture; failed delivery retries and is logged | `odoo:/liwan_integrations_sa` |
| P2 | Customer external reference, product code, and the company identity fields a founding needs (legal name, tax number, commercial registration, address, logo) exposed as contract fields | `liwan_customers/**`, `liwan_products/**`, their contracts | 0.1 | S (schema), ordinary | Duplicate reference or code refused 422; privacy erase still clears them | `odoo:/liwan_customers,/liwan_products` |
| P3a | Subscriptions application: customer, lines with agreed price and quantity, cycle, founding end date set by the seller (extend or end with a recorded reason), line-level free-until for one application's trial, status machine with terminal `ended`, delivery state, usage with last-update time, settings, pages. Scaffold with `tools/new_app.py` | `odoo-addons/liwan_subscriptions/**`, `apps/web/app/{pages,components,modules}/subscriptions/**`, `packages/contracts/src/subscriptions/**`, locale file | 0.1, P2 | S, hard; design review of states first | Only legal transitions; `ended` never reopens; `revision` bumps on every change; feature and capability on every route; works in `saas` and `non_saas` | `odoo:/liwan_subscriptions` |
| P3b | Emits the three events, write-back routes, pull `GET ...?updated_since=` | `liwan_subscriptions` (after P3a) | P1b, P3a | S, hard | One event per change with the snapshot; stale `reported_at` ignored; a key without the scope gets 404 | `odoo:/liwan_subscriptions` |
| P4a | Bridge `liwan_subscriptions_finance`: first invoice at the founding end, cycle invoices, covered-until from payment, `finance.invoice.paid`, no refund after the founding period, refund due after 72 hours of failed delivery | new bridge | P3a (72-hour rule needs P3b) | S (money), hard | One invoice per cycle, idempotent; payment moves covered-until once; ZATCA and posting gates respected; the two refund rules tested | `odoo:/liwan_subscriptions_finance` |
| P4b | Bridge `liwan_sales_subscriptions`: an accepted quotation opens a subscription | new bridge | P3a | S, ordinary | Accept creates one subscription, decline none; both features checked | `odoo:/liwan_sales_subscriptions` |
| P5 | CRM lead intake: per-intake defaults, dedup by email or phone, rate limit, server mode; web-form mode per decision G | `liwan_crm/**`, `apps/web/app/pages/settings/apps/crm/**`, `packages/contracts/src/crm/**` | P1a | S, ordinary | Dedup updates the lead; the request after the limit gets 429; disabled intake 404 | `odoo:/liwan_crm` |
| P6a | Helpdesk ticket intake, rate counter on the three portal routes, the request types of section 4 | `liwan_helpdesk/**`, helpdesk settings page, `packages/contracts/src/helpdesk/**` | P1a | S, ordinary | Valid key creates a ticket on the right customer by external reference; wrong key, disabled intake, disabled feature give the same 404 | `odoo:/liwan_helpdesk` |
| P6b | Requester emails: acknowledgement with the portal link, notice on agent reply | `liwan_helpdesk` (after P6a) | P6a | O | One mail each; setting off sends none; internal notes never leave | `odoo:/liwan_helpdesk` |
| P6c | In-product feedback form: server route adds tenant and user identity and calls the configured intake | `apps/web/server/api/feedback/**`, `apps/web/server/utils/feedback-intake.ts`, `apps/web/app/pages/account/feedback*`, `AppUserMenu.vue` | P6a | S, ordinary | A tampered tenant id is ignored; unconfigured intake hides the entry; the success state states what happens next | `npm -w apps/web run lint` |
| P6d | Request-to-team entries: "request a trial" on an unsubscribed application's locked page, "request a change" on the subscription page; both post through P6c | `apps/web/app/components/subscription/LockedApplication.vue`, request components under `apps/web/app/components/shell/` | P6c | O | Unsubscribed applications stay visible; a request shows its ticket number and next step; no route starts a trial | `npm -w apps/web run lint` |
| T1 | Remove the tenant's own trial start | `apps/control-plane/src/commercial/customer-http.ts` (`POST /trial`), trial code in `apps/web/app/pages/subscription/change.vue`, `apps/web/app/components/setup/SetupCapacityStep.vue`, their tests | P6d for the replacement entry | S (authorization), ordinary | No customer route starts or converts a trial; the team's tools still do | `npm -w apps/control-plane test` |
| P7a | Moyasar as an ordinary provider for every tenant; check Odoo CE and OCA 19 for an engine first | `liwan_payments/**` (sole writer through P7a, P7b, P7c, P7f), `liwan_integrations_payments/**` | none | S, hard | Checkout, webhook signature, reconciliation, encrypted keys at parity with Paymob | `odoo:/liwan_payments` |
| P7b | Saved card on stock `payment.token`, off-session charge service, card removal | `liwan_payments` | P7a | S, hard | Token saved only with consent; a charge is idempotent per invoice; removal deletes it at the gateway | `odoo:/liwan_payments` |
| P7c | Statement portal: all invoices and payments, pay and renew, card management, by per-customer token; public read API for the tenant page | `liwan_payments`, `apps/web/app/pages/pay/**` | P7b | S, ordinary | Constant-time token; rate limited; never another customer's rows | `odoo:/liwan_payments` |
| P7d | Payment reminders: schedule setting, mail from the tenant domain with the pay link | `liwan_finance/**` (reminder files and settings) | none | S, ordinary | No reminder after payment; off sends none | `odoo:/liwan_finance` |
| P7e | Automatic renewal charge on the cycle invoice | `liwan_subscriptions_finance` (after P4a) | P4a, P7b | S, hard | One charge per invoice; a failure leaves the invoice open and notifies; never suspends by itself | `odoo:/liwan_subscriptions_finance` |
| P7f | Buy link for a priced product (general feature): a link opens an online order for the bound customer, paid on the pay page, invoiced when paid | `liwan_payments` (after P7c), buy-link settings page | P7c | S, ordinary | A link for a customer cannot be used for another; quantity bounds enforced; paid order yields one invoice | `odoo:/liwan_payments` |

### Control plane

| Part | Goal | Owns | Depends | Size, difficulty | Acceptance | Verify |
| --- | --- | --- | --- | --- | --- | --- |
| C1 | Neutral entitlement seam: revision store, covered-until, lifecycle (grace, suspend, one-way end read-only, deletion on request after 30 days). Delivery reads the seam, not orders | `src/commercial/delivery-target.ts`, `lifecycle.ts`, `suspension.ts`, `expiry-push.ts`, new `src/entitlements/**`, one migration | none | S, hard | Delivery tests pass through the seam; no delivery query names `orders` | `npm -w apps/control-plane test` |
| C2 | Billing-source adapter: event receiver (signature, idempotency by event id, revision ordering), product-code mapping from operator config, activation mode manual or automatic, write-back client, reconciliation pull, AI balance and storage credit from `finance.invoice.paid` | new `src/billing-source/**`, `src/config.ts` keys, one migration | 0.1, C1 | S, hard | Replay is a no-op; older revision ignored; a dropped event is repaired by the pull; no suspension while the pull has not succeeded since the last covered-until; one paid pack credits once | `npm -w apps/control-plane test` |
| C6 | Founding at provisioning: the provisioning job carries the company profile and admin from the snapshot; the workspace is created filled; the unified team account is created with the vendor-support role | `src/shared/onboarding.ts`, `provisioning.ts`, `packages/commercial-contracts/src/shared/**`, `liwan_platform` and `liwan_api` bootstrap, `liwan_core` role data | C2, P2 | S, hard | A provisioned workspace shows the logo, names, tax number and address; the customer admin can sign in; the team account exists, is visible, holds no paid seat | `npm -w apps/control-plane test` |
| C3 | Platform API and actor authorization: `platform_actors` per Liwan user id and capability, Liwan service identity, audit of every call | new `src/platform/**`, `packages/commercial-contracts/src/platform/**`, one migration | 0.1 | S, ordinary | Ungranted or revoked actor gets 403 and an audit row; no delete or restore route | `npm -w apps/control-plane test` |
| C4 | Break-glass CLI: `suspend`, `resume`, `operation-retry`, `operation-cancel`, `actor-grant`, `actor-revoke`, `entitlement-grant --permanent` | `src/admin.ts`, new `src/admin-cli/**` | C1, C3 | S, ordinary | Each works with the Liwan instance unreachable and writes audit | `npm -w apps/control-plane test` |
| C5 | Read models for the platform center: workspace technical state, operations, backups and restore drills, component health, host release status | `src/platform/read/**`, a host reporter under `deploy/release/` if needed | C3 | S, ordinary | Scoped and paged; host status marked stale when old | `npm -w apps/control-plane test` |

Migration numbers are allocated by the orchestrator.

### Vendor layer

| Part | Goal | Owns | Depends | Size, difficulty | Acceptance | Verify |
| --- | --- | --- | --- | --- | --- | --- |
| V1 | Rank `vendor`, rule that only `vendor/**` uses the control-plane client, check that customer images lack `vendor/` | `tools/arch_layers.json`, `tools/arch_policy.py`, tests, AGENTS.md, `docs/agents/repository-layout.md` (orchestrator) | none | S, ordinary | Policy fails on a control-plane import outside `vendor/`; baseline not grown | `python3 -B tools/arch_policy.py` |
| V2 | Odoo addon: feature `platform_center.enabled`, capabilities matching C3, built-in role | `vendor/odoo-addons/liwan_platform_center/**` | V1 | S, ordinary | No capability implied by `system_admin` | `odoo:/liwan_platform_center` |
| V3 | Web layer: workspaces, operations, releases, backups, health, AI provider, audit; server routes check session and capability and sign to C3 with the user id. Source moved from `apps/vendor-admin` | `vendor/web-layer/**` | V1, C3, C5 | S, hard | A user without the capability gets 403 from the server route; the client never supplies the actor id | `npm test` |
| V4 | Second artifacts `liwan-odoo-vendor` and `liwan-web-vendor` in the same signed release document, image set per pool by config, upstream-proof gate | `deploy/odoo/Dockerfile`, `deploy/web/**`, `deploy/production-images.json`, `deploy/image_pins.py`, `deploy/ci/publish.sh`, `deploy/release/{manifest,release,pools}.py`, tests, README | V1 | S, hard | Customer image has no `vendor/`; a customer host refuses a commit without the Liwan proof | deploy unit tests per `docs/testing.md` |

### Demolition (each its own PR)

| Part | Removes | Condition |
| --- | --- | --- |
| D1 | `apps/control-plane/src/leads`, `src/public-site`, `sales_manager`, `vendor.leads.manage`, `vendor.deals.approve`, `packages/commercial-contracts/src/leads.ts`, `apps/web/server/api/commercial/public/**`, `forwardPublicContact`, vendor-admin leads pages | P5 live on the Liwan workspace and the site posts to it |
| D2 | Reshape, not only removal: `/subscription` shows status, all payments, renew and pay (from P7c), the purchase panel (P7f), and request entries (P6d). Removes `change.vue`, `pay/`, `invoices/print`, self-service branches and the components behind them | P7c and P7f live; the snapshot delivers `customer_portal_url`; C2 delivering |
| D3 | `apps/vendor-admin/**`, `src/admin-auth/**`, `deploy/vendor-admin/**`, admin edge host, VA1 and its tests, the `commercial.pages.vendor` gate, vendor-admin CI stage | V3 covers every remaining page; C4 proven on staging; activation automatic |
| D4 | Billing engine: invoices, payments, transfers, receipts, saved cards, refunds, settlements, renewals, notices, pricing, plans, quotes, bundles, free base, trial files, payment adapters, `ai-topup` payment path, their tables | D2 and D3 merged; C2 automatic with the pull proven; decision J |
| D5 | Unused parts of `packages/commercial-contracts` and `packages/commercial-ui`, stale docs | D4 merged |

## 6. Milestones

### M0: the workspace exists (no code)
- Work: create the Liwan workspace, add the team with roles, connect the company WhatsApp number.
- After it: the team works in CRM, Helpdesk, Tasks and HR as they are.
- Decisions: where Liwan starts (section 7, N1).
- Unlocks: nothing.

### M1: website requests land in Liwan CRM
- Parts: 0.1 (keys and intake), 0.2, P1a, then P5. The website repository is repointed. Then D1.
- After it: a site visitor's request is a CRM lead with dedup; the team no longer opens the
  control-plane leads inbox.
- Decisions: F, G.
- Unlocks: D1.

### M2: tickets and feedback reach Liwan Helpdesk
- Parts: P6a, then P6b and P6c in parallel, then P6d and T1.
- After it: a customer user sends feedback, an issue, a trial request or a change request from the
  product, gets a ticket number, a follow-up link and mail; the team answers in Helpdesk. The tenant
  can no longer start a trial alone.
- Decisions: none new.
- Unlocks: removal of the self-start trial (T1).
- Order note: P6d's "request a change" entry on the subscription page is added here on the existing
  page and kept by D2.

### M3: subscriptions and invoices live in Liwan Finance
- Parts, first wave in parallel: P2, P7a, P7d. Then P3a; P7b after P7a. Then P4a and P4b in
  parallel; P7c after P7b; P7e after P4a and P7b.
- After it: the seller founds a customer, prices the applications and sets the founding end date in
  Liwan; invoices, Moyasar payment, saved card, automatic renewal, reminders and the statement portal
  work. The team activates the workspace by hand in vendor-admin.
- Decisions: E, founding-period limits and the unpaid first invoice (N2), K remainder.
- Unlocks: nothing yet. The control-plane billing engine is no longer used for new customers but
  stays until M6.
- Order note: the 72-hour refund rule is applied by hand here; it becomes automatic in M4 when
  delivery state is written back.

### M4: activation by events, purchase panel, founding data at provisioning
- Parts in parallel: P1b, C1, P7f. Then P3b after P1b; C2 after C1 and 0.1; then C6; then D2.
- After it: paying or signing founds the workspace filled with the company data and the unified team
  account; renewals extend coverage without team action; the customer buys AI balance or storage
  from the subscription page and sees all payments there.
- Decisions: D (manual first, then automatic), L.
- Unlocks: D2.

### M5: platform center, the independent Liwan instance, vendor-admin deleted
- Parts: V1 first; then V2, V3, V4, C3 in parallel; C4 and C5 after C3. Bring-up of the Liwan host
  and the move of the workspace (owner's words for each deployment). Then D3.
- After it: the team sees workspaces' technical state, operations, releases, backups, health, AI
  provider and audit inside Liwan; the Liwan instance is upgraded before customer pools; the CLI
  covers emergencies.
- Decisions: N1 if the move was deferred.
- Unlocks: D3.
- Order note: C3 does not depend on M4 and may start earlier when a worker slot is free.

### M6: the control-plane billing engine demolished
- Parts: D4, then D5.
- After it: the control plane holds no money logic.
- Decisions: J.

## 7. Decisions

Closed: A (interim on `main`, rules by hand), B (stack stopped and archived), C (`saas`, permanent
all-apps entitlement), H (purchase panel through a buy link), I (page shows payments and renew; the
rest is a request to the team), Moyasar in `liwan_payments`, OTP only.

Open, with the recommended default:

| Id | Decision | Options | Default |
| --- | --- | --- | --- |
| N1 | Where Liwan starts for M0 | An ordinary workspace on production now, moved to its own host at M5 by backup and restore; or wait for the independent host | Start now as an ordinary workspace |
| N2 | Founding period | (a) Maximum length: none, or a setting. (b) Unpaid first invoice: grace with reminders then payment suspension (read-only) then ended; or immediate read-only at the end date | No hard maximum, a default length in Subscriptions settings; grace of 7 days as a setting, then read-only suspension, then `ended` with data kept |
| D | Activation mode | Manual until the adapter is proven, then automatic; or automatic from the start | Manual first |
| E | Packaging of Subscriptions | Own sellable application; in the free base; priced inside Finance | Own sellable application |
| F | Machine auth | Dedicated `integration_key` method and namespace; or the public namespace with a key header and documented `sudo()` | Dedicated method |
| G | Website form | Browser-direct CRM intake with a publishable key, origin allowlist and a human check as a general setting; or the site's backend holds a secret key | Browser-direct |
| J | Control database | Forward drop migrations; or squash to a new baseline and recreate the staging control database | Forward drops |
| K | What remains of trials | A trial of one application for an existing customer: a line-level free-until date on the subscription; or a separate trial record | Line-level free-until |
| L | Proving ground | A second staging host for a Liwan instance, started on demand; or prove on production only | Second staging host |
| N3 | The unified team account | (a) The customer may switch its access off (`support_access_enabled`, today's behaviour) or not. (b) Its role: today's vendor-support capabilities or full administration of every application | Keep the switch, default on; widen the role to full administration |

## 8. Verified and not verified

Verified:
- A control-plane outage cannot lock a `saas` instance by itself. The effective state is computed
  locally from the stored profile (`liwan_platform/models/entitlement_service.py:72-83`): `active`
  unless `status` is suspended, or `valid_until` or `commercial_valid_until` is in the past. A
  permanent entitlement with both dates empty and no `trial_ends_at` never expires. No fallback to
  local policy is needed for the lock.
- `saas` requires `entitlement_source = control_plane` (`tenant_profile.py:55-56`), so the Liwan
  instance is a registered control-plane tenant and receives its entitlement once by delivery.
- The vendor-support account is excluded from paid seats and visible to the customer (section 3).
- `release.py` cannot order pools across hosts.

Not verified:
- How a permanent all-apps entitlement is granted on `main` today, before C1 and C4 exist.
- Whether the shared worker can deliver an entitlement to a dedicated host; M5 depends on it.
- What a `saas` instance loses during a control-plane outage besides the lock: AI balance pushes and
  the commercial routes of the web tier were not traced.
- Whether the vendor-support account is created at provisioning today, and how one shared account
  signs in under OTP only (a shared mailbox or number is the obvious answer and a security trade-off).
- The status log is `docs/project-closure/saas-hosting-direction-status.md`; the row for deletion at the customer's request after 30
  days must be added there by the orchestrator.
- Refund, 72-hour, one-way ending and returning-customer behaviour on `main` (section 2).
- A Moyasar engine in Odoo CE or OCA 19; Paymob tokenization.
- The tenant page reading the statement through the portal token is a design choice of this plan; the
  alternative is a plain link to the portal.
- `codex/helpdesk` and `codex/deploy-unified-backups` are live lanes of other sessions and may
  overlap P6a, C5 and V4.

## 9. Commits that need the owner's `Architecture-approved-by:` trailer

1. V1: the `vendor` rank and the control-plane exception for `vendor/**` in `tools/arch_layers.json`.
2. D3: removal of the `vendor` entry from `commercial.pages`.
3. D2: only if it changes `commercial.pages.subscription` or moves a web folder
   (`tools/arch_policy.py --base` settles it).

Registering `liwan_subscriptions` (rank 4) and its two bridges (rank 5) is not a weakening. Retiring
VA1 edits `tools/arch_policy.py` only; the owner's signature is recommended because a hard rule goes.

## 10. PR grouping

Own PR each: P1a, P1b, P3a, P3b, P4a, P5, P6a, P7a, P7b, P7c, P7e, P7f, T1, C1, C2, C3, C4, C6, V1,
V4, D1 to D4. Batched: P2 (one PR), P6b with P6c, P6d alone or with T1, P4b alone, P7d alone, C5
alone, D5 with docs.

## 11. Risks

- The control plane trusts the Liwan instance's claim of the acting user. Mitigation: no delete or
  restore route, per-actor grants, audit, CLI revoke, a network allowlist in operator config.
- One unified team account with full administration in every workspace is a single credential for
  all customers. It is the owner's choice; rotate it, audit its sessions, keep the customer's switch.
- `customer_portal_url` carries a token inside an event and inside the entitlement delivery.
- Moving the Liwan workspace to its own host at M5 changes the intake and event URLs; all are
  operator config and must be switched in one window.
- Under decision A the technical pages exist in vendor-admin and in the platform center until D3.
- An Odoo addon outside `odoo-addons/` needs the catalog check, sudo gate, CI addons path and
  `tools/new_app.py` updated in V1.
