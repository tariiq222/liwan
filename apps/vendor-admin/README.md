# LiwanOS vendor admin (`apps/vendor-admin`)

This is the transition console. The [approved staff experience](../../docs/operations/liwan-infrastructure.md)
uses one company workspace with role-based access and server-enforced grants. Retain this console until each
replacement passes with its intended role and the team operates for seven actual days without using it.
The independent app described below remains subject to VA1 throughout the transition.

The staff console of the LiwanOS vendor: customers (every client, with its subscription and workspace), plans, add-ons, catalog, invoices, operations, audit and
the team that may use them. It is a separate Nuxt 4 application from the customer app (`apps/web`) and is served on its own
`admin` host. Arabic is the default locale and the UI is RTL-first. Design rules: [DESIGN.md](../../DESIGN.md).

## Boundaries

- It renders with the shared layers `@liwan/ui` and `@liwan/commercial-ui` and takes types and request signing from
  `@liwan/commercial-contracts`. It never imports `apps/web`, `odoo-addons`, `@liwan/contracts` or the control plane code,
  and never calls an Odoo route (rule `VA1` in `tools/arch_policy.py`). `apps/web` never imports this app.
- There is no `/vendor` page prefix: pages are `/overview`, `/customers` (`/customers/new`, `/customers/{id}?tab=` and, for a workspace that has no commercial record, `/tenants/{id}`), `/operations`, `/catalog` (the applications of the current published version, with read-only imported releases at `/catalog/releases`), `/addons`, `/plans`,
  `/invoices`, `/audit`, `/team`, `/login` and `/enroll`. The API prefix `/api/vendor/v1/**` names the upstream
  control plane surface, not a page.

### Demo operations

The **منصة التجارب** section on `/operations` is available to owner and operations staff through `vendor.operations.run`.
`GET /api/vendor/v1/demos?page=1` lists bounded operational data only; visitor details, CRM references and entry handles stay private.
`POST /api/vendor/v1/demos/{slug}/drop` requires fresh step-up and the strict body `{confirm_slug, reason}` (the slug must match; reason 3–1000 characters).
The BFF signs these session-authenticated calls to `/v1/demos*`; it never exposes the platform-signature demo routes.
The server rechecks the staff grant in the transaction and audits its trusted `account:<id>` actor. Ending is idempotent and preserves cooldown.
Entry handoffs are cancelled immediately; the existing worker subsequently unpublishes the host and deletes its database and files.
The panel reports pending, retrying and completed cleanup without raw errors. Refresh follows the server state; an in-flight operation or a stopped worker can delay cleanup.

## How the BFF relates to the control plane

The browser talks only to this app's own server routes (`server/api/**`, the backend for frontend). The BFF holds the
service key and forwards each call to the control plane (`apps/control-plane`) as a signed request
(`signServiceRequest` from `@liwan/commercial-contracts/server`):

- Anonymous sign-in and enrollment routes (`/v1/admin/auth/*`) are signed with `anonymous: true`.
- All other routes are signed with the numeric account id taken from the session cookie, plus the header `x-liwan-session`.
- The session cookie (`__Host-liwan_admin`, `HttpOnly; Secure; SameSite=Strict; Path=/`; on a loopback `http:` origin in
  development only: `liwan_admin` without `Secure`) is never forwarded upstream.
- **The BFF always overwrites `x-liwan-client-ip`** with `getRequestIP(event, { xForwardedFor: trustProxy })`. A value sent
  by the browser is never forwarded. Turn `NUXT_TRUST_PROXY` on only behind the edge that sets `X-Forwarded-For` itself.
- Without a service key of at least 32 bytes every API route answers `503 { "code": "vendor_unavailable" }`.
- Request bodies are capped at 64 KiB at every hop: the edge (`request_body { max_size 64KB }` in
  `deploy/vendor-admin/Caddyfile.snippet`), this BFF (`413 payload_too_large`) and the control plane.
  The one exception is a payment receipt, `POST /api/vendor/v1/commercial/invoices/{id}/receipts`: the BFF reads the raw bytes of a PDF, JPEG or PNG up to 5 MiB
  (`413 payload_too_large` above that, `415 unsupported_media_type` for any other type), signs those bytes and forwards them with their type. The edge block
  (`deploy/vendor-admin/Caddyfile.snippet`) allows 5 MiB on that path only. A stored receipt comes back through `GET /api/vendor/v1/commercial/receipts/{id}` as an attachment
  (`Content-Disposition: attachment`, `nosniff`, `no-store`), never inline.

