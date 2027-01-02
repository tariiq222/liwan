# Demo sales interest implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development to implement this plan task-by-task.

**Goal:** Every submitted registration reaches sales and an explicit quote promotes one open opportunity with immediate human follow-up.

**Architecture:** The visitor UI sends only the structured request. Commercial contracts and the authenticated demo service enforce it, attach server-owned registration, and use the existing delivery worker. CRM alone owns matching, sales history, priority and notifications.

**Tech Stack:** Nuxt, TypeScript, Zod, PostgreSQL, Odoo 19, Vitest.

**Spec:** docs/superpowers/specs/2026-12-29-demo-sales-interest-design.md

## Global Constraints

Read the approved spec. Use only isolated synthetic tests. Keep public and support users from setting priority. No transfer of workspace content, URLs, OTPs, activity or old messages. Never replace registration details with alternate contact. The in-app form replaces the empty callback. All mutations are server-checked. No site, runtime, cloud, production or deployment changes. No weakening gates. Coordinator owns git, shared docs and integrated checks.

## Review Focus

1. Switching back to registered strips stale alternate data.
2. Retrying delivery after a lost response creates no second hot alert, even after a call.
3. Two matching identities at different leads must not merge.
4. An unauthorized or expired session cannot send even by directly posting.
5. Countdown and app selection must coexist without duplicate dialogs or resetting saved pins.

### Task 1: Visitor form and experience

Own apps/web/app visitor pages/demo/quote.vue, shell/ShellNoticeBar.vue, setup/SetupDemoAppsView.vue, related shell/setup composables, tests, locales for demo/setup/subscription, visitor stories and test fixtures. No CRM files or server files.
- [ ] Test initial picker with time and warning, both contact options, switching back, submit, refusal, skip, refresh and re-open in demoQuotePage.test.ts, SetupDemoAppsView.test.ts and shell tests. Confirm missing behavior via vitest.
- [ ] Replace free text with company and activity and radio control. Send exactly { company, activity, contact: 'registered' } or { company, activity, contact: 'alternate', contact_name, contact_mobile }. Trim required single-line names and activity to 1..120, normalize local Saudi or international mobile including Arabic digits to E.164. No client-supplied registration identity. Keep CSRF and received semantics. No support action, session data storage or repeat submission.
- [ ] Use one polished branded welcome and non-obstructive edge tab. Reuse timer, setup and Storybook elements. Preserve read-only, support and expiry. Localize Arabic/English and preserve usual subscription notices.
- [ ] Verify focused tests with cd apps/web && ../../node_modules/.bin/vitest run demoQuotePage SetupDemoAppsView ShellNoticeBar shellNotices. Coordinator stages visitor changes after reviewing the diff.

### Task 2: Contract and reliable delivery

Own packages/commercial-contracts/src/demo.ts and tests, apps/web/server demo relay and its tests, apps/control-plane/src/demo and necessary schema migrations and fixtures, related relay/edge tests. No UI edits.
- [ ] Fail focused contract and relay, CP tests for the two Task 1 shapes, unknown/absent fields, rejection of old empty requests and forged identity, expired sessions and server-controlled mobile. Verify demoMobileSchema format and normalize local Saudi in UI.
- [ ] Implement demoQuoteSchema and requestQuote, one request per session. Use structured fields on demo_quotes, migrations under apps/control-plane/src/migrations, cleanup on terminal paths. Protect upgrades from re-export of old pending forms. Use an isolated database only.
- [ ] CRM POST /api/v1/integration/crm/leads, secret bound to server intake. Registration sends exactly {name, company, email, phone} from submitted details. Quote sends those four original fields and sales_request: {id, company, activity, contact, contact_name?, contact_mobile?}. id is stable quote UUID. Nested fields are Task 1's fields only. Dedicated quote key. No freeform message, activity trail or URL. Existing receipt shape, outbox ids only, timely purge, retry-safe.
- [ ] Verify via vitest run src/__tests__/demo.test.ts in commercial-contracts, relay tests and focused demo tests in control-plane with isolated PostgreSQL, including retry/cleanup tests. Coordinator stages this package.

### Task 3: Sales team

Own odoo-addons/liwan_crm and related CRM-only notify extensions, packages/contracts CRM schemas/tests, apps/web CRM-specific opportunity lists, detail, settings and locale files only, associated focused tests, migrations and contract fixtures. No visitor or control-plane changes.
- [ ] Add failing checks for Task 2 CRM POST via existing intake with dedicated server-only opt-in for sales requests (configurable per intake by authorized settings manager, default off). Public keys, disabled intake and cross-company data must not gain priority. Test registration, same-company match, identity conflict, approval of alternate details, retries, closed and already-followed-up cases.
- [ ] Implement validated nested sales_request per Task 2, storing request id for idempotency and retaining structured quote details/history on matched opportunity. Keep original lead identity and intake source. Reuse current company ACLs and sales follow-up/notifications. Distinguish any identity conflict for authorized manual review without linking wrong data.
- [ ] Show hot badge and details, order open hot leads first within filters, schedule due now preserving earlier due, one internal alert to owner or eligible managers. Clear hot priority upon recording follow-up or closure without losing history. No automatic dial or mail. Use stock priority where it fits. Keep generic customers unaffected unless configured.
- [ ] Run scratch Odoo targeted tests via npm run test:odoo -- --addons liwan_crm --no-dependents and targeted CRM Vitest cases. Verify migrations and API shape. Coordinator stages this package.

### Task 4: Integrated checks

- [ ] Reconcile owning docs, changed-contract tests and fixtures. Run policies, npm run check:fast, web lint, focused types and affected scratch tests. Exercise desktop and mobile flows with synthetic data.
- [ ] Independently review and test the combined result before protected publication. Validate no duplication after repeated delivery. No live release.
