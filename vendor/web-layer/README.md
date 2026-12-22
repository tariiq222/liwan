# Vendor web layer (platform center)

A Nuxt layer that adds the platform center to the vendor's own build of `apps/web`. The customer build never contains it:
only the `vendor-build` stage of `apps/web/Dockerfile` runs `npm -w apps/web run build -- --extends ../../vendor/web-layer`.
`apps/web/nuxt.config.ts` names nothing of it. This layer is the only code outside the control plane that imports
`@liwan/commercial-contracts/platform`.

Pages are written by the page packages (workspaces, operations and backups, health, releases and audit); this file is the
contract they share. The foundation (this package) owns `nuxt.config.ts`, `server/**`, `shared/**`, `app/composables`,
`app/modules`, `app/plugins`, `app/utils`, `tests/**` and the shell locale file.

## Server

Config, server only (env `NUXT_PLATFORM_CENTER_CONTROL_URL`, `NUXT_PLATFORM_SERVICE_ISSUER`, `NUXT_PLATFORM_SERVICE_KEY`): unset or
unusable (key under 32 bytes, a non-loopback `http` URL) means every route below answers 404.

The browser calls `/api/platform-center/<path>` only. The server, in this order and each step before any control-plane call:
config (404), route (404), a write's same-site JSON check (415/403), session cookie (401), client identity fields (400),
a write's query string (422: a write takes its body and nothing else), `/api/v1/me` for the acting id and the two read-only
flags and `/api/v1/platform-center/capabilities` for the capability names (both through the visitor's own session), a write
by a read-only tenant or account (403 `tenant_read_only` for `platform.read_only` of `/api/v1/me`, 403 `user_read_only`
for its `read_only`; only an explicit `false` lets the write on, and reads are not affected), the route's capability (403),
a write's rate limit (10 a minute per user, 429), the route's input (422). Then it signs `{actor_user_id, input}` with the service key and POSTs it to the control plane. No cookie or browser header
goes along. The answer is parsed with the route's schema again; a control-plane 401, 5xx, timeout or mismatch is 503. Every
response is `Cache-Control: no-store`; a 404 is answered by the gate itself, because Nitro's error handler would rewrite a
thrown one to `no-cache`. Errors are `{statusCode, data: {code, message}}`.

A query or body key `actor_user_id` (any case, any depth) is refused with 400. The call log filter is therefore `user_id`.

| Browser route | Capability | Query keys (input) | Answer schema (`@liwan/commercial-contracts/platform/read`) |
| --- | --- | --- | --- |
| `GET /workspaces` | `workspaces.read` | `page`, `q`, `mode` | `platformWorkspaceListSchema` |
| `GET /workspaces/{id}/state` | `workspaces.read` | none | `platformWorkspaceStateSchema` |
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

`{id}` is a lowercase UUID, the workspace's. The withdrawal is the one exception: despite the `workspaces/` segment its id is the
owning customer's (a workspace record's `customer_id`), and a workspace id answers 404. A list answers
`{items, total, page, page_size: 25}`. There is no route to ask for or confirm a
deletion, restore a workspace, suspend one or act on an operation; the route table in
`server/utils/platformCenter/routes.ts` and `tests/gate.test.ts` keep it that way.

## Client

```ts
usePlatformCenterApi<T>(path: MaybeRefOrGetter<string>, schema: ZodType<T>, options?: { query?: MaybeRefOrGetter<Record<string, string | number | null | undefined> | undefined>; lazy?: boolean })
// returns useAsyncData's { data, error, status, refresh }; refetches when path or query changes; key is the URL
usePlatformCenterWithdraw(): (customerId: string, reason: string) => Promise<PlatformDeletionWithdrawResult>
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
| Workspaces | `/platform-center/workspaces`, `/platform-center/workspaces/[id]` | `platform_center.workspaces.read` |
| Operations | `/platform-center/operations`, `/platform-center/operations/[id]` | `platform_center.workspaces.read` |
| Backups | `/platform-center/backups` | `platform_center.backups.read` |
| Releases | `/platform-center/releases` | `platform_center.releases.read` |
| Platform log | `/platform-center/audit` | `platform_center.audit.read` |

A page that needs `workspaces.deletion.withdraw` (the withdraw form on `/platform-center/workspaces/[id]`) checks it with
`useAccess()` like any page and shows the form only to a holder. Pages live in `app/pages/platform-center/**`, components in
`app/components/platform-center/<family>/`.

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
| `platformCenterAudit.json` | health, releases and audit package | `platformCenterAudit` |

ar and en carry the same keys (tests check it). Arabic is the default and the UI is RTL-first, so pages use logical Tailwind
properties and the shared components from `packages/ui`.

## Checks

`npm -w vendor/web-layer run test` (gate, route table, config, composable, manifest, locale parity and the customer-build proof),
`npm -w vendor/web-layer run lint`, `npm -w apps/web run test -- app/modules`, `python3 -B tools/arch_policy.py`.
