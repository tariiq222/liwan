# Per-customer limits and switch-off warnings in the team customer file

Date: 2026-12-29. Status: approved by the owner (2026-12-29).

Base: the «الاشتراك والوحدات» card of the team customer file (`vendor/web-layer/app/components/platform-center/customers/CustomerModules.vue`),
which is on branch `codex/tools-integrate-liwan-admin` (PR 1574) and not on `main`. Implementation starts after PR 1574 merges.
All paths and line references below were read on that branch.

## Intent

The LiwanOS team serves the customer: it picks a starting package, switches modules and sets that customer's limits in one
place. Today modules and prices are editable there, limits are not, and switching off a channel module shows a
confirmation that is not true for channels.

## Owner decisions

- Extend the existing card; no second screen (2026-12-29, «نعم، نكمل الموجودة»).
- One mechanism, unified by default, the same way as for HR modules; no duplicated code or components
  (2026-12-29, «نفس الي سوينا في hr استخدم اليه واحده وموحده افتراضيا لاتكرر لي الاكواد والمكونات»).
- The design and the interactive drawing were approved (2026-12-29, «نعم، اكتبها»).
- Package limit numbers are a pricing decision that is not taken; no number is invented.
- A deliberately switched-off channel module stops in both directions; inbound messages arriving while off are not stored
  (owner decision 2026-12-29, shipped in PR 1577: `liwan_inbox/models/channel.py` `_liwan_require_kind`,
  `models/message.py`, `controllers/hooks.py`, `controllers/tiktok_hooks.py`). An unpaid or expired tenant keeps receiving.

## Goals

1. Every limit an application declares appears under that application's line in the card, with no per-application code.
2. An empty field keeps today's behaviour; a number applies to this customer's subscription only.
3. A module can carry its own switch-off warning; the card shows it in the existing removal confirmation.

## Non-goals

- Package limit values, prices per limit, or charging by limit. The team edits prices by hand as today.
- Presets that set limits. Presets keep selecting modules only.
- Explicit "unlimited" over a finite default. No application limit has a finite default today.
- The platform limits (users, storage, branches, AI) keep their product-quantity path and do not appear here.
- A customer-facing view, a new capability, or any change to what a switched-off module does.

## Approaches

1. **A field on the subscription line next to the module choice (chosen).** One store with the module choice, one save, one
   reason, one history; a new limit needs only its registry declaration and release entry. Costs a new field across
   subscriptions, contracts and the control plane.
2. **One extra product per limit, sold by quantity** (how extra users are sold). Visible on the invoice, but needs a product,
   a price and an operator mapping entry per limit, and per-limit pricing is undecided.

## Behaviour

### Limits

- The card shows a «الحدود» block under an application line when that application declares limits. Customer Messages has
  `inbox.channels`, `inbox.messages_out` (per month) and `inbox.campaign_recipients` (per month); Projects has
  `projects.max_projects`; Telephony has `telephony.extensions`. All of them are in scope. HR declares none, so nothing
  shows.
- A limit is always shown under its application, also while a related module is off, and its stored number survives
  switching that module off (limits declare no parent module).
- Each field has the limit's Arabic and English label, an empty state reading «الافتراضي», and the limit the workspace
  currently runs beside it when the platform read provides one. Usage counters are not shown.
- Accepted input: a whole number from 0 to `MAX_ENTITLEMENT_LIMIT`. 0 means none allowed. Empty removes the override.
- Today's default for these three is `null` (unlimited) for a customer who bought the application
  (`packages/commercial-contracts/src/commercial/entitlements.ts:192-195`, no ceiling in
  `deploy/catalog/solutions/platform_v5.json:98-100`, the example billing-source mapping sets none). Static reading only.
- Changes are saved with the module choice: the same button, required reason, revision check and subscription log.
- Lowering a limit below current use deletes nothing; only new additions or sends are refused
  (`require_within_limit`).
- Who may edit: `subscriptions.manage`, as for modules.

