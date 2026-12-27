# /api/v1 generated surface

This directory contains a statically generated inventory of `/api/v1` routes
in the LiwanOS Odoo addons. `--check` verifies freshness against source; it does
not validate runtime authorization or deployment.

- `openapi.json` — OpenAPI 3.1 document. **Generated; never edit by hand.**
- `route-capabilities.json` — the route to gate matrix: for every operation its feature keys, its
  capability keys (`requires_capability` or a check the handler makes before returning data) or, for a
  route intentionally without one, the reason from `tools/route_gate_allowlist.json`. **Generated;
  never edit by hand.** Paths use the `openapi.json` syntax.
- `index.html` — Swagger UI viewer for `openapi.json` (loads the UI bundle from
  a CDN, so it needs network the first time).

## Regenerate

```sh
python3 tools/api_surface.py            # regenerate openapi.json and route-capabilities.json
python3 tools/api_surface.py --check    # exit 1 when either committed file is stale
```

A branch that adds or changes a route regenerates both files and commits them with the change; pull-request CI
runs `--check`. The route gate itself is `tools/route_gate_policy.py`, part of `npm test`. See
`docs/parallel-work.md`.

No Odoo runtime is involved: routes are extracted statically (AST over
`odoo-addons/*/controllers/*.py`) and contract schemas are harvested from
`packages/contracts` with Zod v4's native `toJSONSchema`
(`tools/contracts_jsonschema.mjs`, Node >= 24). The output is deterministic;
`--check` is the drift gate for CI.

## What the document contains

- Every route with its real HTTP methods, path parameters (Odoo converters are
  translated, `<int:task_id>` → `{task_id}` integer), and controller identity.
- `x-liwan` per operation: route `type` (`json2`/`http`), `auth`
  (`user`/`public`), `readonly`, whether `api_handler` wraps it, and the
  entitlement keys with their operation. Central Documents and Operations routes use
  `requires_tenant_access` and carry an empty feature-key list. The operation
  specifies whether tenant lifecycle permits a read or write. Capability and
  record checks still apply. Other base routes are covered by
  `liwan_api/tests/test_feature_route_coverage.py`.
- The shared error envelope (`LiwanError`: `{code, message, field?, details?}`), with 403/422 responses on every
  authenticated JSON route, 404 on a route whose path names the record (the parameter it does not find) and on the
  routes `SINGLETON_RECORD_404` in `tools/api_surface.py` declares as addressing the database's one record instead —
  `/api/v1/telephony/settings` `GET` and `PATCH` answer 404 `not_found` when the installed settings row is missing —
  or `RECORD_QUERY_ROUTES` declares as reading a record a query parameter names — `ticket_id` of
  `GET /api/v1/helpdesk/reference`, documented with its parameter —
  and the session cookie security scheme (browser traffic is same-origin). Browser traffic carries no bearer
  token; besides the public namespace and the inbox hooks listed in `tools/route_gate_allowlist.json`, two machine-auth routes are the recorded exceptions: `POST /api/v1/ai/usage/service`
  (`odoo-addons/liwan_ai/controllers/ai.py:107`, `auth='bearer'`, service-to-service calls, declared as
  `bearerAuth` in `docs/api/openapi.json`) and `POST /api/v1/telephony/events`
  (`odoo-addons/liwan_telephony/controllers/telephony_events.py:378`, `auth='telephony_events'`,
  provider callbacks verified by HMAC, no session).
- All contract schemas from `@liwan/contracts` under
  `components/schemas`, harvested live from the Zod sources.
- The routes declared in `PAGED_ROUTES` in `tools/api_surface.py` — today only
  `GET /api/v1/tasks/{task_id}/timeline` — carry the shared `limit` and `offset`
  parameters, their own query parameters (`kind` for the timeline) and a 200
  response bound by `$ref` to their contract schema (`TimelinePageSchema`). A
  declaration whose handler no longer exists stops the generator.

List paging is a separate contract: [pagination.md](pagination.md). The edge
abuse limits are documented in
[deploy/security/edge-rate-limit.md](../../deploy/security/edge-rate-limit.md).

## v1 limitation (known, deliberate)

Per-operation request bodies, and the responses of the routes not declared in
`PAGED_ROUTES`, are not yet bound to named schema components. Where route
ownership can be inferred, each operation carries an `x-liwan.contract_namespace`
hint; the full schema catalog is browsable in the document's Schemas section.
Wiring a route → symbol ref is a curated route-to-contract map, written one
route at a time in `PAGED_ROUTES`; namespace hints and `--check` make current
drift visible.
