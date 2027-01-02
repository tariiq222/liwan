# Vendor web layer (platform center)

A Nuxt layer that adds the platform center to the vendor's own build of `apps/web`. The customer build never contains it:
only the `vendor-build` stage of `apps/web/Dockerfile` runs `npm -w apps/web run build -- --extends ../../vendor/web-layer`.
`apps/web/nuxt.config.ts` names nothing of it. Build from the repository root with
`npm -w apps/web run build -- --extends ../../vendor/web-layer`; the Docker equivalent is
`docker build --target vendor -f apps/web/Dockerfile .`. A Docker build without a target produces the customer image.
Set the existing `LIWAN_TENANCY_MODE` build argument to `shared` when building for the shared runtime, as in the
[environment bring-up guide](../../docs/operations/environment-bringup.md); extending the layer alone does not activate support access.
This layer is the only code outside the control plane that imports
`@liwan/commercial-contracts/platform`.

Pages are written by the page packages (workspaces, operations and backups, health, releases and audit); this file is the
contract they share. The foundation (this package) owns `nuxt.config.ts`, `server/**`, `shared/**`, `app/composables`,
`app/modules`, `app/plugins`, `app/utils`, `tests/**` and the shell locale file.

## Server

Config, server only (env `NUXT_PLATFORM_CENTER_CONTROL_URL`, `NUXT_PLATFORM_SERVICE_ISSUER`, `NUXT_PLATFORM_SERVICE_KEY`): unset or
unusable (key under 32 bytes, a non-loopback `http` URL) means every route below answers 404. `NUXT_PLATFORM_CENTER_PROXY_URL`
is the forward proxy the calls to an `https` control plane tunnel through, needed when it is on another host; empty calls it directly.

The browser calls `/api/platform-center/<path>` only. Before calling the control plane, the server checks configuration
and route availability (404), requires same-site JSON on writes (415/403) and checks for a session cookie (401).
It rejects identity fields in the query (400) and any query on a write (422). The shared session admission check runs
before reading the request body or loading the acting user. Dedicated Odoo reads use the upstream request budget.
After parsing any write body, the server reads the acting ID and read-only flags from `/api/v1/me` and permissions
from `/api/v1/platform-center/capabilities` using the visitor's own session. That response must include
`actor_user_id` matching `/api/v1/me.id` and the account's permanent `actor_subject`; a mismatched ID answers 401,
and a malformed successful capability response (including a missing subject) answers 503. No browser-supplied identity is used. Only an explicit `false` on both read-only
flags permits a write. A read-only tenant returns 403 `tenant_read_only` and a read-only user returns 403 `user_read_only`.
The server checks the route capability (403), applies the write limit (10 per minute per user, 429) and validates
the route input (422). Then it signs `{actor_user_id, actor_subject, input}` with the service key and POSTs it to the control plane. No cookie or browser header
goes along. The answer is parsed with the route's schema again; a control-plane 401, 5xx, timeout or mismatch is 503. Every
response is `Cache-Control: no-store`; a 404 is answered by the gate itself, because Nitro's error handler would rewrite a
thrown one to `no-cache`. Errors are `{statusCode, data: {code, message}}`.

Client query or body fields naming an actor, subject, issuer or signing key are refused with 400 (case-insensitive,
including nested identity fields). The call log filter is therefore `user_id`. The issuer and signing key come only
from server configuration; the actor ID and permanent subject come only from the bound session reads.