## Environment

| Variable | runtimeConfig key (private) | Meaning |
|---|---|---|
| `NUXT_CONTROL_URL` | `controlUrl` | Base URL of the control plane (`https://` outside loopback). |
| `NUXT_SERVICE_KEY` | `serviceKey` | Service key, at least 32 bytes; equals the control plane `CONTROL_SERVICE_KEY`. |
| `NUXT_INSTALLATION_ID` | `installationId` | Equals the control plane `CONTROL_INSTALLATION_ID`. |
| `NUXT_ADMIN_ORIGIN` | `adminOrigin` | Public origin of this app, for example `https://admin.example.com`; decides the cookie flavour. |
| `NUXT_TRUST_PROXY` | `trustProxy` | `true` when a trusted reverse proxy sets `X-Forwarded-For`. |
| `NUXT_PUBLIC_DEV_LOGIN` | `public.devLogin` | Local development only (the one public setting): `true` turns on the developer sign-in (see "Developer sign-in (local only)"). Never set it in production. |

The control plane additionally needs `ADMIN_SECRET_KEYS`, `ADMIN_SECRET_KEY_ID`, `ADMIN_RP_ID` and `ADMIN_ORIGIN` (see
`deploy/control-plane/env.example`); `ADMIN_ORIGIN` must equal `NUXT_ADMIN_ORIGIN`. `deploy/vendor-admin/env.example` is
the template for this app.

## Deployment

The edge block is `deploy/vendor-admin/Caddyfile.snippet`; the environment template is `deploy/vendor-admin/env.example`.

- Publish only the edge (https). **Port 3100 must never be published outside the container network**: with `trustProxy` on,
  the BFF believes `X-Forwarded-For`, so it must be reachable from the edge alone.
- With an https `NUXT_ADMIN_ORIGIN`, `NUXT_TRUST_PROXY` must be `true`; the BFF answers `503` otherwise.
- The Caddy block sets `X-Forwarded-For` to the remote address itself (it overwrites, never appends) and caps request
  bodies at 64KB (5 MiB for the receipt upload alone). The control plane stays on the private network.
- The edge answers every response with `Cache-Control: no-store`, except the hashed build assets (`/_nuxt/*`): they carry
  `private, max-age=31536000, immutable` so the browser keeps them, because their names change with every build and
  the document that names them stays `no-store`. Without this the browser fetched the same files again on the first page after sign-in (22 of 28 in one measurement).
  `/_nuxt/builds/*` is excluded: `latest.json` keeps its name while its content changes with every build.

## Run locally

Use the Node version pinned in `.nvmrc` (see `docs/testing.md`).

```sh
npm ci --ignore-scripts
export NUXT_CONTROL_URL=http://127.0.0.1:<control plane port>
export NUXT_SERVICE_KEY=<same value as CONTROL_SERVICE_KEY>
export NUXT_INSTALLATION_ID=<same value as CONTROL_INSTALLATION_ID>
export NUXT_ADMIN_ORIGIN=http://localhost:3100
npm -w apps/vendor-admin run dev -- --port 3100
```

Start the control plane with `ADMIN_RP_ID=localhost` and `ADMIN_ORIGIN=http://localhost:3100`, create the first owner with
`npm -w apps/control-plane run admin -- bootstrap-owner ...`, and open the printed `.../enroll#...` link. See
`docs/operations/saas-commercial-runbook.md`, section 3.

### Developer sign-in (local only)

The login page and the step-up panel can offer one-click buttons ("دخول التطوير" and "تأكيد التطوير") that skip the passkey
and authenticator. They exist only on a developer machine and are refused everywhere else:

- Control plane: set `ADMIN_DEV_LOGIN_EMAIL=<email>` (with `ADMIN_ORIGIN=http://localhost:3100`, a loopback `CONTROL_HOST` and
  `NODE_ENV` not `production`). The control plane **fails to start** if any of these does not hold. Then create the account once:
  `npm -w apps/control-plane run admin -- dev-owner <email> "<display name>"` (idempotent; the account is an active owner with
  no password, passkey or authenticator, and the command refuses an email other than `ADMIN_DEV_LOGIN_EMAIL`).
