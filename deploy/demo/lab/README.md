# Isolated synthetic demo laboratory

This entry point rehearses the existing disposable demo HTTP handler and lifecycle worker against one private scratch PostgreSQL database. It is an operator laboratory, with no customer route, settings, browser channel interface, production configuration, external provider or Odoo access. Email, SMS, CRM and host effects are synthetic. It proves lifecycle integration only; it does not prove a real Odoo clone, provider delivery, public website journey or production readiness.

The coordinator owns provisioning, database schema, container isolation and authorization. This folder does not provision, migrate, drop a PostgreSQL database, read a control-plane configuration file or connect to another application. Its only application tables must be the ten named in `guards.ts`.

Build from the selected lane with its installed dependencies:

```sh
node deploy/demo/lab/build.mjs
node --import tsx --test deploy/demo/lab/guards.test.ts
node --test deploy/demo/lab/build.test.mjs
node node_modules/typescript/bin/tsc --noEmit --strict --target ES2022 --module NodeNext --moduleResolution NodeNext --skipLibCheck --esModuleInterop deploy/demo/lab/runtime.ts deploy/demo/lab/guards.ts deploy/demo/lab/simulated-effects.ts deploy/demo/lab/restricted-adapters.ts
```

Use the repository Node version for development. The bundled runtime targets Node 22 or newer. Transfer only `dist/runtime.mjs` and the separately prepared synthetic schema (including schema 116’s `demo_crm_readiness` table and its runtime grants) to the lab; retain `dist/provenance.json` and `dist/bundle-inputs.json` as local evidence. The bundle includes pg and zod; it needs no node_modules or source checkout on the server. Generated files stay ignored.

The private runtime requires exactly:

```text
LAB_DEMO_ENABLED=isolated-ovh-only
DATABASE_URL=postgresql://trial_only:<32-to-128-random-lowercase-hex-characters>@db:5432/liwan_control_scratch_ovh_only
```

Generate the database password in the isolated lab and deliver it privately; never put it in source, command output or reports. The role must have no superuser, role creation, database creation, replication, RLS bypass or role membership privileges. The runtime verifies both connected identities and the closed table list before starting. Normal `CONTROL_*`, `LIWAN_*`, `PG*`, mail and provider environment settings are refused. No alternative hostname, database, role, port, URL query or URL fragment is accepted.

Run `node /lab/runtime.mjs` as non-root with a read-only root filesystem, private writable `/tmp` tmpfs, no Docker socket, no host application mounts, no published port and an internal network containing only this runtime and scratch `db`. It listens at private port 8080. The coordinator must verify the container's isolation; this source file alone cannot prove it. A PostgreSQL advisory lock allows only one runtime. All host simulation files live below a freshly generated `/tmp/liwan-demo-lab-*` directory. Do not mount that directory into another application.

From inside the isolated runtime container, use Node's built-in HTTP client (the lab disables fetch):

```sh
node --input-type=module -e 'import http from "node:http";const q=http.request("http://127.0.0.1:8080/lab/trial",{method:"POST",headers:{"content-type":"application/json"}},r=>{r.pipe(process.stdout)});q.end("{}");'
```

`POST /lab/trial` accepts only `{}` or `{"hold":true}`. Every request generates its own `@company.example.test` visitor and reserved synthetic address/mobile. At boot, before each exercise and on periodic worker passes it runs the production CRM pair verifier against the injected synthetic intake identities, storing the same expiring worker proof. It calls the actual signed `start`, email/SMS verification, status, single-use redeem (including replay refusal), explicit quote and delivery code. The response contains only fixed outcomes and aggregate counts; codes, credentials, session identifiers and handoff URLs never leave the process. Requests with browser Origin/Cookie headers are refused. There is no CORS or reusable channel mock.

A normal run ages only its own generated session by 25 hours, then uses the actual scheduler to expire, unpublish, drop the simulated host and purge visitor fields. A held run keeps the real 24-hour expiry unchanged; the worker checks every five seconds and its normal maintenance sweep runs at the production one-minute cadence. Inspect `GET /health` for aggregate session states, `cleanup` and `purged_visitors`. After natural expiry, `active` decreases and `dropped`, `cleanup` and `purged_visitors` increase. No public cleanup or arbitrary aging endpoint exists.

The laboratory allows at most ten visitors for the lifetime of its scratch database, one in-flight mutation, and one held active visitor. It caps body size, headers, connections and query time. Registration/quote/channel counters are process-local; session and purge counts are read from PostgreSQL. Restarting the process loses synthetic host files and counters, so a held natural-expiry observation requires continuous runtime uptime. A rehearsal or worker failure closes further mutations and returns 503. Failures expose fixed codes only.

The bundle uses ordinary static imports and tree shaking. Its build applies explicit lab adapters to the default remote effect constructor (which throws) and vendor alert kind (which has no consumer). No production source is rewritten or extracted. Only the injected simulated effects can run. A contributing-source allowlist, required-real-demo-module checks, package allowlist and builtin-only external allowlist reject drift and reject `child_process`. The broad shared modules contribute only their reachable helper/schema code; payment, administration and remote effect flows do not enter the bundle. Provenance hashes cover every contributing source and the final bundle.

Acceptance for this package requires: fresh focused tests, source/provenance verification, opt-in/destination refusals, a closed-loop synthetic run inside the isolated container, and a held run observed through worker expiry separately. Passing local guard/build tests does not establish those container or 24-hour observations.
