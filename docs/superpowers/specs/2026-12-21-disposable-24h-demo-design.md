# 24-hour disposable demo: design

> **Topology amendment, 2026-12-29, revised owner decision.** The whole public 24-hour demo is a separate service, initially selected on OVH alongside the public Liwan website but isolated from it. Placement remains portable under section 2.3. Jeddah x86 staging runs on demand for tests and isolated simulations; it is not the permanent public-demo host. This supersedes the earlier staging-host assumption. The [topology owner](../../operations/environment-bringup.md#liwan-topology) and [diagram](../../operations/liwan-infrastructure.md) define the wider allocation.

> **Owner amendment, 2026-12-28.** D2, D7 and D9 now require both email and SMS. The dated status below describes the earlier planning checkpoint. The current public wire contract is `packages/commercial-contracts/src/demo.ts`.

> **Status, 2026-12-22:**
> - **Approved requirement:** the owner decisions of 2026-12-19, 2026-12-21 and 2026-12-22 in section 1. The owner approved every parameter of section 1 on 2026-12-21, and no parameter stays open. The table D1 to D8 of the earlier draft of this document was not confirmed as a whole. Each row was confirmed, changed or dropped on its own on 2026-12-21: D1 changed (the lead goes to Liwan's CRM), D2 changed (business email, the human check and one emailed code replace the SMS code), D3 confirmed, D4 changed (re-entry is by email with a fresh code, and a full pool keeps the lead), D5 changed (cooldown by email, and the operator commands move to the control-plane CLI), D6 confirmed, D7 changed (the lead carries a quote tag and a note, and no owner email is sent), D8 confirmed except its vendor-admin items, which are dropped. D15 changed on 2026-12-22: the four outward applications are shown read-only, and D18 (2026-12-22) makes the web rule that opens them general.
> - **Implementation state:** phase 1 is on `main`: PR #1211 (merge commit `9a1b89c11`) carries the golden template builder, the sample-data seeder, `demo_effect` and the host-init plumbing, together with the earlier draft of this document. This document rewrites that draft in place. Part DG2a, the Odoo demo mode and its fences, is on `main`. The first pass of DG2b, the outward fences of `liwan_ai`, `liwan_inbox`, `liwan_integrations_sa`, `liwan_notify` and `liwan_telephony`, is PR #1266. Part DG4b is PR #1276: demo hosts are served and isolated, host checks and the release know the demos, and the template build lock is hardened (section 9). It was checked with unit tests only, on no live stack. The second pass of DG2b, DG2c and the parts of phase 4 (section 15) are not in the code. The read-only policy of D15 (2026-12-22) is not in the code: the seeder on `main` still turns the four applications off and leaves them unreadable (`deploy/demo/seed_demo.py:108-126`, `:639`), and part DG2c changes it.
> - **Verification and release boundary:** no live-stack demo acceptance is recorded. Neither this document nor green checks allow a release tag, a staging or production deployment, or `LIWAN_DEMO_ENABLED=true` on a live host ([integration rules](../../agents/integration-rules.md)). `LIWAN_DEMO_ENABLED` is not turned on anywhere before the template build lock of section 9 is released.
> - **Supersedes:** [AC-09 public signup](2026-11-09-ac09-public-signup-design.md) for the public visitor entry. `/register` is already absent on `main`.
> - **Order with the plan:** the parts DG1 to DG4d and their rows are in [the runs-on-itself plan](../plans/2026-12-21-liwan-runs-on-itself.md), sections 5 and 6. The contracts of the CRM intake and the integration keys are in [the integration contract](2026-12-21-integration-keys-and-events-contract.md) (part 0.1, merged in PR #1221).

---

## 1. Owner decisions

All rows are owner decisions, except the two sentences of D15 that begin with "Design of", which are design defaults. D15's four applications are named by the owner; how the seeder expresses read-only is in section 8.2. The numbers are operator config under the key named in the row, so changing one changes no other section.

| # | Decision | Source |
| --- | --- | --- |
| D1 | The public entry stays stable. Only registration mobile and email become a sales lead in Saudi CRM marked with demo source; no quote, behavior or lifecycle is transferred | Owner, 2026-12-29 final clarification, replaces broader 2026-12-21 CRM delivery |
| D2 | The visitor gives name, company, business email and mobile. The CRM intake refuses free-mail domains. After the human check the visitor enters a code from email, then an independent SMS code for the same request. Both proofs are mandatory before entry. | Owner, 2026-12-28, supersedes email-only verification |
| D3 | Registration data is kept and demo data is wiped at 24 hours. There are no public prices. The owner activates a customer after a demo | Owner, 2026-12-19 |
| D4 | The public demo journey belongs to a separate service. Existing `apps/control-plane/src/demo/` modules are the reuse boundary, not proof of an implemented extraction. No foreign commercial service, customer-production control authority or vendor-admin demo screen is granted | Owner, 2026-12-21; service boundary amended 2026-12-29 |
| D5 | The demo is separate from the founding period and from a single-application trial | Owner, 2026-12-21 |
| D6 | At most 10 live demos at once (`LIWAN_DEMO_MAX_CONCURRENT`, 10). When the pool is full, the visitor is a lead and sees a busy screen with a quote button | Owner, 2026-12-21 |
| D7 | Cooldown of 30 days per email (`LIWAN_DEMO_COOLDOWN_DAYS`, 30). Re-entry requires the original email and mobile and fresh proofs of both. It reuses the same workspace and expiry. | Owner, 2026-12-21 and 2026-12-28 |
| D8 | The operator extends or drops a demo with `control-admin` commands now. The platform center adds the same action at milestone M5 through the C5 read models | Owner, 2026-12-21 |
| D9 | After both codes on the site, a 5-minute single-use link opens `/demo/enter`. The 24 hours start at allocation. Nothing is sent from inside a demo. | Owner, 2026-12-28 |
| D10 | Automatic deletion at 24 hours is an exemption written into the hosting contract (lifecycle item 5) and the status log, which landed in PR #1220. Demo databases are never backed up | Owner, 2026-12-21 |
| D11 | The in-demo banner is fixed: time left, sample data that will be deleted, do not type real data | Owner, 2026-12-21 |
| D12 | A paid workspace always starts clean. No demo data, quote, behavior, setting, record, file or database migrates at conversion | Owner, 2026-12-21; clarified 2026-12-29 |
| D13 | One separate demo service covers form, verification, provisioning, per-trial database/files, 24-hour expiry and purge. Initial target: OVH alongside, but isolated from, the public website. Other external or isolated domestic targets remain approved design options subject to operational gates. One selected target admits new demos; existing sessions finish where they began | Owner, 2026-12-29, supersedes staging-host placement |
| D14 | AI in a demo is capped: 5 assistant and 5 assist messages and 50,000 cost units | Owner, 2026-12-21 |
| D15 | All applications are open with seeded data. The four that work only through an external channel (Inbox, Telephony, Payments, Integrations) are shown read-only: the visitor opens their pages and sample records, and nothing in them can be created, changed, connected or sent. Nothing leaves the demo: the fences of section 6 are unchanged. Design of the depth: every list, record and settings page of the four opens read-only, and their `/new` and `/edit` pages show the locked page. Design of the sample state: the seeded WhatsApp channel and its connection show as not connected, and Payments lists the stock gateways as available and not enabled, with no sample transactions, so nothing false is shown as connected. The quote button behavior was recorded in the earlier design; transfer of its quote content is superseded by the contact-only boundary of section 2.3 | Owner, 2026-12-21 (outward channels closed); Owner, 2026-12-22 (the four applications are shown read-only) |
| D16 | Existing intake timing: form submission after the human check, before verification, with no code sent if intake is unreachable and bounded intake retry. Final transfer content is mobile, email and demo source only; the broader source payload is not approved | Owner, 2026-12-21 timing; 2026-12-29 final content boundary |
| D17 | Governance: `commercial_mode` stays `saas \| non_saas`. No new `sudo()`. No change to `tools/arch_layers.json` or `tools/arch_baseline.json`. No business overlay. Demo databases are never backed up, upgraded or counted in tenant health | Owner, 2026-12-21 |
| D18 | One rule for everyone: the web rule that opens an application's list, record and settings pages for reading is general, not a demo condition. A paying customer whose feature is readable and not writable (the application left the subscription) also sees those pages for reading. This reverses the behaviour recorded in the comment at `apps/web/app/modules/payments/manifest.ts:3-6`, and part DG4d removes that comment's old statement with the change | Owner, 2026-12-22 |

## 2. Flow and the owner of the entry

### 2.1 Existing source flow (broader CRM delivery superseded by section 2.3)

```mermaid
flowchart LR
  V["Visitor on the site /demo"] -->|"form + Turnstile token, CORS POST"| BFF["apps/web relay on the prospect host"]
  BFF -->|"service signature + visitor address"| CP["Existing control-plane demo modules"]
  CP -->|"integration key: create or match the lead"| CRM["Liwan company CRM, Saudi ARM"]
  CP -->|"mail-adapter: 6-digit code"| M["Visitor mailbox"]
  V -->|"email code"| BFF
  CP -->|"SMS after verified email"| SMS["Submitted mobile"]
  V -->|"mobile code"| BFF
  CP -->|"demo_effect clone / rotate / extend / drop"| EG["Effect gate"]
  EG --> PG["liwan_demo_12hex database and filestore"]
  CP -->|"atomic publish"| REG["demo-registry/registry.json"]
  REG --> EDGE["Edge guard, web, AI service"]
  V -->|"5-minute link /demo/enter#token"| EDGE
  EDGE --> ODOO["Shared Odoo, is_demo, nothing outward"]
  CP -->|"integration key: PUT lead reference"| CRM
```

Steps:

1. The site's `/demo` page collects name, company, business email, mobile, the Turnstile token and the language, and posts them cross-origin to `https://<prospect host>/api/commercial/demo/start`. The page URL, with its UTM query string, travels as `page_url`.
2. The relay checks `Origin` against `NUXT_MARKETING_SITE_ORIGINS` (the list the contact relay uses, `apps/web/server/utils/customer-commercial.ts:307-314`), strips cookies, signs the body and the visitor address, and forwards to `POST /v1/customer/demo/start`.
3. The demo engine runs `start`, cheapest check first: signature and nonce, the per-address start limit (5 in 10 minutes), shape (including the mobile format), Turnstile (fails closed), the CRM intake call, then the mail budget reservation and the code mail. A 422 on the field `email` from the intake (the control plane has already checked the shape) shows the visitor `business_email_required`. A bad mobile shape shows `invalid_mobile` before any call. After the intake call succeeds, the lead id is stored on the request row and a reference `{state: pending}` is queued. A mail budget refusal (per email, per address or global) comes after the intake call and keeps the lead. A per-email refusal sends nothing and gives the same answer as a send, so the answer does not reveal that the email asked recently, and the earlier code stays valid until it expires. A per-address or global refusal answers `rate_limited` ("try again shortly"). The answer is `{challenge_id, resend_after_seconds}` and is the same whether or not the email is in cooldown.
4. `resend {challenge_id, channel}` accepts only the current step. SMS delivery is impossible before email verification. A failed resend does not replace an existing proof.
5. `verify {challenge_id, channel, code}` charges the attempt before the response. A wrong code gives 422 `invalid_code`. Successful email verification consumes that code and returns `{outcome: "sms_required", challenge_id, resend_after_seconds, sent}`. If delivery failed, stay on the SMS step and offer a bounded resend. Only verification of the SMS for this request takes the allocation lock and proceeds in this order:
   1. A live session for this email (provisioning or active, not expired): a `reenter` handoff, no new slot, outcome `preparing`.
   2. A live cooldown claim for this email: outcome `cooldown`. The lead changes only by the note the intake call already added.
   3. Live sessions at the limit: outcome `busy`, reference `{state: refused, detail: «المقاعد ممتلئة»}`, no claim.
   4. Otherwise: a new session `demo_<12hex>`, an `initial` handoff, a 30-day claim, and outcome `preparing` with `{session_id, status_secret}`.
6. The worker runs `demo_effect clone` with `database`, `host`, `expires_at` (allocation time plus 24 hours), `login` (the visitor's email), `admin_name` and `company_name`. On success it seals the credentials in the handoff, publishes the demo registry, sets `registry_published`, marks the session `active` and queues the reference `{state: active, expires_at}`. On failure it marks the session `failed`, revokes the claim and queues `{state: failed}`. For a `reenter` handoff it runs `rotate_credentials`.
7. The site polls `status {session_id, status_secret}` and gets `preparing`, `ready {enter_url}`, `failed` or `expired`. The secret lives in `sessionStorage`, so the prospect host stays cookie-free. The page polls `status` at most once every 5 seconds.
8. The browser opens `https://demo-<12hex>.<domain>/demo/enter#token=<raw>`. The page removes the hash and posts the token to `/api/commercial/demo/enter`. The relay calls `POST /v1/customer/demo/redeem`, which returns the credentials once and wipes both sealed boxes in the same transaction. The relay signs in with the two hops the login route uses (`apps/web/server/api/auth/login.post.ts:78` and `apps/web/server/api/auth/device.post.ts:7`) and sets the 24-hour session cookie and the device cookie.
9. Inside the demo the banner shows. "Request a quote" opens `/demo/quote`. The relay proves `me.platform.is_demo`, and the control plane calls the quote intake (the same lead, by email match) and queues the reference detail «طلب عرض سعر».
10. At `expires_at` Odoo locks the workspace (`demo_expired`). The 60-second job marks the session `dropping`, unpublishes the host, runs `demo_effect drop`, marks it `dropped`, queues `{state: ended}` and clears the visitor's fields on the request row.
11. A later visit to the dead host gets a redirect to the site's `/demo-expired`, which carries the site's normal quote form. That form posts to the CRM intake like the contact form (decision G of the integration contract), and the email match lands on the same lead.

### 2.2 Existing entry and retry contract (CRM content narrowed by section 2.3)

In the existing implementation, control-plane demo modules own these endpoints. After the human check they create or match a lead through the broader CRM intake and write demo references. Section 2.3 replaces both the placement and CRM-transfer requirements; the separate service is not yet an implemented extraction.

- The visitor waits on a synchronous answer four times: code sent, code accepted, busy or cooldown, ready. The code check, the mail budget, the concurrency lock and the status secret need one transactional owner.
- A lead exists after every outcome that follows the intake call (code sent, mail limit, `busy`, `cooldown`, `failed`), because the intake call is the first effect of `start` after the human check.
- `liwan_crm` gains only general features: a lead reference that an external system attaches, and the rule that a lead keeps the intakes that created or matched it. No CRM code names the demo.
- The Liwan instance calls nothing. The control plane calls Liwan with a key, which the owner allowed (decision F of the integration contract).
- The demo needs no event. The merged catalogue lists `crm.lead.created` and its fixture `packages/contracts/fixtures/events/crm.lead.created.json` is on `main`. The demo does not consume that event and no part emits it. Part DG3 removes it (section 15).
- The event receiver core C0 has no demo handler. Only the demo handler that an earlier plan draft gave C0 was dropped. The receiver core never depended on the demo.
- P1b has no demo dependency. Its delivery job checks `_liwan_may_act_outward()` like every outward cron, which also fences it in a demo.

If the CRM cannot be reached, `start` fails closed: no code is sent, the visitor sees "try again shortly", the request row is kept, and an outbox job retries the intake for 24 hours so the request still becomes a lead. The company CRM is on Saudi ARM and does not share the demo Odoo service. After `start`, nothing waits on the CRM: reference writes are queued and retried, and the last write wins by `reported_at`.

### 2.3 Whole-service placement and approved CRM boundary

The owner selected OVH alongside the public Liwan website as the initial target for the whole visitor journey, isolated from the website's services, storage, credentials and resources. Form collection, human/email/SMS verification, allocation, Odoo/Nuxt, per-trial database and files, 24-hour expiry and purge belong to that demo service. Placement stays portable: other approved options may include economical external hosting outside Saudi Arabia or isolated domestic capacity, including separate resource-limited services on a production host only after future approval. The public entry and Saudi CRM endpoint stay stable.

Operator-controlled configuration selects one approved target for new demos. Existing sessions finish on their recorded target without interruption, automatic migration or silent fallback. If the selected target fails, new allocation fails clearly. Protect the current staging trial until expiry. Jeddah x86 staging runs on demand for tests and isolated simulations, not as the permanent public-demo host.

The final owner clarification limits transfer to Saudi CRM to the registration mobile and email as a sales lead marked with the demo source. No names, company details, quotes, lifecycle/behavior, settings, demo records, files or database are transferred. CRM remains in the Liwan company on Saudi ARM; customer workloads, primary control and permanent backups also remain in Saudi Arabia. The paid workspace always starts clean. No demo data migrates at conversion, and there is no optional content-transfer gate left open.

**Registration and callback (owner decision, 2026-12-29).** The registration intake runs after the human check and before the verification codes. A lead alone does not prove ownership of the contact. The server builds the CRM record from registration email and mobile and a fixed record title. The CRM intake supplies the source. The callback page keeps the stable `/demo/quote` link. The authenticated POST accepts exactly an empty JSON object and no message or contact input. The service resolves the original contact from the active demo. Staff support cannot request a call for a visitor. Keep origin, session, rate, expiry, and tenant checks.

The two distinct secret keys grant only `crm.leads.create` on their own intakes in the same Liwan company. Configure matching by normalized email or phone for open leads and give the callback intake a distinct tag, so a matching lead surfaces the request to sales. Configure both intakes and prove a repeated callback and a lost reply do not create a second open lead before activation. Do not send historic notes or lifecycle references, including retries from earlier releases. CRM integration does not authorize a copy to any paid workspace. The earlier broad delivery design below is historical where it differs from this paragraph.

**Updating the public demo.** After acceptance on staging, automatically prepare the same approved release with a separate clean demo template and test it before routing new visitors. Keep at most two versions running. Pin every existing trial to its original slot until expiry and cleanup. With both occupied, retain only the latest successful pending release. An admission failure or a failed smoke test never changes a live trial's slot. This is a deployment requirement, not evidence that the current shared release command can update two independent slots.

Before activating any target, record privacy/provider assessment, cross-border processing/transfer decisions where applicable, explicit resource purchase and deployment approval, isolation from the website and commercial services, and end-to-end expiry/purge evidence. OVH is the initial design destination; this document implements no service and authorizes no purchase, live migration, deployment or foreign commercial service.

## 3. Existing broader CRM contract (superseded target)

The contract is the merged integration contract (`2026-12-21-integration-keys-and-events-contract.md`, sections 8, 9 and 12). The demo adds only what is listed under "Additions" here, and part P5 and part DG3 implement them. Until DG3 edits the integration contract, this document overrides that contract's draft notes on the event `crm.lead.created`, the scope `crm.leads.reference.write` and the lead reference shape.

### 3.1 Calls the demo service makes

| Call | Shape |
| --- | --- |
| Create or match a lead | `POST /api/v1/integration/crm/leads` with `Authorization: Bearer <secret key>` and scope `crm.leads.create`. Body `{name, email, phone, company, message?, page_url}`. Answer `202 {status: "received", lead_id}` |
| Refusals the control plane maps | 422 `invalid` on field `email` after its own shape check is `business_email_required`. 422 on field `phone` is `invalid_mobile`. 429 `rate_limited` and any 5xx show "try again shortly" and queue the retry. The uniform 404 (a wrong key, a disabled intake or feature) also fails closed and raises an operator alert |
| Write the demo state | `PUT /api/v1/integration/crm/leads/{lead_id}/reference` with scope `crm.leads.reference.write`. Body `{kind, id, title, state, detail?, url?, expires_at?, reported_at}`. Answer `200 {applied: boolean}`. A `reported_at` older than or equal to the stored one gives `{applied: false}`, and one more than 300 seconds ahead gives 422 `invalid` on `reported_at`, as in the subscription write-back |

The reference shape for kind `demo`:

| Key | Value |
| --- | --- |
| `kind` | `demo` |
| `id` | the demo request's UUID, the same for every write of that request |
| `title` | «تجربة النظام» |
| `state` | `pending` (waiting for the code, or preparing), `active`, `ended`, `failed` or `refused` (capacity) |
| `detail` | display text supplied by the caller, like `title` (Arabic, for example «المقاعد ممتلئة» or «طلب عرض سعر»), or empty. `liwan_crm` shows it and never interprets or translates it (R6) |
| `url` | empty: a seller has no entry to a demo |
| `expires_at` | the demo's end, set while `active` |
| `reported_at` | the control plane's clock at the write |

A lead holds one reference per kind. A later demo of the same lead replaces the earlier one by the last-write rule.

### 3.2 Configuration in Liwan's workspace

Two intake records and two secret keys, all configuration and no code:

| Intake | Mode and rules | Key |
| --- | --- | --- |
| Site demo | `mode: server`, source «تجربة الموقع», `business_email_only: true`, `human_check: off`, dedup `email_or_phone` | Holds `crm.leads.create` and `crm.leads.reference.write`, bound to this intake |
| Demo quote request | `mode: server`, the same source, tag «طلب عرض سعر», `business_email_only: true`, dedup `email_or_phone` | Holds `crm.leads.create`, bound to this intake |

The site's own quote form (the expired page and the normal quote form) posts browser-direct to the site's web-form intake with a publishable key (decision G). That intake carries the same tag.

### 3.3 Additions to P5 and DG3

- A lead keeps every intake that created or matched it. A key bound to an intake writes a reference only on a lead that intake created or matched. Any other lead gives the uniform 404. Without this rule a visitor already known from the contact form could not get a demo state on the lead.
- On a dedup match the intake's tags are added to the lead, and no other field is overwritten. The quote intake relies on this to mark the lead.
- The reference write, its table and its card are part DG3. Part P5 owns the intake and the stored intakes of a lead.

## 4. Source ownership of pages and relay

The table identifies existing source locations. The target places all visitor stages, including the form and verification, in the separate demo runtime; repository ownership does not split its runtime across Saudi and external hosts.

| Piece | Home | Why |
| --- | --- | --- |
| `/demo`: form, code entry, waiting, busy, cooldown, failed, each with the quote button (WS1). It polls `status` at most once every 5 seconds | The website repository, outside this repository | The site owns its design and its Turnstile site key |
| `/demo-expired` with the quote form (WS1) | The website repository | It is the site's ordinary quote form, with no product code |
| Relay `POST /api/commercial/demo/{start,resend,verify,status}` with the CORS preflight | `apps/web/server/api/commercial/demo/**`, served on the prospect host | Inside `commercial.allowed` (`apps/web/server/api/commercial/`). The control plane is never public |
| `POST /api/commercial/demo/enter` and `POST /api/commercial/demo/quote` | The same directory, served on demo hosts only | They need the tenant session hop |
| `/demo/enter` and `/demo/quote` | `apps/web/app/pages/demo/` | They run on the demo host, import no commercial contract and call the relay with plain `$fetch` |
| The shared relay helpers (signing, origin check) | New functions in `apps/web/server/utils/customer-commercial.ts` | It is the only allowed helper file. A new helper file would grow `commercial.allowed` and need the owner's `Architecture-approved-by:` trailer |

`tools/arch_layers.json` does not change. `web_apps` lists application folders for R3, and `pages/demo/` is a platform folder like `pages/account`. `layers_weakened` (`tools/arch_policy.py:788`) flags only a grown `allowed` list, a changed page gate or a moved application folder, and the page loop is at `tools/arch_policy.py:953`. `/demo/enter` is a public page (`definePageMeta({ access: 'public' })`), because it opens before any session exists and `apps/web/app/middleware/auth.global.ts:31` lets only public pages through. The guard route and `isDemoHost` in `tenant-boundary.ts` gate it by host alone, so it is 404 outside a demo host. `/demo/quote` is a signed-in page, and its `app/middleware/demo.ts` reads `me.platform.is_demo` and returns 404 otherwise, which also hides it in `non_saas` (R8).

The demo request schemas live in `packages/commercial-contracts/src/demo.ts` (new), outside `src/commercial/**`, so the cleanup of part D5 does not touch them.

## 5. Identifier binding

One random lowercase 12-hex id binds every layer.

| Artifact | Format | Regex |
| --- | --- | --- |
| Slug | `demo-<12hex>` | `^demo-[a-f0-9]{12}$` |
| Host | `demo-<12hex>.<domain suffix>` | `^demo-[a-f0-9]{12}\.[a-z0-9-]+(?:\.[a-z0-9-]+)+$` |
| Tenant id | `demo_<12hex>` | `^demo_[a-f0-9]{12}$` |
| Database and filestore | `liwan_demo_<12hex>` | `^liwan_demo_[a-f0-9]{12}$` |
| Golden template | `liwan_demo_template_<img16>_<mod16>` | `^liwan_demo_template_([0-9a-f]{16})_[0-9a-f]{16}(?:_build)?$` (53 characters, 59 with `_build`) |

`'demo-'` joins `RESERVED_PREFIXES` in `packages/commercial-contracts/src/workspace-slug.ts:10`, so no paying tenant can claim a `demo-*` host.

## 6. Odoo demo mode and outward fences (DG2a, DG2b)

### 6.1 `liwan_platform` (DG2a)

The version is the next free one after `19.0.1.16.0` at implementation time (expected `19.0.1.17.0`), with `migrations/<version>/`. The part does not stack on the archived `platform-drop-post-trial`, and the `post_trial_*` fields stay untouched until X1.

Schema on `liwan.tenant.profile` (`models/tenant_profile.py`):

- `is_demo`: Boolean, required, default False, `copy=False`.
- `demo_expires_at`: Datetime, naive UTC like `fields.Datetime.now()`, empty in the sealed template.
- SQL constraints: `CHECK (is_demo OR demo_expires_at IS NULL)` and `CHECK (NOT is_demo OR commercial_mode = 'saas')`.
- Both names join `POLICY_FIELDS` (`models/entitlement_service.py:16`), so only `OPERATOR_CONTEXT` (`'liwan_platform.operator_policy'`) writes them.

State and lock:

- `_liwan_effective_state()` (`entitlement_service.py:72`) returns, in order: `suspended`, `demo_expired` (when `is_demo` and `demo_expires_at <= now`), `payment_suspended`, `expired`, `active`. In the sealed template `demo_expires_at` is empty, so the state stays `active` and seeding works while outward channels are already blocked.
- `class LiwanDemoExpired(AccessDenied)` is raised by `_liwan_assert_login_allowed` (`:114`) after the password check, as `LiwanTenantSuspended` is. For `demo_expired` that method, `_liwan_session_forbidden` (`:122`) and `_liwan_assert_lifecycle` (`:289`) skip the `_liwan_support_login_allowed` branch, so a vendor-support user gets no bypass. `_liwan_session_forbidden` returns True for `demo_expired` for every signed-in user. `_liwan_assert_lifecycle` raises `LiwanAccessRule('demo_expired', ..., status=403)`, and `_liwan_guard_api` (`:155`) answers `demo_expired` in place of `tenant_suspended` when the state is `demo_expired`. `liwan_api/controllers/common.py:187,220,561` call them.
- `ir_http.py` (`:179-183`) and `ir_websocket.py` (`:26`) inherit the lock through `_liwan_session_forbidden` and need no change. API paths are exempt from the session check in `ir_http.py` and are locked through `_liwan_guard_api` and `_liwan_assert_lifecycle`. `ir_binary.py:22` lists `('suspended', 'payment_suspended')` for tokened downloads, and `demo_expired` joins that tuple. `read_only_guard.py:254` tests `payment_suspended` only and stays unchanged. The expired session is logged out.

Outward predicates (zero new `sudo()`):

- `_liwan_external_comms_allowed(profile=None) -> bool` returns False only when `profile.is_demo`. It reuses `_liwan_profile()` (`entitlement_service.py:52`) and its documented `sudo()`, and it tolerates `not self.env.registry.ready`. Paid tenants in `payment_suspended` or `expired` keep it True, so their login codes and password resets still work.
- `_liwan_may_act_outward()` exists today as "state is active" (`entitlement_service.py:86-92`). It becomes "external comms allowed and state is active". That one change fences every existing caller.
- `liwan_platform` inherits `liwan.outbound.mail` and `ir.mail_server` (new `models/outbound_mail.py`) and `liwan.sms.gateway` (new `models/sms_gateway.py`, overriding `_liwan_sms_available` and `_liwan_send_authentica` only) to stop transport in a demo before a socket opens. It overrides `_liwan_mobile_required` (defined in `liwan_core/models/access_service.py:763`) in `models/access_service.py` to return False in a demo. `liwan_core` is not touched (R1, R4).
- The two `is_demo` conditionals of the seeder (`deploy/demo/seed_demo.py:643-645` and `:2040-2045`, the last block including the `hasattr(entitlement, '_liwan_external_comms_allowed')` branch) and the phase 1 test that expects their absence (`deploy/test_demo_seed.py:169-179`) become unconditional in DG2a. The seeder tolerates a missing field today, but `demo_effect` clone and drop need it (`tools/shared_saas_lifecycle/demo_effect.py:65` for the drop check and `:291` for the clone write). No demo can be cloned or dropped before an image with DG2a is released.

### 6.2 Fence matrix (DG2b)

Each channel is guarded at the transport and at the API or cron surface. The API answer is `403 {code: 'demo_external_disabled'}` for the applications that stay on (mail domain, ZATCA, AI). For the four read-only applications the feature gate answers `403 feature_not_included` first; their fences are tested at the model level and on read routes that reach an outward call.

| Channel | Transport fence | API or cron guard | Demo behavior |
| --- | --- | --- | --- |
| Mail (account SMTP and business OCI mail) | `liwan_platform/models/outbound_mail.py` blocks `ir.mail_server.send_email` before stock `_connect__()` opens a socket, `_liwan_sender()` returns None, and `_liwan_send_after_commit` does nothing | `liwan_notify/models/{mail_send,mail_mail,mail_domain,mail_domain_oci}.py` and `controllers/mail_domain.py` answer 403 | No SMTP socket or OCI call. Business actions skip mail cleanly |
| SMS and sign-in codes | `liwan_platform/models/sms_gateway.py`: `_liwan_sms_available()` returns False, so core `_liwan_send` raises `ValidationError('channel_unavailable')` for SMS before any provider, and `_liwan_send_authentica` raises it too. The email code goes through the mail transport fence above and queues nothing | `_liwan_mobile_required()` returns False in a demo (`liwan_platform/models/access_service.py`) | No SMS call. No user is blocked by the mobile gate |
| Social and messaging | `liwan_integrations_sa/models/{connection,connection_oauth}.py` and `liwan_inbox/models/{channel,channel_tiktok}.py` refuse OAuth, probe, connect and bind | Write controllers answer 403. The crons already check `_liwan_may_act_outward()`. `liwan_inbox/adapters/media_download.py` is guarded | No Meta, WhatsApp, TikTok or Twilio call or media fetch |
| Telephony | `liwan_telephony/models/agent_client.py`: `_liwan_config()` returns `(None, None)`, `_liwan_request()` raises 403, the post-commit hook does nothing | `models/telephony_cron.py` | No PBX call |
| ZATCA | `liwan_finance/models/zatca_runtime.py`: for `sa_zatca` the journal compatibility is False and the move applicability is None in a demo, and the OTP wizard raises `UserError` | `models/zatca_service.py` answers 403 | A 15% VAT invoice posts with Phase 1 TLV QR codes and no `account.edi.document` row |
| Payment gateways | `liwan_payments/models/payment_provider.py`: `_send_api_request` and `_liwan_payments_sync` raise `UserError` in a demo | `controllers/providers.py` checks first and answers 403. `payer_service.py` returns no options and its start answers 403. `payment_transaction.py` reconcile does nothing | No gateway call |
| Signed outbound events (P1b) | P1b's delivery job checks `_liwan_may_act_outward()` | Acceptance line of P1b, no DG file | No event leaves a demo |
| AI | `liwan_ai/models/knowledge_indexer.py` stays behind `_liwan_may_act_outward()`, `ai.knowledge = False` and `knowledge_enabled = False` | `models/ai_audit.py` uses `_liwan_effective_state() == 'active'` in place of `_liwan_may_act_outward()`. `controllers/settings.py` refuses `provider_mode='tenant_key'`, `external_send='approve'`, `knowledge_enabled=True` and `POST /api/v1/ai/config/authorize` | The platform assistant runs inside the caps of D14 and nothing else |
| Cron | `liwan_shared_dbselect/__init__.py`: `list_cron_dbs()` (`:91`) skips every database with prefix `liwan_demo_` before `database_schema_problem()` (`:80`) | `list_connectable_dbs()` (`:46`) still serves them over HTTP | Cron workers never connect to a demo database |

The seeder sets the demo policy: the feature keys of `inbox`, `telephony`, `payments` and `integrations` stay off in `features` and are listed in `retained_read_features`, so their read routes answer and every write route answers `403 feature_not_included` from the existing feature gate (`liwan_api/controllers/common.py`, `requires_feature`), before any fence is reached. The fences of this matrix are independent of that policy and stay required, because read routes of these applications can reach an outward call. The fences sit on the outward call and the API surface, never on plain row creation, so the seeder can create the sample rows. The seeder on `main` still turns the four off and leaves them unreadable; part DG2c changes it. The policy also carries the AI caps of D14.

## 7. The `me` contract (DG2a)

- `liwan_api/serializers/user.py` `dump_platform()` (`:90`) always emits `is_demo: bool` and `demo_expires_at: string | null` (ISO-8601 UTC), and `state` emits `demo_expired` once expired.
- `packages/contracts/src/common/me.ts`: `TenantStateSchema` (`:29`) adds `demo_expired`. `MePlatformSchema` (`:30`, strict) adds `is_demo: z.boolean()` and `demo_expires_at: z.string().nullable()`, both required. Every fixture and mock that builds the `platform` object is updated in DG2a: the files that hold `readable_features` under `apps/web/{app,stories,e2e,tests,server}` and `e2e/tests` (about 70), because `MeSchema.parse` in `apps/web/app/composables/useMe.ts:53` rejects a `me` without the two fields. The serializer and the schema match exactly, because the product is pre-release and keeps no optional field for old fixtures.
- `liwan_api/controllers/auth.py` maps `LiwanDemoExpired` to `ApiError(403, 'demo_expired', ...)`.
- `packages/contracts/src/auth/two-step.ts`: `demo_expired` joins `DOUBLE_STEP_ERROR_CODES`. `ERROR_KEYS` in `apps/web/app/components/auth/loginFlow.ts:8` is a `Record<DoubleStepErrorCode, string>`, so DG2a adds its `demo_expired` key and the matching `auth.demoExpired` key in `apps/web/i18n/locales/{ar,en}/common.json`. DG4c takes those two files after DG2a.

## 8. Golden template, seeder and `demo_effect` (phase 1 on `main`, extended by DG2c)

### 8.1 Sealing fix (`deploy/release/tenant_template.py`)

Seeding meetings and appointments creates `calendar.attendee` rows with a stored callable-default `access_token`. `('calendar.attendee', 'access_token')` is in `IDENTITY_RECORD_TOKENS` (`tenant_template.py:73`), so `build_check_script()` accepts it at seal time and `identity_script()` regenerates every `calendar.attendee.access_token` on each clone.

### 8.2 Seeder (`deploy/demo/seed_demo.py`)

- The bullets below describe the seeder after DG2c. On `main` it differs in three places: `retained_read_features` holds only the keys that are on (`seed_demo.py:639`), no row of the four outward applications is seeded, and the read-only and no-secret assertions do not exist.
- It runs by piping `deploy/demo/seed_demo.py` on stdin to `odoo shell -c /etc/odoo/odoo.conf -d <build_db> --no-http` with a `saas` `LIWAN_COMMERCIAL_CONFIG` JSON, matching the stdin script pattern of `release.py`, because `deploy/odoo/Dockerfile` does not bake `deploy/demo/` into the image. Pure constants and helpers (`DEMO_FEATURES`, `DEMO_USERS`, `SEED_MARKER = 'LIWAN_DEMO_SEED:ok'`, the IBAN check) import without Odoo for the static tests in `deploy/test_demo_seed.py`.
- Tenant policy and AI caps: it writes `commercial_mode='saas'`, `entitlement_source='control_plane'`, `is_demo=True`, `demo_expires_at=False`, `status='active'`, `solution='platform'` and `tier='enterprise'` under `OPERATOR_CONTEXT`, and validates `DEMO_FEATURES` against `env['liwan.feature.registry']._liwan_feature_map()`. `retained_read_features` is every key that is on plus the 14 read-only keys of the four outward applications.
  - Platform limits: `users.limit=25`, `branches.extra_limit=5`, `storage.limit_mb=2048`.
  - Open applications: `pmo.*` (`projects.max_projects=100`), `tasks.enabled`, `hr.*` (all sub-features), `crm.*`, `sales.enabled`, `finance.enabled`, `inventory.enabled`, `purchase.enabled`, `helpdesk.*`, `meetings.enabled`, `appointments.enabled`, `chat.enabled`, the base applications `liwan_documents` and `liwan_operations`, and the shared services `liwan_customers` and `liwan_products`.
  - Outward applications, read-only (D15): `inbox.enabled`, `inbox.whatsapp`, `inbox.templates`, `inbox.automation`, `inbox.flows`, `inbox.reports`, `inbox.catalog`, `inbox.campaigns`, `telephony.enabled`, `telephony.recording`, `telephony.queues`, `telephony.ivr`, `payments.enabled` and `integrations.enabled` are `False` in `features` and present in `retained_read_features`. `inbox.messages_out=0` and `inbox.campaign_recipients=0`; `inbox.channels` and `telephony.extensions` equal the seeded counts. Their sample rows are created under a seeding grant inside the seeder's one transaction, and the final policy is written before the assertions. They are also fenced at the transport (section 6).
  - Capped AI: `ai.enabled=True`, `ai.messages.monthly=5`, `ai.assist.monthly=5`, `ai.balance.granted=50000`, `ai.allowance.trial=0`, `ai.allowance.monthly=0`, `ai.tool_calls.per_run=5`, `ai.output_tokens.per_run=1024`, `ai.tokens.monthly=0`, `ai.knowledge=False`.
- The deterministic Saudi Arabic dataset:
  - A root company `شركة الروابي للحلول التقنية` (Riyadh, SAR, Saudi 15% VAT `310123456700003`, `l10n_sa_api_mode='sandbox'`) and an active Jeddah branch (`liwan.tenant.branch`).
  - Eight internal users (`base.user_admin` and seven colleagues) with `@alrawabi.demo.liwanos.com` logins, `Asia/Riyadh`, synthetic Saudi mobiles (`+966500000001` to `+966500000008`) and ISO 13616 synthetic IBANs. `base.user_admin` is active, has `liwan_core.group_vendor_support` removed (so it never bypasses `demo_expired`), and holds every `_liwan_entitled_admin_roles()` role plus `role_employee` across the root and the Jeddah branch, and the roles `inbox_manager` and `telephony_manager`, which `_liwan_entitled_admin_roles()` does not open while their features are off. Payments and Integrations permissions sit on `system_admin`, which is always open.
  - Relative-dated records across the open applications: 6 customers and 3 vendors, 8 products and services, validated stock receipts and deliveries, 3 purchase orders, posted 15% VAT invoices, bills and payments with an annual `mis.budget.by.account`, 5 sales orders, 6 CRM leads with unique phones, 3 PMO projects with objectives, milestones, tasks and a pending change request, 4 personal tasks created as `env(user=admin.id)`, 4 HR departments with 8 employees, compensation, leaves, a payroll run and a pending expense claim, 5 support tickets, 4 documents with small UTF-8 text files (under 100 KB), 2 approval processes with 3 operation requests, 3 meetings with resolutions, 2 booking types with 3 appointments, 3 chat channels with messages, `liwan.ai.settings` (`provider_mode='platform'`, `monthly_spend_ceiling=50000`, `external_send='draft_only'`, `knowledge_enabled=False`) and a pre-signed `liwan.ai.consent`; and for the four outward applications one integration connection with no secret and not connected, one WhatsApp channel with 4 conversations and their messages, a telephony line, 3 extensions, a queue, an IVR and 8 calls with no recording; the stock payment providers stay `disabled`.
- Sealing hygiene: it never writes `web.base.url`, `web.base.url.freeze` or any secret `ir.config_parameter`. It checks non-empty counts for every seeded application, the AI caps, that the 14 read-only keys are readable and not writable, that no `liwan.integration.secret` row exists, that every `payment.provider` is `disabled`, that no inbox outbox row is pending, that no telephony agent parameter is set, `mail.mail.search_count([]) == 0` and `account.edi.document.search_count([]) == 0`. It commits only after every assertion passes and prints `LIWAN_DEMO_SEED:ok` as its last stdout line.
- The seeder's `is_demo` branches become unconditional in DG2a (section 6.1).

### 8.3 Template builder (`deploy/release/demo_template.py`)

- It reuses the primitives of `deploy/release/tenant_template.py` to build and prune `liwan_demo_template_<image_key:16>_<modules_key:16>`. The container suffix is `-demo-template-build`, which ends with `-template-build`, so `odoo_effect.assert_no_effect_containers()` sees an active build.
- `ensure()`:
  1. Ensure the base sealed `liwan_template_<image>_<modules>` exists first.
  2. Clone it to `<name>_build` (`STRATEGY FILE_COPY`), copy the filestore and write a temporary `saas` classification JSON.
  3. Pipe `deploy/demo/seed_demo.py` into `odoo shell` and require `LIWAN_DEMO_SEED:ok`.
  4. Run `tenant_template.build_check_script(modules)` and `tenant_template.require_build(...)`.
  5. Bootstrap the AI tenant schema once in the template (`deploy/ai/tenant_schema.sql`, and the `ai` `--initialize-control` and `--initialize-tenant <build>` steps when the `ai` service has `AI_DATABASE_URL`).
  6. Seal with `demo_seal_sql(build, name)`: `ALLOW_CONNECTIONS false`, terminate backends, revoke `CONNECT` from both `odoo` and `liwan_ai`, rename `<build>` to `<name>`, and seal the filestore.
- `demo_clone_sql(name, database)` runs `CREATE DATABASE "<database>" TEMPLATE "<name>" STRATEGY FILE_COPY`, applies `tenant_isolation_sql(database, ODOO_RUNTIME_ROLE)` and grants `CONNECT` to `liwan_ai` again. Every clone has a ready `liwan_ai` schema with no per-demo `ai` container.
- `prune(keep_image_ids)` (`deploy/release/demo_template.py:318`) drops every demo template, sealed or half built, whose image is not kept, with its filestore, and returns the dropped names. It never touches `liwan_demo_<12hex>` or `liwan_template_*`.
- `deploy/release/release.py` runs the file's `build` and `prune` commands for the release it applies (section 9.3).
- Template build lock: `build_lock` holds an advisory `flock` on `<stateDir>/demo-template.lock`, a file beside the classification directory. Only `deploy/control-plane/init-host.sh` creates it (effect account, worker group, mode 0640), so an account outside that group cannot open it and cannot hold it. `build_lock` never creates or repairs it: a missing file, one that is not a regular file, or one open to other accounts is `template_lock_unavailable`. A host initialised before the file existed runs `init-host.sh` again. `LIWAN_DEMO_ENABLED` is not turned on anywhere before this is released.

### 8.4 `demo_effect` and the effect gate

- `demo_effect` is registered in `tools/shared_saas_lifecycle/effect_gate.py` (`EFFECTS`, with `local` scope) and in `apps/control-plane/src/shared/effect-channel.ts:20` (`EFFECT_NAMES`). `test_effect_gate.py` classifies it under `NOT_A_DELETION`, apart from the 72-hour ledger of `tenant_drop_effect`, because every action is locked to `^liwan_demo_[a-f0-9]{12}$` and `drop` verifies `is_demo = true` inside PostgreSQL.
- Host and isolation safety:
  - It never takes `<stateDir>/runtime-gate`, so a failed demo never blocks paying tenants or releases. It refuses `runtime_busy` before mutating (also right after a lazy template build) when `runtime-gate` exists.
  - Its one-off containers, including a lazy template build, carry `-effect-demo-` in the name, so `release.py` `drain_worker()` (`Releaser.drain_worker`) sees and drains them. The signal handler blocks re-entrant termination so cleanup finishes.
  - It checks `host == f'demo-{hex12}.{domain_suffix}'` against `shared-runtime.json`, takes the release modules from `catalog_check.current_release(root)` and never logs stdout that holds credentials.
  - `effect_gate.check_state_dir` validates `demo-registry` like `restore-registry`. `deploy/control-plane/init-host.sh` creates `$STATE/demo-registry` (0775, `$EFFECT:$WORKER_GROUP`). `deploy/control-plane/liwan-effect-network@.service` lists `-/srv/liwan/control/state/demo-registry` in `InaccessiblePaths=`.
- The four actions (`effect_schema.py`):

| Action | Request | Behavior and response (`{"result": ...}`) |
| --- | --- | --- |
| `clone` | `database`, `host` (matching the 12 hex), `expires_at` (UTC ISO), optional `login`, `admin_name`, `company_name` | Ensures the golden template exists, re-checks `runtime-gate`, writes the classification JSON, runs `demo_clone_sql` and `copy_filestore_script`, then the static stdin script `build_clone_script()`. That script regenerates the identities (`database.secret`, `database.uuid`, `discuss.channel.uuid`, `calendar.attendee.access_token`), writes `is_demo=True` and a naive-UTC `demo_expires_at` under `OPERATOR_CONTEXT`, calls `_liwan_set_public_origin(host)`, sets `password = secrets.token_urlsafe(32)`, revokes earlier devices and issues `liwan.login.device._liwan_issue(admin, 'demo')` capped to `demo_expires_at`. It rolls back the database, filestore and classification on any error. Returns `{database, host, expires_at, login, password, device_token}` |
| `rotate_credentials` | `database` | Refuses `demo_database_missing` when the database is absent. Asserts `is_demo=True` and not expired. Rotates the `base.user_admin` password (which invalidates older sessions on purpose), revokes earlier devices and issues a fresh `demo` device token capped to `demo_expires_at`. Returns `{database, login, password, device_token}` |
| `extend` | `database`, `expires_at` | Asserts `is_demo=True`, updates `demo_expires_at` under `OPERATOR_CONTEXT` and extends the active `demo` devices to the new time. Returns `{database, expires_at}` |
| `drop` | `database` | When the database exists and `datallowconn='t'`, connects as the `odoo` role (never a superuser into a tenant database) and requires `SELECT count(*) FROM liwan_tenant_profile WHERE is_demo = true` to be `1`, else `demo_drop_refused_not_demo`. Then `ALLOW_CONNECTIONS false`, `REVOKE CONNECT` from `PUBLIC`, `odoo` and `liwan_ai`, `pg_terminate_backend`, `DROP DATABASE ... WITH (FORCE)`, filestore removal through `tenant_drop_files` with `filestore_payload(...)` (a deterministic UUIDv5 per database, so a retry resumes), and removal of the classification JSON. Idempotent when the database is gone. Returns `{database, dropped: true, database_state: 'dropped' \| 'absent'}` |

## 9. Registry, edge, stack, AI service, host checks, release (DG4b)

### 9.1 The demo registry

- `demo-registry/registry.json` is published atomically by the control-plane worker (a `.pending` barrier, a temp file, `fsync`, `rename`, a directory `fsync`, mode 0644) into `<stateDir>/demo-registry/registry.json`, apart from the tenant registry and the restore registry.
- With no active demo the file is `{"schemaVersion":1,"snapshotRevision":0,"targets":[]}` (`apps/web/server/utils/tenantRegistry.ts` requires it). With demos, `snapshotRevision >= 1`.
- Every target keeps `registryRevision: 1` for its whole life, because the guard compares it on each request (`deploy/shared/guard.mjs:93`). Changing a sibling's revision when another demo starts or ends would drop live sessions.

### 9.2 Edge, web host utilities, stack

- `apps/web/server/utils/tenantHostResolver.ts` gains `isDemoHost(host)` and `isDemoTarget(target)` beside `isRestoreHost` (`:25`). They require the same 12 hex in `host`, `tenantId`, `database` and `filestore`. `apps/web/server/utils/tenantRequest.ts` reads `LIWAN_DEMO_REGISTRY_PATH` for demo hosts the way it reads the restore registry (`:35-41`) and maps an unreadable demo registry to a 403, never a 503.
- `deploy/shared/guard.mjs` and `deploy/shared/start.mjs`:
  - `LIWAN_DEMO_REGISTRY_PATH` is optional. A missing file means no demos and blocks nothing.
  - `readDemoTargets()` clash-checks every demo target against the tenant and restore registries. The demo path is wired into `plan(req)` and `socketStillAllowed(req, p)` (`:395`), so demo websockets live past `SOCKET_RECHECK_MS`. Demo targets get no release routes (`demo_release_routes_unsupported`).
  - Session TTL: the literal `3600` (`guard.mjs:57,86,93`) becomes two named constants, `SESSION_TTL = 3600` and `DEMO_SESSION_TTL = 86400`, chosen by `isDemoHost`.
  - Demo-host routes: `GET|HEAD /demo/enter`, `POST /api/commercial/demo/enter` (allowed before a session and allowed to write the device cookie, in `requestPlan` `recovery` and `writeDevice`), and `POST /api/commercial/demo/quote`. The two POST paths join `clientAddressPaths` (`:20`).
  - Prospect routes in `prospectRoutes` (`:108`): `POST|OPTIONS /api/commercial/demo/(start|resend|verify|status)`, addressed with the visitor IP, no query string, body cap 8192 bytes (the largest valid form is above 4 KiB; the two POST calls on a demo host have the same cap). A body may name a `session_id` field only at the top level of the `status` call on the prospect host; everywhere else the guard still refuses it as a selector.
  - Expired or dropped demo host, `GET|HEAD`: 302 to `LIWAN_DEMO_EXPIRED_URL` (the site's `/demo-expired`) with `no-store` and no `auditRefusal`. With the variable unset, the AC-01 403 stays. Unknown non-demo hosts, POSTs, internal hops, websocket upgrades and `demo_registry_unavailable` keep the AC-01 `403 tenant_boundary_rejected` unchanged.
  - The prospect host gets no `/demo` or `/demo-expired` page and no Turnstile CSP change in `securityHeaders.mjs`, because the widget runs on the site.
- `apps/web/server/utils/prospectHost.ts` and `apps/web/server/middleware/tenant-boundary.ts` admit the public demo APIs on the prospect host, and return 404 for `/demo/enter` and `/demo/quote` on non-demo tenant hosts.
- `deploy/stack/Caddyfile`: `X-Liwan-Client-Ip {client_ip}` on `/api/commercial/demo/*` and a twelfth zone `liwan_demo` of 30 events per minute per address (eleven zones exist today). The zone assumes the site polls `status` at most once every 5 seconds (12 events per minute per visitor), so two visitors behind one address stay under 30 per minute. The wildcard TLS of `*.<domain>` already serves `demo-<12hex>.<domain>`.
- `deploy/stack/compose.yml` mounts `${LIWAN_DEMO_REGISTRY_DIR:-./data/demo-registry}:/etc/liwan-demo:ro` and sets `LIWAN_DEMO_REGISTRY_PATH: /etc/liwan-demo/registry.json` on `guard`, `web` and `ai`, declared in `deploy/stack/golden/deltas.json` only. The variable joins `deploy/environments/{staging,production}.env.example`, `deploy/environments/README.md`, `deploy/environments/test_environments.py` (`VALUE_ALLOWLIST`) and `deploy/release/bringup.py`, next to `LIWAN_RESTORE_REGISTRY_DIR`. `LIWAN_DEMO_EXPIRED_URL` and `LIWAN_DEMO_SITE_URL` (the site's `/demo-expired` and `/demo` pages) are declared the same way, and the guard reads `LIWAN_DEMO_EXPIRED_URL` directly. Because compose passes `NUXT_*` values to `web` explicitly, it also sets `NUXT_DEMO_SITE_URL: ${LIWAN_DEMO_SITE_URL:-}` and `NUXT_DEMO_EXPIRED_URL: ${LIWAN_DEMO_EXPIRED_URL:-}`, so `LIWAN_DEMO_EXPIRED_URL` stays the one source of the expired URL. The web server reads them as runtime config (section 11).
- AI service (`apps/ai-service/src/liwan_ai_service/{settings,tenancy,service}.py`): `RegistryDirectory.database_for` (`tenancy.py:77`) falls back to the demo registry for `^demo_[a-f0-9]{12}$` to `^liwan_demo_[a-f0-9]{12}$`, fail closed (the `.pending` barrier, the 12-hex match, no clash with the main registry). A missing or corrupt demo registry returns None for demos and never affects paying tenants. `databases()` (`:84`) stays tenants only, so `cleanup.py` and `tenant_egress.py` never see a demo database. Idle demo pools leave by the existing LRU.

### 9.3 Host checks and release

The 2026-12-29 requirement below supersedes the earlier destructive `drop_ephemeral_demos()` release design. Earlier PR/unit-test statements record that implementation checkpoint; they do not prove session-preserving release behavior.

- `deploy/host_checks.py` reads an optional `LIWAN_DEMO_REGISTRY_PATH` (declared in `deploy/control-plane/host-checks.env.example`). Validated demo names join `registered_databases()` (`:482`) only, never `registered_tenants()` (`:473`). An active demo raises no `unbound_database_granted` alert, an orphan `liwan_demo_*` database does, also when its drop stopped after closing it and revoking its grants, and demos never raise a paid-tenant queue, cron, checkout or backup alert. `is_template_build()` and `worst_case_seconds()` recognize `liwan_demo_template_*_build` with `DEMO_BUILD_WORST_CASE_SECONDS`.
- `deploy/release/release.py`:
  1. Release admission/drain protects every active demo: its database, filestore, registry binding, session credentials and original expiry remain valid. Close new allocation before maintenance when needed, then either prove the active sessions continue safely or wait for them to expire and be removed by the normal expiry path before changing incompatible services. A resumed release or rollback rechecks active sessions rather than emptying the registry or dropping their databases. If this safety cannot be established, the release stays blocked. Emergency recovery needs its own explicit decision and is not a routine release-drain exemption.
  2. `build_demo_template(run)` runs best effort in `prepare_commit(run)` right after `build_tenant_template(run)`. A failure logs a warning and never fails a committed release.
  3. `prune_demo_templates(run, keep)` runs best effort in `prune(run)` next to `prune_tenant_templates(run, keep)`, before the image prune.
- The recorded rollback budget of `demo_effect` (drop 90 seconds, filestore 300 seconds) exceeds the gate's `KILL_GRACE` (60, `effect_gate.py:48`). A SIGKILL can leave an orphan database. Host checks must report it; cleanup must prove it is expired or unbound and must never treat a live registered session as disposable release debris.
- Template build lock: section 8.3. `deploy/test_host_init.py` and `deploy/release/test_demo_template.py` cover it.

## 10. Existing demo engine modules (DG4a)

The paths and schema below describe existing source. Separate hosting must isolate demo state and permissions from the primary commercial/control database; extraction and target selection are not implemented by this documentation. Existing CRM fields/jobs that exceed section 2.3 must be replaced before target acceptance.

### 10.1 Schema

The initial schema is `schema_102.sql`. The two-channel migration in `schema_109.sql` invalidates outstanding email-only codes. Deploy the site and API together. Existing leads, sessions and delivery history survive this migration.

- `demo_requests` holds the submitted fields, email HMAC, lead and state, `email_verified_at` and final `verified_at`. Purging clears visitor fields and remaining proofs.
- `demo_codes` holds a single digest per request and channel, bound to the exact recipient, with issue time, expiry and attempt count.
- `demo_deliveries` holds the channel and keyed hashes of the recipient and network address. Failed or uncertain SMS attempts retain their reservation to bound spend.
- `demo_sessions`: slug, host, tenant id, database, request id, state (`provisioning | active | dropping | dropped | failed`), `registry_published`, the status digest and its expiry, `expires_at`, `applied_expires_at`, `extended_count`, `dropped_at`, `last_error`.
- `demo_handoffs`: purpose (`initial | reenter`), state, `token_hash`, the AES-256-GCM `credentials_box` and `enter_token_box`, a 5-minute expiry and `consumed_at`.
- `demo_claims`: the email HMAC, `cooldown_until`, `revoked_at`.
- `demo_registry_state`: a singleton revision counter.
- `public_contact_requests` is not changed, because part D1 deletes it.

### 10.2 Configuration

In `apps/control-plane/src/config.ts`, documented in `deploy/control-plane/{env.example,env.production.example,shared-worker.env.example}` with `# [SECRET]` above secrets (as `test_production_compose.py` requires):

| Key | Meaning |
| --- | --- |
| `LIWAN_DEMO_ENABLED` | Default false, allowed in shared mode only |
| `LIWAN_DEMO_SECRET` [SECRET] | At least 32 bytes, distinct from the service and effect keys. Keys the HMACs |
| `LIWAN_DEMO_MAX_CONCURRENT` | 10 |
| `LIWAN_DEMO_COOLDOWN_DAYS` | 30 |
| `LIWAN_DEMO_MAIL_DAILY_LIMIT` | 300 |
| `LIWAN_DEMO_REGISTRY_PATH` | Defaults to `<stateDir>/demo-registry/registry.json` |
| `LIWAN_DEMO_CRM_URL` | Base URL of Liwan's workspace |
| `LIWAN_DEMO_CRM_KEY` [SECRET] | The key of the Site demo intake (section 3.2) |
| `LIWAN_DEMO_CRM_QUOTE_KEY` [SECRET] | The key of the Demo quote request intake |

The Turnstile keys are the ones the human check reads today. The key values bind the intake, so no intake id is configured.

### 10.3 Code

All under `apps/control-plane/src/demo/`:

- `http.ts`: six routes under `/v1/customer/demo/` (`start`, `resend`, `verify`, `status`, `redeem`, `quote`).
- `service.ts`, `crypto.ts`, `registry.ts`, `worker.ts`, `scheduler.ts`.
- `mail.ts`: the code mail, built with `commercial/mail-layout.ts` (one bilingual section, the `code` block) and sent with `sendMail` through `commercial/mail-adapter.ts`, the path `public-site/contact-requests.ts:5-6,66` uses today.
- `crm-client.ts`: the two calls of section 3.1. Lead writes after `start` go through `commercial/outbox.ts` (`enqueueOutbox`, `claimOutbox`).
- `effect-runner.ts`: modelled on `shared/tenant-deletion-effects-runner.ts`. The effect name `demo_effect` is already in `EFFECT_NAMES`.
- The Turnstile verifier is imported from where part D1 leaves it, `apps/control-plane/src/human-check.ts` (today `src/public-site/human-check.ts`, imported at `src/http.ts:14` and used for the contact form and find-workspace at `src/http.ts:414-419`).
- Registration lines only, in `src/http.ts`, `src/shared-worker-main.ts` (a `demo` step beside `commercial-scheduler` in the `maintenance` list, `:99`, with no edit to `commercial/scheduler.ts`) and `src/admin.ts`.
- `packages/commercial-contracts/src/demo.ts` (new): the request and answer schemas, `demoMobileSchema` (international format, digits normalized), `demoEmailSchema` (trimmed, lowercased). `src/workspace-slug.ts` gets the `demo-` prefix, and `src/audit.ts` gets `demo.extended` and `demo.dropped` in `AUDIT_ACTIONS` (`:14`) and `demo` in `auditSubjectKindSchema` (`:67`). All three are in `packages/commercial-contracts`.
- Why `tenant-deletion` is not reused: its plan is built from `customers JOIN shared_registry_bindings` (`commercial/tenant-deletion-plan.ts:61-77`), it prechecks payments (`:32-41`) and it holds for 72 hours. A demo has no customer, no payment and no hold. The control plane uses the `demo_effect` drop path of phase 1.

### 10.4 Jobs

- A fast pass for pending sessions and handoffs, gated by `ReleaseAdmission` and the runtime gate, one demo effect at a time.
- `demo-expiry` every 60 seconds: mark `dropping`, unpublish the host, `demo_effect drop`, mark `dropped`, queue `{state: ended}`, scrub the handoff boxes, clear the visitor fields of requests past their purge age, purge old requests and deliveries.
- Reconcile, in the same job: when the database of an `active` session is unexpectedly missing, the worker marks the session `dropped`, revokes its claim, queues `{state: ended}` and never republishes its host. This is failure recovery, not permission for a release to delete an active session. A `provisioning` session has no database until its clone finishes, so it is never reconciled this way and stays with the clone path (clone again, or `failed` with the claim revoked).
- `demo-lead-outbox`: intake retries and reference writes, with last write wins by `reported_at`.

### 10.5 Operator CLI (D8)

`control-admin demo-list` (slug, request id, state, expiry), `demo-extend <slug> --hours <1..24> --reason <text>`, `demo-drop <slug> --reason <text> [--clear-cooldown]` and an admission-drain operation that closes new allocation and waits for active sessions without dropping them. The earlier destructive `demo-drain` behavior is not a safe release action. Each writes an audit row with the slug, the hours and the reason only. At milestone M5 the platform center adds extend and drop through the C5 read models and the `operations.manage` capability.

## 11. Sign-in and link delivery

- The handoff is steps 6 to 8 of section 2.1. The raw token exists only in the redirect URL fragment and in `enter_token_box` until redeemed.
- `/demo/enter` (`apps/web/app/pages/demo/enter.vue`, a public page, section 4) sets `Referrer-Policy: no-referrer` and `Cache-Control: no-store`, reads `#token=` on mount, removes the hash at once with `history.replaceState`, never renders the token, posts `/api/commercial/demo/enter` and hard-loads `/`. The relay returns `200 {ok: true}` and echoes no secret.
- The device token from `clone` and `rotate_credentials` is meant to skip the code step in the two-hop sign-in. This is not verified in the code and is checked in the staging proof (AC-DEMO-11).
- The `/login` page on a demo host shows a notice that links to the site's demo page (`NUXT_DEMO_SITE_URL`). No code and no mail is sent from a demo.
- A `403 demo_expired` anywhere in the web app clears the session caches, drafts and toasts and redirects to `NUXT_DEMO_EXPIRED_URL` (`external: true`), so a quote request never fails during host teardown.

## 12. Web (DG4c, DG4d)

- Relay routes, all inside `apps/web/server/api/commercial/`: `demo/[action].post.ts` for the prospect-host actions (`start`, `resend`, `verify`, `status`, cookie-free, origin and address checked) and for the demo-host `quote` (proved by `me.platform.is_demo === true` and a CSRF double-submit), and `demo/enter.post.ts`.
- `customerPrincipal()` in `apps/web/server/utils/customer-commercial.ts:223` returns 404 when `me.platform?.is_demo === true`, which blocks `/api/commercial/v1/**`. `sessionCustomerCapabilities()` in `apps/web/app/utils/customerCapabilities.ts` returns `[]` in a demo, and `apps/web/app/middleware/customerCommercial.ts` aborts `/subscription*` with 404 there.
- `/demo/quote` (`apps/web/app/pages/demo/quote.vue`) is a routed page in the demo shell (`SharedPageContainer`, `SharedPageHeader`, `SharedFormSection`, `SharedFormActions`, `SharedUnsavedChanges`), 404 outside a demo session. No `<UModal>` business overlay is used ([DESIGN.md](../../../DESIGN.md) section 5).
- The banner is a top-priority, non-dismissible `demo_active` notice in `ShellNoticeBar` (`apps/web/app/utils/shellNotices.ts`, `apps/web/app/composables/useShellNotice.ts`). It shows the time left as `HH:MM` on a 30-second tick, the text of D11 ("sample data, deleted when the time ends, do not enter real data"), the `warning` tone in the last two hours, a link to `/demo/quote`, and it applies when `commercialMode` is `non_saas` as well. At 00:00 it reports `demo_expired`. A story `DemoActive` is added in `apps/web/stories/shell/ShellNoticeBar.stories.ts`.
- Error handling for `demo_expired`: `apps/web/server/utils/apiSessionAdmission.ts`, `apps/web/server/api/auth/login.post.ts`, `apps/web/app/components/auth/loginFlow.ts` (`ERROR_KEYS['demo_expired']`, added by DG2a), `apps/web/app/composables/useMe.ts`, `apps/web/app/utils/tenantSuspension.ts`, `apps/web/app/composables/useApi.ts`, `apps/web/app/plugins/vue-query.ts` and `apps/web/app/middleware/auth.global.ts`.
- Locale files: `apps/web/i18n/locales/{ar,en}/demo.json` with strict `ar` and `en` parity, and error keys in `common.json` (`errors.codes.demo_expired`, `errors.codes.demo_external_disabled`, and `auth.demoExpired`, which DG2a adds).
- Read-only applications (D15, D18, part DG4d): the list, record and settings pages of Inbox, Telephony, Payments and Integrations open from `platform.readable_features`; write actions are offered only from `platform.writable_features`; their `/new` and `/edit` pages show `SubscriptionLockedApplication` with the cause `demo` (no plans button, a link to `/demo/quote`). The banner adds one sentence on these routes: the application is shown for reading because its outside channel is not connected in a demo. The rule that opens these pages is general (D18): a paying customer whose application left the subscription sees the same pages for reading. This reverses the behaviour recorded in the comment at `apps/web/app/modules/payments/manifest.ts:3-6`, and DG4d removes that comment's old statement with the change.

## 13. Existing broader lead behavior (historical; target is section 2.3)

- The source of the lead is the intake's own source. The control plane never names a source.
- The reference card on the lead page shows the title «تجربة النظام», the state, the detail, the expiry and the link when there is one. States: `pending` (waiting for the code, or preparing), `active`, `ended`, `failed`, `refused` (capacity).
- A quote request adds the quote tag «طلب عرض سعر» and a note with the visitor's message to the same lead.
- Deleting the lead deletes its references.
- No owner mail is sent by the control plane. The lead's salesperson or team is notified by the CRM's own rules.

## 14. Expiry and deletion

- Expiry follows step 10 of section 2.1: Odoo locks the workspace at `expires_at`, the 60-second job unpublishes the host before it drops the database, and the visitor's fields are cleared.
- The hosting contract allows the deletion by an explicit exemption in lifecycle item 5 of `liwan-shared-saas-and-sovereign-deployment.md`, with its status-log row (PR #1220). The exemption covers only a database that carries `is_demo` and is named `liwan_demo_<12hex>`, and the drop path refuses any other.
- A demo database is never backed up and never upgraded. Registration data stays in the CRM lead, and demo data is wiped.
- A release closes new admission and preserves active demos and their cooldown claims; it waits for normal expiry when continued service cannot be proven (section 9.3). A routine release never deletes an active demo.

## 15. Phases mapped to parts

| Phase | Part | State |
| --- | --- | --- |
| 1: template, seeder, effect | DG1 | Done by PR #1211. Leftovers: the seeder's `is_demo` conditionals go in DG2a; the release calls and the lock hardening are in DG4b |
| 2: Odoo demo mode and fences | DG2a (`liwan_platform`, `liwan_api`, `liwan_shared_dbselect`, `me` contract), then DG2b (the seven application addons), then DG2c (the read-only policy and sample rows of the four outward applications) | DG2a is on `main`; the first pass of DG2b is PR #1266; the second pass of DG2b and DG2c are not implemented |
| 3: edge, stack, host checks, release | DG4b | PR #1276; no live-stack acceptance |
| 4: CRM reference, engine, web, site | DG3, DG4a, DG4c, DG4d, WS1 | Not implemented |

Part DG3 also removes the unused event. The files are `packages/contracts/src/integrations/events.ts` (the type in `EventTypeV1Schema`, `LeadCreatedEventDataSchema` and its entry in `EventV1Schema`), `packages/contracts/src/integrations/__tests__/events.test.ts`, `packages/contracts/fixtures/events/crm.lead.created.json`, the text of the integration contract about the event and the draft scope and reference shape (`2026-12-21-integration-keys-and-events-contract.md`: section 1 line 20, section 2 line 29, section 4 line 99, section 6 lines 210 and 214, section 8 lines 289 to 292, section 12 lines 450 and 461 to 464, and section 16), and the regenerated `docs/api/openapi.json` (`python3 -B tools/api_surface.py`). A contract with no emitter and no consumer is accumulation. The same part writes the final lead reference shape of section 3.1 into the zod and the contract in place of the draft shape in that contract, and removes the draft-status comment on `crm.leads.reference.write` in `packages/contracts/src/integrations/keys.ts`.

## 16. Acceptance criteria

The final section 2.3 boundary applies to every criterion: existing broader CRM behavior is evidence of work to replace, not a permitted target. AC-DEMO-09 verifies the narrowed transfer and clean paid workspace.

Every criterion needs fresh automated test evidence in its part's PR. An isolated on-demand staging proof and a live proof on the selected approved demo target are required before public enablement; staging tests do not authorize that target ([hosting and acceptance contract](liwan-shared-saas-and-sovereign-deployment.md)).

1. **AC-DEMO-01, verification and abuse budget.** A free-mail address is refused by the CRM intake and gets no code. An unreachable or failed human check stops before any CRM call, mail budget or mail. The per-email, per-address and daily mail limits hold, and a refusal by one of them after the intake call keeps the lead. A per-email refusal gives the same answer as a send. A failed send keeps the previous code valid. Failed attempts are committed. The mobile number is stored on the lead and used for nothing else.
2. **AC-DEMO-02, concurrency, re-entry, cooldown.** At the limit a verified visitor gets `busy`, the lead's reference reads `refused` and no claim is made. The same verified email and mobile during a live demo enter the same workspace through `rotate_credentials` with no new slot. A second demo for the same email inside the cooldown answers `cooldown`, unless an operator ran `demo-drop --clear-cooldown`.
3. **AC-DEMO-03, handoff and session.** `credentials_box` and `enter_token_box` (AES-256-GCM) become NULL in the same transaction as the first `POST /v1/customer/demo/redeem`, which rejects a replay with `400 invalid_handoff`, or at the latest at the 60-second sweep. `/demo/enter` removes `#token=` from the URL at once and never echoes a secret. A demo host gets a 24-hour `__Host-session_id` and `__Host-liwan_device`, paying tenants keep the 1-hour session, and sibling demo sessions survive concurrent starts and drops (`registryRevision: 1`).
4. **AC-DEMO-04, lockout, drop order, non-enumeration.** At `demo_expires_at <= now` Odoo refuses logins (`LiwanDemoExpired` gives `403 demo_expired`), API and session calls, websockets and signed `ir_binary` downloads, and the web app redirects to the configured site URL. The 60-second job unpublishes the host from `demo-registry/registry.json` before it runs `demo_effect(drop)`. A `GET` or `HEAD` to a dropped `demo-<12hex>.<domain>` gets `302` to the configured site URL (`no-store`). Unknown non-demo hosts, POSTs and websocket upgrades keep the AC-01 `403 tenant_boundary_rejected`.
5. **AC-DEMO-05, zero outward communication and paid-tenant parity.** In a demo database no SMTP socket, OCI mail call, SMS call, Meta, WhatsApp, TikTok or Twilio call, PBX call, ZATCA submission, gateway call or signed outbound event (P1b) can run, and the external endpoints of the applications that stay on (mail domain, ZATCA, AI) answer `403 demo_external_disabled`. The four read-only applications answer `403 feature_not_included` from the feature gate first, and their fences are tested at the model level and on read routes that reach an outward call. A 15% VAT invoice posts with no `account.edi.document` row. `list_cron_dbs` omits `liwan_demo_*`. `payment_suspended` and `expired` paid tenants still send login codes and password resets.
6. **AC-DEMO-06, capped AI and ai-service isolation.** An active demo runs the platform assistant within 5 and 5 messages, 50,000 cost units, 5 tool calls per run and 1024 output tokens per run, with `ai.knowledge=false`. Own-key and external-send writes answer `403 demo_external_disabled`. `apps/ai-service` resolves `demo_<12hex>` fail closed from `LIWAN_DEMO_REGISTRY_PATH`, clash-checked against the main registry, and `databases()` stays tenants only.
7. **AC-DEMO-07, template, seeder, effect.** `deploy/demo/seed_demo.py` seeds every open application on a real Odoo 19 scratch database, removes `group_vendor_support` from `base.user_admin`, leaves no queued `mail.mail`, no `account.edi.document` and no secret parameter, prints `LIWAN_DEMO_SEED:ok`, and passes `tenant_template.build_check_script(modules)` with `calendar.attendee.access_token` regenerated on clone. `demo_effect` rejects a database outside `^liwan_demo_[a-f0-9]{12}$`, verifies `is_demo = true` as the `odoo` role before a drop, respects `runtime-gate`, and drops the database, filestore and classification.
8. **AC-DEMO-08, release and host checks.** Start two live demos, then attempt a release, interruption/resume and rollback. Their sessions, files, registry bindings and expiry survive; incompatible release work waits after new allocation closes. No active database is dropped, no registry is reset and no cooldown claim is revoked to proceed. Template preparation/pruning must preserve every image/template needed by those sessions. Host checks count demo databases separately from customer tenants and report orphan databases. The template build lock is created by host init with a fixed owner and group; an account outside that group cannot hold it.
9. **AC-DEMO-09, minimal Saudi lead and clean conversion.** Capture the authenticated API payload and Saudi CRM result: only registration mobile, email and demo source arrive. No name, company, quote content, lifecycle/behavior, settings, sample or visitor-authored records, files or database arrive. Existing broader form/reference/quote delivery must be absent from the accepted target. Confirm a paid workspace starts clean and no conversion transfers demo data. Public entry and CRM endpoint stay stable; no vendor-admin or primary control authority is introduced.
10. **AC-DEMO-10, static and governance gates.** Every part passes `tools/arch_policy.py --base origin/main` (no growth of `commercial.allowed`), `tools/sudo_gate.py --base origin/main` (no new `sudo()`), `tools/ui_policy.py` (no `<UModal>` business overlay, `ar` and `en` parity), `tools/docs_policy.py`, `tools/forbidden_terms.py`, `tools/secret_guard.py`, `deploy/stack/test_golden.py` and `deploy/control-plane/test_production_compose.py`.
11. **AC-DEMO-11, staging proof.** A real Turnstile, a real mail code, a separate SMS code, the template build and clone, the 24-hour expiry and drop, a session-preserving release admission/drain with interruption and resume, the device token skipping the code step at entry, and the contact-only demo-source sales lead visible through the authenticated API in Saudi CRM, all on the selected approved demo target before public enablement. On-demand staging tests and isolated simulations stay separate from this proof.
12. **AC-DEMO-12, registration data.** After the drop the control plane holds no visitor name, company, email or mobile for that session, and 24 hours after the request it holds none for a request that never had a session or a lead. Outbox payloads hold only the request id. The cooldown key is an HMAC of the lowercase email with any `+tag` removed from the local part.
13. **AC-DEMO-13, the four outward applications are read-only.** In a demo database the read routes of Inbox, Telephony, Payments and Integrations answer for the demo administrator and return the sample rows. Every session write route of the four, and the payer start and telephony event write routes, answer `403 feature_not_included`, including assign, reply, IVR and queue edits, payment link and provider changes, and connection create, test and OAuth. The four ungated public payment and integration routes change nothing in a demo, and DG2c tests each: `gateway_callback` and `provider_callback` refuse an unknown or badly signed call; `moyasar_webhook` and `moyasar_return_from_checkout` acknowledge and change nothing, because the demo holds no checkout transaction, no enabled provider and no secret, and the payer start routes are closed by the feature gate. No mutating route of the four addons declares `operation='read'` except the rule dry run and the two inbound hooks, and a hook call to the seeded channel is refused. The web offers no write action on their pages, and a paying customer whose application left the subscription sees the same pages for reading (D18). The zero-outward guarantee of AC-DEMO-05 holds.

## 17. Limits

- The order of `start` is: signature and nonce, the per-address start limit, shape, the human check (Turnstile, fails closed), the CRM intake call, the mail budget, the mail. An unreachable or failed check stops before any CRM call, mail budget or mail.
- Per visitor address (IPv4 /32, IPv6 /64, `apps/control-plane/src/client-address-bucket.ts`): 5 `start` calls in 10 minutes.
- Budget in PostgreSQL per recipient and channel is 1 per minute, 3 per hour and 5 per day. Both channels share the per-address budget of 10 per hour and 20 per day and the global daily cap.
- Code: 6 digits, 10 minutes, 5 attempts committed before the answer, constant-time compare, HMAC digest only.
- Cooldown key: the lowercase email with any `+tag` removed from the local part.
- `status`: an HMAC secret valid for 30 minutes, covered by the Caddy zone.
- Handoff: 5 minutes, single use, boxes wiped on redeem or by the sweep.
- Only the pre-entry control API sends SMS, through `demo/sms.ts`. Set `LIWAN_AUTHENTICA_API_KEY` and `LIWAN_AUTHENTICA_TEMPLATE_ID` on that service. A fully configured Twilio Verify backup may deliver the same local SMS code for a supported recipient on outage or confirmed exhausted balance. Provider acceptance never creates a demo without verification.

## 18. Removed from the earlier draft

- Mobile-only identity and cooldown by mobile.
- Acceptance of free-mail addresses.
- `public_contact_requests` as the lead store with the sources `demo` and `demo_quote`, and its migration.
- Owner email notices from the control plane and `CONTACT_NOTIFY_EMAIL` for the demo.
- The `apps/vendor-admin` `/leads` badges and the `/demos` console, with its proxy and navigation entries.
- The vendor `/v1/demos` schemas and the `leads.ts` additions.
- The prospect-host pages `/demo` and `/demo-expired` and their Turnstile CSP.
- The optional `me` fields.
- The bases `platform-drop-post-trial`, `cp-remove-self-signup`, `design-p2` and `acct-w1`, and the migration numbers 099 and 103.
- The public quote route with `?demo=<uuid>`.
- The event `crm.lead.created` as a demo dependency, and a `source_code` column on `utm.source`.
- The tracked `deploy/data/demo-registry/.gitkeep`: no registry directory is tracked, and an unset `LIWAN_DEMO_REGISTRY_DIR` mounts a directory inside the release checkout like the restore registry.
