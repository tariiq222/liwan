# Telephony inbound flow implementation plan

> Status (2026-12-19): implemented on `main` — the visual IVR is `telephony_ivr.py` and the related models in `odoo-addons/liwan_telephony`, with the flow editor at `apps/web/app/pages/settings/apps/telephony/ivr.vue`. The body below is the original plan.

> Workers use subagent-driven development and focused regression tests.

**Goal:** Give every company a visual inbound call flow with business hours, selectable IVR prompts and optional generation billed to the existing Liwan AI balance.

**Architecture:** Odoo owns the company's settings. FreeSWITCH uses the synchronized cell projection to route and play calls. The Liwan AI service owns provider credentials and generation pricing, while the existing tenant ledger remains the owner of allowances and balance.

**Stack:** Odoo 19, Nuxt 4, Zod, FreeSWITCH, PostgreSQL and the Liwan AI service.

**Spec:** [Call flow, hours, visual editor and prompt generation](../specs/2026-12-11-telephony-visual-ivr-design.md).

## Global constraints

- Scope settings, media and destinations by company inside the tenant. Gate reads, writes and activations on the server.
- Keep existing number routes operating during schema upgrade. Add repeatable cell schema migrations and use a scratch database.
- Keep processing calls without Odoo or an external voice service. Enable standby audio only after the validated file and routing revision reach the cell.
- Use the existing AI balance for generation. A Liwan-owned provider key stays in its service. Use provider mocks in development tests.
- Deliver company hours first as a complete, reviewable candidate. Build the visual IVR editor on its accepted inbound routing contract. Paid audio generation, the supervisor board, reports and health each have separate sensitive delivery candidates.

## Review focus

- Time boundaries are start-inclusive and end-exclusive in the selected timezone. A dated exception with no windows closes the day. Test default scope and split days.
- Post-authentication routing decisions are identical for authenticated direct SIP and gateway calls. Test both with two companies.
- Answering for audio does not mark a call answered by staff. Test live ingestion and CDR recovery for all exits after IVR.
- Concurrent or retried activation preserves the last working revision. Test a failed audio transfer and retry, and a newer activation superseding an older request.
- Replaying or accepting a preview never creates another charge. Test two simultaneous quotes and reused operation keys.

### Task 1: Business hours model and contracts

**Odoo and contracts:** Add company-scoped business hours and its API under the IVR feature and company administration scope. This package owns all `odoo-addons/liwan_telephony` files and `packages/contracts/src/telephony` for this slice, plus its contract fixtures. The hours endpoint is `GET/PUT /api/v1/telephony/business-hours`. The weekly windows are `{day,startMinute,endMinute}` with Monday 0, local minutes 0–1440 and strictly increasing ranges. Dated exceptions are `{date,windows:[{startMinute,endMinute}]}` with empty windows for closures. Settings carry `timezone`, weekly windows, exceptions and a typed `closedDestination`; an unset closed destination cannot be used for an opted-in DID. Add `followBusinessHours` to each DID line entry, default false. Send `company_id` in line, extension and queue sync, and DID `follow_business_hours` in line sync. Sync hours with signed `PUT /routing/hours/{company_id}` from an after-commit action. Its body carries `database`, `revision`, `timezone`, `weekly`, `exceptions`, `closed_destination`; translate endpoint field casing in the serializer. Translate the destination to `{type,target}` with type `extension|queue|announcement|hangup`, and target extension number, string queue ID, approved cell announcement key, or null. Queue availability is governed by the existing feature. Use one Odoo schema writer.

- [ ] Odoo tests pin default, validation, opt-in, same-company destinations, migration and signed payload.
- [ ] Run focused addon and contract tests. Check the generated API surface once on the integrated candidate.

### Task 2: Apply business hours in the cell

**Cell runtime:** Own `apps/pbx-agent` and `deploy/telephony`. Verify signed requests against tenant database identity before storing a validated hours snapshot keyed on tenant and company. Ignore revisions older than the active one. Add a repeatable schema upgrade from the queue version. Store the DID opt-in and company identity with its line projection. Resolve `is_open` by converting the trusted call clock to an IANA zone and selecting an override before weekly windows. Apply only after the existing SIP or gateway route has been validated. Dispatch open, unconfigured and closed routes through the existing destination builders and maintain limits, tenant identification and line identification. On invalid or missing synchronized opt-in policy, keep the known inbound destination available until a full validated setting is synchronized.

- [ ] Cell tests pin timezone, boundary, override, no-op existing route, SIP/gateway equivalence, cell upgrade and independent tenants.
- [ ] Run focused cell tests.

### Task 3: Visual editor, audio and IVR

**Odoo and cell:** Add same-company IVR menus with unique single-digit keypad options, bounded retry and timeout, a typed fallback and reference protection. Store company audio with validated MP3/WAV input, protected preview and a normalized cell playback file. Define an activation revision that includes the prompt and configured graph; hand over only after the cell has the file and graph. Use the existing signed agent boundary for synchronization. Share destination logic with A. Extend ESL and CDR interpretation so audio playback, queued and human-answered states are represented correctly.

**Web:** Own `apps/web/app/components/telephony`, pages/settings and telephony locales/stories. Use the stable API and existing settings creation and edit layout. Build the RTL graph from the actual typed configuration with selectable steps/connections, all branches, fit and keyboard support. Keep the editor in the page. Publish and preview before activation.

- [ ] Verify valid digits, invalid digit retry, timeout, hangup in IVR, missing audio fallback and direct extension or queue response.
- [ ] Verify a failed activation leaves the previous active version, and old audio revisions continue to answer in-flight calls.
- [ ] Verify a start-to-finish browser flow with two tenants, upload and graph selection, and real local FreeSWITCH sound, both ingress modes and CDR repair.

### Task 4: Billed generation

**AI service and balance:** Add typed character-metered usage to the existing AI charging and limits, with atomic quote reservation alongside chat, one settlement per operation, and a release on failed delivery. Add a single ElevenLabs provider adapter with configured models, allowed voice catalog, rate and margin. Treat the returned file as a draft in the same media flow. The vendor setting is the only place to configure the Liwan-owned secret.

**Web:** Add the upload or generate actions in the message step. Generation presents the exact accepted quote, role-refusal state, preview and approval. A generated WAV follows the same publishing path as an uploaded WAV.

- [ ] Verify repeated or conflicting requests, expiry, insufficient balance, monthly cap, provider timeout, no charge on playback or approval, and private handling of configuration.
- [ ] Verify that the customer API and UI cannot accept or return the provider credential, and that customer-hosted upload works independently.

### Task 5: Supervisor, reports and health

- [ ] Extend the existing supervisor agents page with waiting and active call state scoped to the company. Verify stale, empty and failure states and capability checks for every management action.
- [ ] Derive total, answered, abandoned and wait metrics from normalized queue events. Pin time boundaries and cross-queue outcomes, then add filtered aggregate/export paths using the same read scope.
- [ ] Add an operational health page for line, phone, cell reachability and active-call status. Verify that unreachable and stale measurements appear accurately and that no cell-wide tenant data is disclosed.
- [ ] A fresh reviewer and tester verify each integrated sensitive candidate. Commit and publish only with the repository's gates. Deployment and STC test use an explicitly authorized environment.