| Browser route | Capability | Query keys (input) | Answer schema (`@liwan/commercial-contracts/platform/read`) |
| --- | --- | --- | --- |
| `GET /workspaces` | `workspaces.read` | `page`, `q`, `mode` | `platformWorkspaceListSchema` |
| `GET /workspaces/{id}/state` | `workspaces.read` | none | `platformWorkspaceStateSchema` |
| `GET /subscriptions/{subscription_id}/state` | `workspaces.read` | none | `platformSubscriptionStateSchema` |
| `GET /demos` | `workspaces.read` | `page` | `platformDemoListSchema` |
| `GET /operations` | `workspaces.read` | `page`, `workspace_id`, `status` | `platformOperationListSchema` |
| `GET /operations/{id}` | `workspaces.read` | `source` (`legacy` or `shared`, required) | `platformOperationDetailSchema` |
| `GET /backups` | `backups.read` | `page` | `platformBackupStatusSchema` |
| `GET /workspaces/{id}/backups` | `backups.read` | `page` | `platformWorkspaceBackupsSchema` |
| `GET /health` | `health.read` | none | `platformHealthSchema` |
| `GET /attention` | `workspaces.read` | none | `platformAttentionSchema` |
| `GET /releases/catalog` | `releases.read` | `page` | `platformCatalogListSchema` |
| `GET /releases/hosts` | `releases.read` | `page` | `platformHostReleaseListSchema` |
| `GET /audit` | `audit.read` | `page`, `action`, `actor`, `customer_id`, `from`, `to` | `platformAuditListSchema` |
| `GET /audit/platform-calls` | `audit.read` | `page`, `user_id`, `capability`, `result`, `route` | `platformCallListSchema` |
| `POST /workspaces/{customer_id}/deletion/withdraw` | `workspaces.deletion.withdraw` | body `{ reason }` only (3 to 1000 characters) | `platformDeletionWithdrawResultSchema` from `shared/platformCenter.ts` |
| `POST /demos/{slug}/extend` | `operations.manage` | body `{ hours, expected_expires_at, reason }` (1 to 24 hours) | `platformDemoActionSchema` from `@liwan/commercial-contracts/platform` |
| `POST /demos/{slug}/drop` | `operations.manage` | body `{ confirm_slug, clear_cooldown, reason }` | `platformDemoActionSchema` from `@liwan/commercial-contracts/platform` |

`{subscription_id}` is the positive numeric billing subscription ID (up to 15 digits).
`{id}` is a lowercase UUID, the workspace's. The withdrawal is the one exception: despite the `workspaces/` segment its id is the
owning customer's (a workspace record's `customer_id`), and a workspace id answers 404. A list answers
`{items, total, page, page_size: 25}`. The demo list adds `capacity: { used, limit }` over all pages; a null limit means new
demos are disabled. `{slug}` is `demo-` followed by 12 lowercase hexadecimal characters. There is no route to ask for or confirm a
deletion, restore a workspace, suspend one or act on an operation; the route table in
`server/utils/platformCenter/routes.ts` and `tests/gate.test.ts` keep it that way.

## Client

```ts
usePlatformCenterApi<T>(path: MaybeRefOrGetter<string>, schema: ZodType<T>, options?: { query?: MaybeRefOrGetter<Record<string, string | number | null | undefined> | undefined>; lazy?: boolean })
// returns useAsyncData's { data, error, status, refresh }; refetches when path or query changes; key is the URL
usePlatformCenterWithdraw(): (customerId: string, reason: string) => Promise<PlatformDeletionWithdrawResult>
usePlatformCenterDemoAction(): (slug: string, action: 'extend' | 'drop', input: PlatformDemoExtendInput | PlatformDemoDropInput) => Promise<PlatformDemoAction>
```

`path` is the table's route below `/api/platform-center`, for example `usePlatformCenterApi('/workspaces', platformWorkspaceListSchema, { query: () => ({ page: page.value, q: q.value }) })`.
Helpers in `app/utils/platformCenter.ts`: `platformCenterUrl(path, query)`, `platformCenterErrorCode(error)`,
`platformCenterErrorKey(error)` (a locale key under `platformCenter.errors.*`). Pages import the schemas from the contracts
package and never write a platform path by hand.

## Navigation, pages and capabilities

The manifest (`app/modules/platform-center/manifest.ts`, registered by `app/plugins/00.platform-center.ts` through
`registerAppManifest`) declares feature `platform_center.enabled`, prefix `/platform-center`, one rail entry and these items.
The client capability keys are the Odoo keys, `platform_center.<name>`.

| Nav item | Path | Capability |
| --- | --- | --- |
| Service health (the index) | `/platform-center` | `platform_center.health.read` or `platform_center.workspaces.read` (health and the attention list each need their own) |
| Customer files | `/platform-center/customers`, `/platform-center/customers/[id]` | `platform_center.workspaces.read` and `customers.read` |
| Workspaces | `/platform-center/workspaces`, `/platform-center/workspaces/[id]` | `platform_center.workspaces.read` |
| Support visit (record action) | `/platform-center/workspaces/support/[id]` | `platform_center.workspaces.read` and `platform_center.workspaces.support.enter` |
| Operations | `/platform-center/operations`, `/platform-center/operations/[id]` | `platform_center.workspaces.read` |
| Backups | `/platform-center/backups` | `platform_center.backups.read` |
| Releases | `/platform-center/releases` | `platform_center.releases.read` |
| Platform log | `/platform-center/audit` | `platform_center.audit.read` |