### Switch-off warning

- A module definition may declare a warning text in Arabic and English.
- The removal confirmation lists each removed module and, under it, its warning. The existing general sentence (access
  stops at once, existing data stays readable) stays unchanged.
- `inbox.whatsapp` and `inbox.tiktok` declare: the channel stops in both directions; customer messages arriving while it is
  off are not stored and cannot be recovered; old conversations stay readable. The two differ: TikTok's warning says part of
  the messages can be imported after switching on, and that TikTok's own automatic messages continue unless turned off first;
  WhatsApp's warning says the messages may not be recoverable.

## How it is built

- **Declaration (Odoo registry).** The application limits gain `label_ar`/`label_en` in the feature registries of
  `liwan_inbox`, `liwan_pmo` and `liwan_telephony`; the registry, serializer and `PlatformFeatureSchema` already carry
  labels. Boolean modules may gain the warning pair, which the registry validator, the `/api/v1/platform/features`
  serializer and `PlatformFeatureSchema` must add. The card shows a limit without a label by its key.
- **Store.** `liwan.subscription.line` gains the line's limit overrides (limit key to integer), beside `options`
  (`liwan_subscriptions/models/subscription_line.py`), with a schema version bump and migration. It is the only source.
- **Write contract.** Omitted keeps the stored overrides; present replaces them; `{}` clears them. The snapshot and served
  line leave the key out when empty, so existing subscriptions change no body and no revision.
- **Control plane.** `lines[].limits` is accepted by the snapshot schema (`events/catalogue.ts`), carried by
  `billing-source/mapping.ts`, merged over `mapping.platform_limits` in `billing-source/release-compiler.ts`, and listed
  in `billing-archive/registry.ts`. The subscription write refuses a bad shape; the vendor layer's hook (the base
  refuses every override) refuses a key that is not a registered limit. Odoo cannot tell an application limit from a
  platform one, so a platform key passes the write and is held by the control plane. Which application a product buys is
  known only to the control plane, so another application's limit or a derived key holds the subscription with a clear
  cause after the save, as a bad module choice does; the card cannot produce one. Lines of one application that disagree
  on a key hold it too.
- **Platform read.** `module_catalog.applications[]` also lists the application's limit keys
  (`platform/read/subscriptions.ts` in contracts and control plane), so the card needs no list of its own.
- **Card.** `CustomerModules.vue` / `CustomerModuleLine.vue` render limit fields and warnings from that data. No component
  or condition names an application. The same contract-support guard used for `options`
  (`moduleContractSupported`) keeps the fields read-only if a schema would strip `limits`.
- **Release order.** The control plane accepts `lines[].limits` before Liwan can send it.

## Four design checks

| Check | Answer |
| --- | --- |
| Options as settings | Each limit's number. Scope: the customer's subscription line. Default: empty. Editor: `subscriptions.manage`. Existing data: untouched; only edited lines change. |
| Links between applications | No new link and no bridge. Same path as module choices: subscriptions, contracts, control plane, tenant policy. |
| Base and modules | No new module or sub-feature. |
| Architecture and clean code | One store (the line), one declaration (the registry and release), one card. A new limit or warning needs a declaration only. No parallel field, no inbox-specific code. |

Commercial only: it lives in the vendor layer and control plane, so `non_saas` shows nothing new (R8). Sensitive path
(schema, authorization-adjacent entitlements, cross-layer): worker, separate tester, critical review.

## Verification the plan must include

- A billing-source delivery test asserting the three inbox keys: `null` with no override, the number with one, `null` again
  after clearing, `0` for a customer without the application.
- The snapshot of a line without overrides is byte-identical to today's.
- Refusals: unknown key, another application's limit, derived key, negative and oversized values.
- Card tests in Arabic RTL: fields from data only, warning in the confirmation, read-only without permission.

## Left to the builder

Field type and migration details, hold code names, field layout inside the existing card, and test placement.