- This app: set `NUXT_PUBLIC_DEV_LOGIN=true` next to `NUXT_ADMIN_ORIGIN=http://localhost:3100`, build it (`npm -w apps/vendor-admin run build`)
  and bind it to loopback: `HOST=127.0.0.1 PORT=3100 node .output/server/index.mjs`. The BFF routes `/api/auth/dev-login` and
  `/api/auth/dev-step-up` answer 404 unless the origin is a loopback `http:` origin **and** the socket peer is loopback (`127.0.0.1`,
  `::1`; `X-Forwarded-For` is never read), so a forged `Origin` from the network opens nothing. They do not read `NODE_ENV`, because
  the BFF works only from the production build, which always runs with `NODE_ENV=production`; the control plane gate above is the binding one.
- Both calls are audited with the reason `dev-login`, and `dev-step-up` only works for the `ADMIN_DEV_LOGIN_EMAIL` account.

Checks: `npm -w apps/vendor-admin run lint`, `npm -w apps/vendor-admin run test`, `npm -w apps/vendor-admin run build`.
Production image: `docker build -f apps/vendor-admin/Dockerfile -t liwan-vendor-admin .` (port 3100).

## Live proof against the real control plane

`apps/vendor-admin/e2e/live-control.spec.ts` (config `playwright.live.config.ts`) signs in, enrolls and manages the team
against the real control plane with real WebAuthn verification (a virtual authenticator) instead of the mock service. It
needs the whole stack, so it is not part of `npm run e2e`, `npm test` or CI. One command starts and stops everything,
prints a pass/fail table and exits non-zero on any failure:

```sh
PATH=/opt/homebrew/bin:$PATH node tools/vendor_admin_local_check.mjs
```

It creates the scratch database `liwan_control_scratch_p3live` on the local Postgres (127.0.0.1:5432), runs the control
plane on `127.0.0.1:4711` and this app's production build on `localhost:3103` with per-run random keys (never printed),
writes screenshots to `.superpowers/wave4-live-shots/`, and drops the database on exit. It refuses to run against any
database not named `liwan_control_scratch_*`.

### Live proof of the shared backup and restore flow (not run yet)

The Backups section of a shared workspace (`docs/superpowers/specs/2026-11-22-shared-backup-restore-console-design.md`)
needs a real shared stack, which `tools/vendor_admin_local_check.mjs` does not start: its control plane has no shared
runtime, no worker and no Odoo. The unit and integration tests cover the routes, the proxy and the panel; the steps below
are the live proof and **have not been executed**. Use a disposable stack only (`docs/verification/shared-restore-acceptance.md`
describes the bring-up and its scratch boundaries).

1. Bring up a shared stack with the shared worker, the control plane with `LIWAN_TENANCY_MODE=shared` and
   `LIWAN_SHARED_RUNTIME_CONFIG` set, and this app pointed at it. Sign in as an account holding the `operations` role (and
   `owner` for the publish step) with a passkey. Create two workspaces on the stack, A and B, with operations enabled.
2. Open A, Operations tab. Expect the Backups section, empty, with the reason field. Check that the page response of
   `GET /v1/shared/tenants/<A>/backups` holds only ids, times, display names and states (no path, digest or database name).
3. Start a backup. Expect the inline confirmation to say the backup is taken while the service keeps running; confirm, pass the passkey check, and land on the
   operation page. While it runs, open B's login: it must stay reachable throughout (this proves the stated no-outage). The list then shows the backup with who started it.
4. With a job left in `needs_intervention` for A (stop the worker mid-capture on a disposable stack), expect the start to be
   refused with the blocking operation linked, and a direct POST to answer 409 `shared_reconciliation_required`.
5. Restore the backup with a reason. Both `POST .../restore-approvals` and `POST .../jobs` require a fresh passkey step-up
   (valid for the 5-minute `STEP_UP_MS` session window, so a single fresh confirmation covers both calls within that window; a
   second prompt appears only if the window expires between them). Expect the operation page of the restore job, and
   `SELECT approved_by FROM shared_restore_approvals` to name the operator's `account:<id>`. Cancel the passkey prompt once:
   expect the "cancelled" text and no request sent afterwards.
6. After an approval whose job call failed (for example a job of A went to `needs_intervention` between the two calls), expect a "Resume restore" action
   on the row that sends only the job call, and a new action once the hour has passed.
7. Publish the restored copy from the operation page and open `r<approval>.restore.<suffix>`; confirm that A's live data
   is unchanged and that B was not touched.
8. Check the audit feed: `shared_job.queued`, `shared_odoo_restore.approved` and the publication event, each with the
   operator's name and reason.