A page that needs `workspaces.deletion.withdraw` (the withdraw form on `/platform-center/workspaces/[id]`) checks it with
`useAccess()` like any page and shows the form only to a holder. Pages live in `app/pages/platform-center/**`, components in
`app/components/platform-center/<family>/`.

The demo list on `/platform-center/workspaces` offers extend, end and waiting-period clearance to a holder of
`platform_center.operations.manage` whose account and company are writable. Each needs a reason, and a drop also needs the
typed slug. A confirmation is discarded when the row, the signed-in person, the company or the permission changes; a 409
refreshes the list and asks for a new one. The CRM lead link shows only with `crm.leads.read`. The actions reach the demos
held by the control plane at `NUXT_PLATFORM_CENTER_CONTROL_URL` and no other service.

### Activating and opening a support visit

The vendor build must install and enable `liwan_platform_center` for the Liwan company and grant the employee both
workspace read and explicit support entry capabilities. The control plane must grant the same permanent subject the
corresponding capabilities under the configured service issuer. Build inclusion and a visible link do not grant authority.
For control-service setup see [its README](../../apps/control-plane/README.md); for broker process activation, trusted origins,
source modes, socket ownership and fail-closed operational behavior use the [private support broker runbook](SUPPORT_BROKER.md).

The customer file offers **Visit workspace for support** beside each subscription. It takes the workspace UUID from that
subscription's current control-plane state, matched by customer, subscription ID and revision; it never derives a target
from a subscription URL or the product-code mapping. The workspace record offers the same action for its verified current
UUID. Both require the observable active/SaaS/shared-managed/operations-enabled state and the two local capabilities.
Missing grants and unavailable current binding evidence are displayed separately. The broker rechecks the live staff grants,
registered employee, control-plane grants and target binding when entry is issued and during the visit. The target workspace
enforces its current support-consent setting and validates the visit on each request.

The existing support page collects the required reason, then sends only `{workspace_id, reason}` to
`POST /api/platform-center/support/issue`. It transfers the returned ticket in a same-window POST to the server-verified
workspace host; it does not put the ticket in a URL, persistent storage or an application query cache. A changed user, company,
workspace or permission invalidates an in-flight browser hand-off. The sanitized return path preserves the originating
customer or workspace file. With no configured broker the issue route returns 404; any issue refusal is a generic 403.

## Locale files

`i18n/locales/{ar,en}/`, listed in `nuxt.config.ts`, one top-level key each (equal to the file name):

| File | Owner | Top-level key |
| --- | --- | --- |
| `platformCenter.json` | foundation: title, `nav.*`, `common.*`, `errors.*`, `capabilities.*` | `platformCenter` |
| `platformCenterWorkspaces.json` | workspaces package | `platformCenterWorkspaces` |
| `platformCenterOperations.json` | operations and backups package | `platformCenterOperations` |
| `platformCenterBackups.json` | operations and backups package | `platformCenterBackups` |
| `platformCenterHealth.json` | health, releases and audit package | `platformCenterHealth` |
| `platformCenterReleases.json` | health, releases and audit package | `platformCenterReleases` |
| `platformCenterCustomers.json` | customer directory, file and invoices | `platformCenterCustomers` |
| `platformCenterModules.json` | subscription modules | `platformCenterModules` |
| `platformCenterJourney.json` | journey and history | `platformCenterJourney` |
| `platformCenterAudit.json` | health, releases and audit package | `platformCenterAudit` |

The support page and support action import `platformCenterSupport.json` directly with local i18n scope, preserving
the host app's global messages. It is vendor-owned and is not added to the global locale file list.

ar and en carry the same keys (tests check it). Arabic is the default and the UI is RTL-first, so pages use logical Tailwind
properties and the shared components from `packages/ui`.

## Checks

`npm -w vendor/web-layer run test` (gate, route table, config, composable, manifest, locale parity and the customer-build proof),
`npm -w vendor/web-layer run lint`, `npm -w apps/web run test -- app/modules`, `python3 -B tools/arch_policy.py`.
