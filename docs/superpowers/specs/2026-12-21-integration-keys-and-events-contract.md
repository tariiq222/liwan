# Integration keys and signed events: the shared contracts

Status: approved contract (part 0.1 of the runs-on-itself plan), 2026-12-21

Plan: `docs/superpowers/plans/2026-12-21-liwan-runs-on-itself.md`, section 4 ("Shared contracts"). This document fixes
every row of that section. Where a row's zod belongs to a later part, this document fixes the shape and that part
writes the zod to match it.

Zod written by part 0.1: `packages/contracts/src/integrations/events.ts` and `packages/contracts/src/integrations/keys.ts`,
re-exported from `packages/contracts/src/integrations/index.ts`. Fixtures: `packages/contracts/fixtures/events/`.

## 1. Decisions

| Id | Decision | Source |
| --- | --- | --- |
| F | Machine calls use a dedicated auth method `integration_key` with its own identity and ACLs and no `sudo()`, under the namespace `/api/v1/integration/*`. Every refusal is the same 404 | Owner decision, 2026-12-21 |
| G | The website form posts from the browser directly to the CRM intake with a publishable key, an origin allowlist, and a human check. Amended 2027-01-01: the key belongs to a website record, which owns the human check (section 8, "Website keys") | Owner decision, 2026-12-21, amended 2027-01-01 |

The details below (formats, windows, numbers, shapes) are the coordinator's choices for part 0.1 and are the contract.

## 2. Owners

| Contract | Zod and fixtures | Implementation |
| --- | --- | --- |
| Event envelope, signature, delivery, endpoints, delivery log | 0.1 (`integrations/events.ts`) | P1b in `liwan_integrations_sa`; receivers C0 |
| Integration keys and scopes | 0.1 (`integrations/keys.ts`) | P1a in `liwan_integrations_sa` |
| Machine auth `integration_key` | this document | P1a; AGENTS.md text by 0.2 |
| Event catalogue v1 | 0.1 (`EventV1Schema`, fixtures) | emitters P3b, P4c; receivers C2 |
| `SubscriptionSnapshot`, write-back, pull | P3a (`packages/contracts/src/subscriptions/**`) | P3a, P3b |
| Request to the team | P6a (`packages/contracts/src/helpdesk/**`) | P6a, P6c |
| Lead intake | P5, then DG3 (`packages/contracts/src/crm/**`) | P5, DG3 |
| Statement and buy link | the P7 chain (`packages/contracts/src/payments/**`) | P7c, P7f |
| Platform API | C3 (`packages/commercial-contracts/src/platform/**`) | C3 |
| Paid invoices pull | `integrations/paidInvoices.ts` | `liwan_finance`; read by the control plane's billing-source adapter |

## 3. Event envelope

Every event is one JSON object with exactly these keys, and no other:

| Key | Type | Rule |
| --- | --- | --- |
| `id` | string | UUID version 4, lowercase. The idempotency key of the event. A redelivery carries the same `id` |
| `type` | string | Matches `^[a-z][a-z_]*(\.[a-z][a-z_]*){1,3}$` |
| `version` | literal `1` | The envelope and catalogue version |
| `sequence` | integer, at least 1 | Strictly increasing per company (the company of the endpoints that receive it) across all event types, so a company-scoped endpoint sees no false gaps. An ordering hint and a gap detector only; it is never the ordering rule of a subscription, which is the snapshot `revision` |
| `occurred_at` | string | ISO-8601 UTC ending in `Z` |
| `data` | object | The shape of the event type (section 6) |

Applications register their event types in the registry of `liwan_integrations_sa`, the same way they register uses
and providers today. An event type that is not registered cannot be emitted or subscribed to.

## 4. Signature and receiver rules

### Sending

- `POST` to the endpoint URL, under the address rules of section 5 ("Endpoint URL and address rules").
- `Content-Type: application/json`. The body is the envelope JSON as UTF-8 bytes.
- Header `Liwan-Signature: t=<unix seconds>,v1=<hex>`, where `<hex>` is the lowercase hex of HMAC-SHA256 whose key
  is the UTF-8 bytes of the whole secret string, `whsec_` prefix included, over the bytes of `t`, then `.`, then the
  exact raw body bytes as sent.
- A fresh `t` is computed for every attempt, manual redeliver included.
- During a secret rotation the sender may send two `v1` entries, the new secret first.

Header grammar: comma-separated `key=value` parts. Whitespace around each part, and around the key and the value
of a part, is trimmed. Exactly one `t`, matching `^(0|[1-9][0-9]*)$` (decimal, no sign, no leading zero); one or two
`v1`; unknown keys are ignored. A part without a key before `=` and anything else is a malformed header. The pure parser is `parseSignatureHeader` in
`integrations/events.ts`; the constants are `SIGNATURE_HEADER`, `SIGNATURE_TOLERANCE_SECONDS` (300) and
`DELIVERY_RETRY_WINDOW_HOURS` (24).

### Receiving

A receiver (C0 and any customer's own receiver) applies these rules in this order:

1. Read the raw body bytes. Verify before parsing JSON and before any side effect.
2. Refuse when the header is missing or malformed, or when `|now - t| > 300` seconds (the tolerance applies in both
   directions).
3. Compute the expected digest over the raw bytes. Compare it with each `v1` in constant time: decode the hex and
   compare bytes of equal length. A `v1` that is not 64 lowercase hex characters fails that comparison without
   throwing. Accept when any `v1` matches.
4. A refusal of steps 2 and 3 is `401` with no body detail.
5. Deduplicate by envelope `id`. A receiver keeps seen ids for at least 31 days (longer than the 30 days in which
   the sender can redeliver an event). A replay of a `handled` id is a no-op answered `2xx`. Only `handled` ids
   short-circuit a delivery: an id recorded as `rejected` or `ignored` is processed again when it is delivered
   again (for example after the receiver learned the type or fixed its schema).
6. An unknown `type` is answered `2xx` and the id is recorded as `ignored`.
7. A validly signed body that is not JSON, or a known type whose `data` fails its schema, is answered `2xx`, the id
   is recorded as `rejected`, and the receiver raises its own alert. This causes no retry storm and no endpoint
   disable on the sender's side.
8. Otherwise the handler runs. The receiver records the id as `handled` in the same transaction as the handler's side
   effect. A handler failure answers `5xx` and records nothing, so the sender retries.

Every receiver handler with a side effect is also idempotent on the event's business key, so a redelivery under a
different attempt, or a second event about the same fact, changes nothing twice:

| Type | Business key |
| --- | --- |
| `subscription.*` | `data.id` and `data.revision`: an older or equal revision is ignored |
| `finance.invoice.paid` | `data.invoice_id` |

## 5. Delivery, endpoints and the delivery log

### Attempts and retries

- An attempt is delivered when the endpoint answers `2xx` within 10 seconds. Anything else is a failed attempt:
  a non-`2xx` status, a timeout, a TLS or network error, a redirect, a refused address.
- After a failed first attempt the retries follow these delays, each measured from the previous attempt:
  1 minute, 5 minutes, 30 minutes, 2 hours, 6 hours, 12 hours. Each of these delays is lengthened by a random
  0 to 10 percent. One last attempt runs at 24 hours after the first attempt, without jitter. No automatic attempt
  runs after that.
- Delivery order between events is not guaranteed.

### Endpoint URL and address rules

- The URL is `https` only. The TLS certificate is verified. Redirects are not followed.
- The host must not resolve to a loopback, private (RFC 1918, `fc00::/7`), link-local (`169.254.0.0/16`,
  `fe80::/10`), carrier-grade NAT (`100.64.0.0/10`), multicast, unspecified or cloud metadata address, for IPv4 and
  IPv6 alike.
- The rule is checked at create, on every update of the URL, and on every attempt after DNS resolution. The
  connection goes to the address that was checked, so DNS rebinding cannot move it to another one.
- A create or update that breaks the rule is 422 `invalid`, `field: "url"`. An attempt that breaks it fails with the
  error class `blocked_address`.

### Endpoint

Read shape `IntegrationEndpointSchema`:

| Key | Type | Rule |
| --- | --- | --- |
| `id` | integer | |
| `company_id` | integer | fixed at create to the creator's current company; the endpoint receives only that company's events |
| `name` | string | non-empty |
| `url` | string | `https` URL under the address rules above |
| `event_types` | string[] | at least one registered type |
| `active` | boolean | computed: true exactly when `state` is `active`; never stored apart |
| `state` | `active`, `disabled_failing`, `disabled` | `disabled_failing` is set by the sender, `disabled` by an operator |
| `consecutive_failures` | integer | failed attempts since the last delivered one, any event; reset to 0 by a delivery |
| `last_success_at` | UTC timestamp or null | |
| `disabled_at` | UTC timestamp or null | |

- The secret is `whsec_` followed by 32 random bytes in base64url (43 characters). It is shown once, in the answer of
  create and of secret rotation (`IntegrationEndpointWithSecretSchema`: `{ endpoint, secret }`), and never in a read.
  The sender keeps it encrypted at rest the way `liwan_integrations_sa` keeps provider secrets today.
- Automatic disable: when an event's last automatic attempt (at 24 hours) fails and the endpoint had no delivered
  attempt in those 24 hours, the endpoint moves to `disabled_failing` and `disabled_at` is set. A bell notice goes to
  the users holding `integrations.manage`. A non-active endpoint gets no new attempt.
- Re-enable (`active: true` in the update body) sets `active`, resets `consecutive_failures` and replays nothing.
  The operator redelivers what is needed from the log. `active: false` sets `disabled`.

### Delivery log

One row per attempt (`IntegrationDeliverySchema`):

| Key | Type | Rule |
| --- | --- | --- |
| `id` | integer | |
| `event_id` | string | the envelope `id` |
| `endpoint_id` | integer | |
| `event_type` | string | |
| `attempt` | integer, at least 1 | 1-based count of attempts of this event to this endpoint, manual ones included |
| `manual` | boolean | |
| `attempted_at` | UTC timestamp | |
| `status` | `delivered`, `failed` | |
| `http_status` | integer or null | null when no HTTP answer came |
| `duration_ms` | integer | |
| `error` | string or null | a fixed class only: `http_<status>`, `timeout`, `tls`, `connect`, `dns`, `blocked_address`. Never response-body bytes, the secret, the signature or the request body |
| `next_attempt_at` | UTC timestamp or null | the next automatic attempt, null when none remains |

Events and log rows are kept 30 days. Manual redeliver creates a new row with `manual: true` and the same
`event_id`, signed with a fresh `t`. It is allowed for an event in the log within those 30 days, also after the
24-hour retry window. On an endpoint that is not `active` it is refused with 422 `invalid`.

After a customer erasure the personal values in a stored event body may be redacted. The event keeps its `id` and
`sequence`, and a later attempt or redelivery sends the redacted body. A receiver that already handled the id ignores it.

### Settings routes (session, P1a and P1b)

Session routes of the settings page (`auth='user'`, `type='json2'`, feature `integrations.enabled`). Reads need
`integrations.read`, the delivery log needs `integrations.log.read`, every write needs `integrations.manage`.

| Route | Answer |
| --- | --- |
| `GET /api/v1/integrations/endpoints` | `IntegrationEndpointListSchema` |
| `POST /api/v1/integrations/endpoints` (`IntegrationEndpointCreateSchema`) | 201 `IntegrationEndpointWithSecretSchema` |
| `PATCH /api/v1/integrations/endpoints/{id}` (`IntegrationEndpointUpdateSchema`) | `IntegrationEndpointSchema` |
| `POST /api/v1/integrations/endpoints/{id}/rotate` | `IntegrationEndpointWithSecretSchema` |
| `DELETE /api/v1/integrations/endpoints/{id}` | 204 |
| `GET /api/v1/integrations/deliveries?endpoint_id=&event_id=&status=&limit=&offset=` | `IntegrationDeliveryListSchema`, newest first |
| `POST /api/v1/integrations/deliveries/{id}/redeliver` | 201 the new `IntegrationDeliverySchema` row |
| `GET /api/v1/integrations/keys` | `IntegrationKeyListSchema` |
| `POST /api/v1/integrations/keys` (`IntegrationKeyCreateSchema`) | 201 `IntegrationKeyWithValueSchema` |
| `PATCH /api/v1/integrations/keys/{id}` (`IntegrationKeyUpdateSchema`) | `IntegrationKeySchema` |
| `POST /api/v1/integrations/keys/{id}/rotate` | `IntegrationKeyWithValueSchema` |
| `DELETE /api/v1/integrations/keys/{id}` | 204 |

The `keys` routes serve secret keys only; a website key's id answers like an unknown one (section 8, "Website keys").

Endpoint secret rotation keeps the previous secret valid for signing a second `v1` for 24 hours, so receivers can
switch without a refused delivery; after that only the new secret signs. A rotation inside a running 24-hour overlap
drops the oldest secret at once, so an endpoint never has more than two secrets.

Endpoints and keys are company-scoped: a session lists and changes only the records of its current company.

## 6. Event catalogue v1

Field names are snake_case. The zod is `EventV1Schema`, discriminated on `type`, with `EventTypeV1Schema` listing the
types. One fixture per type is in `packages/contracts/fixtures/events/`.

| Type | Emitter | `data` |
| --- | --- | --- |
| `subscription.created` | `liwan_subscriptions` (P3b) | the full `SubscriptionSnapshot` (section 7) |
| `subscription.updated` | `liwan_subscriptions` (P3b) | the full `SubscriptionSnapshot` |
| `subscription.ended` | `liwan_subscriptions` (P3b) | the full `SubscriptionSnapshot` |
| `finance.invoice.paid` | `liwan_finance` (P4c), for every customer invoice that becomes paid, once. One settled by a customer cheque is announced only when the cheque is collected; a bounce announces nothing. Quantities are net of the invoice's posted credit notes at the moment of the event, and a fully credited line is absent, so `lines` may be empty. A credit note posted after the event sends no second event and no correction | `{ invoice_id: int, customer_external_ref: string or null, lines: [{ product_code: string or null, quantity: number > 0 }] }` |

- `customer_external_ref` is the customer's `res.partner.ref`; `product_code` is `product.product.default_code`
  (part P2). A line without a product code carries `null`.
- In the integrations zod, `data` of the three subscription events is checked only as an object with `id` (int) and
  `revision` (int, at least 1), other keys passed through. P3a tightens it to `SubscriptionSnapshotSchema`. The test
  `packages/contracts/src/integrations/__tests__/events.test.ts` checks that the subscription fixtures carry exactly
  the keys of section 7, so P3a's strict schema parses them.
- The pull of section 17 serves the same `data` as `finance.invoice.paid`, so a lost event is repaired.

## 7. `SubscriptionSnapshot`

Owned by P3a in `packages/contracts/src/subscriptions/**`. Dates are `YYYY-MM-DD`; timestamps are ISO-8601 UTC with
`Z`. Every key is always present, except `options` on a line for which no modules have been chosen, `limits` on a line that overrides none and the snapshot's `workspace_slug`,
absent when no address was chosen; "or null" means present with `null`, never absent.

| Key | Type |
| --- | --- |
| `id` | integer |
| `revision` | integer, at least 1, strictly increasing per subscription; bumped on every change. The ordering rule for receivers: an older or equal revision is ignored |
| `external_ref` | string or null |
| `customer` | `{ id: integer, external_ref: string or null }` |
| `company_profile` | `{ name: string, legal_name, tax_number, commercial_registration, address, phone, email, logo_url }`; every member except `name` is string or null, except `address`. `logo_url` is null when the customer has no PNG or JPEG image, else exactly the logo route of section 10 for this subscription under the instance's public base URL, with no query |
| `company_profile.address` | object or null: `{ street, city, postal_code, country_code }`, each string or null; `country_code` is ISO 3166-1 alpha-2 |
| `admin` | `{ name: string, login: string }`; a login set since the address was added is an email of at most 100 characters |
| `workspace_slug` | string; the workspace address the seller chose: 3 to 30 of `a-z`, `0-9` and single hyphens between them, not digits alone. The key is absent when none was chosen (the control plane generates one), and null only in an event redacted after an erasure. The control plane answers a reserved or taken name with a delivery reason (`workspace_slug_unavailable`, `workspace_slug_invalid`) and holds the founding until it changes. A change after the workspace is reserved is not applied: the team is told |
| `lines` | `[{ product_code: string, quantity: integer >= 1, free_until: date or null }]`; `free_until` is always present, null when the line has no trial |
| `lines[].options` | `[string]`, optional: feature keys of the line's application, the full choice of its modules; `[]` means the base alone. A line without the key is the whole application, modules added later included. Once a line carries the key it always carries it: Liwan refuses to clear a choice, and a receiver holds a delivered choice whose key disappears, never widening it. The subscription's `revision` must rise when the key first appears. The sender emits the keys in a stable order, because a receiver compares the stored snapshot of a revision in order |
| `lines[].limits` | `{ <limit key>: integer 0..1000000000 }`, optional: the line's own numbers for limits of its application; `0` means none allowed. At most 50 entries; a key is a dotted feature key of at most 64 characters. The key is absent when the line overrides none. The subscription's `revision` rises on every change of it |
| `cycle` | `monthly`, `quarterly`, `yearly` |
| `status` | `founding`, `active`, `suspended`, `ended` |
| `founding_ends_on` | date or null |
| `renewal_date` | date or null |
| `covered_until` | date or null |
| `delivery_state` | `pending`, `delivered`, `failed` |
| `customer_portal_url` | string or null; when present, an `https` URL that carries the customer's portal token (risk in plan section 11). Null means there is no portal yet |
| `updated_at` | UTC timestamp |

## 8. Integration keys

### Value and storage

- Two kinds: `secret` (server to server) and `publishable` (browser). A publishable key is always the key of one
  website ("Website keys" below); the `/keys` routes and `IntegrationKey*Schema` cover secret keys only.
- The value is `liwan_sk_` or `liwan_pk_` followed by 32 random bytes in base64url (43 characters).
- The full value is shown once, in the answer of create and of rotate (`IntegrationKeyWithValueSchema`:
  `{ key, value }`). The server stores only the SHA-256 of the full value. `prefix` is the first 12 characters after
  the kind prefix and is what lists show.
- Rotation replaces the value at once. The old value stops immediately; there is no overlap.
- A key can be disabled (`active: false`) and deleted.

### Read shape

`IntegrationKeySchema`: `{ id, company_id, name, prefix, scopes[], bound_record, customer,
rate_limit_per_minute, active, created_at, last_used_at, rotated_at }`.

| Key | Rule |
| --- | --- |
| `company_id` | fixed at create to the creator's current company; never part of a create or update body |
| `scopes` | at least one scope of the v1 list below |
| `bound_record` | null or `{ model: string, id: integer }`, a record of the key's company |
| `customer` | null or `{ id: integer, name: string or null }`: the customer (`res.partner`) whose tickets the key creates: an active registered customer of the key's company, or one shared by the companies. A key whose customer is archived, moved to another company or no longer registered is refused like an unknown key. `name` is given to a holder of `integrations.manage` whose own access reads that customer, and is null for anyone else, a holder of `integrations.read` only included. Set by `customer_id` at create: required for a key holding `helpdesk.tickets.create` and refused on any other key |
| `rate_limit_per_minute` | integer 1 to 600, default 60 |
| `last_used_at` | null until first use; computed from the key's usage rows (below), at most once a minute |
| `rotated_at` | null until the first rotation |

Create body `IntegrationKeyCreateSchema`: `{ name, scopes, bound_record (default null), customer_id (default
null), rate_limit_per_minute (default 60) }`. Company, kind, scopes, binding and customer are fixed at create; the
update body `IntegrationKeyUpdateSchema` changes `name`, `rate_limit_per_minute` and `active`.

### Scopes v1

| Scope | Route | Browser-safe |
| --- | --- | --- |
| `crm.leads.create` | `POST /api/v1/integration/crm/leads` | yes |
| `helpdesk.tickets.create` | `POST /api/v1/integration/helpdesk/tickets` | no |
| `subscriptions.read` | `GET /api/v1/integration/subscriptions`, `GET /api/v1/integration/subscriptions/{id}/logo` | no |
| `subscriptions.delivery.write` | `PUT /api/v1/integration/subscriptions/{id}/delivery` | no |
| `subscriptions.founding.execute` | `POST /api/v1/integration/subscriptions/{id}/founding-execution` | no |
| `subscriptions.usage.write` | `PUT /api/v1/integration/subscriptions/{id}/usage` | no |
| `crm.leads.reference.write` | `PUT /api/v1/integration/crm/leads/{id}/reference` | no |
| `finance.paid_invoices.read` | `GET /api/v1/integration/finance/paid-invoices` | no |

The owning applications register their scopes through the registry of
`liwan_integrations_sa`; the zod enum is the v1 list.

### Rules on kind and binding

Checked by the zod (create and read) and again by the server:

- A publishable key is bound to a website, stores no scopes of its own, has `allowed_origins`, and names no customer.
- A secret key has no allowed origins and is never bound to a website.
- A key holding `helpdesk.tickets.create` names a customer, and a key without that scope names none.

Checked by the server on create (422 `invalid`):

- A `bound_record` outside the creator's current company is refused, and so is one that is not among the binding options
  of every scope of the key that needs a bound record.
- For `helpdesk.tickets.create`, `customer_id` is an active customer of the customers service, of the creator's current
  company or shared by the companies: exactly the customers `customer-options` lists. Any other id is refused.

`GET /api/v1/integrations/key-scopes/{scope}/customer-options?q=` lists the customers a key of a scope that needs one
may name (at most 50; `total` counts every match). A scope that needs no customer answers 404. Decision, recorded as is:
a holder of `integrations.manage` may search customers here without any customers capability, because naming the customer
is part of making the key. It returns the `id` and the `name` of a customer and no other field, and opens nothing else
of the customers service. A holder of `integrations.read` only is refused (403).

- A secret key that holds `crm.leads.create` is bound to one CRM intake record in `server` mode
  (`crm.lead.intake`); the zod accepts any non-empty model string.
- A key that holds `crm.leads.reference.write` is a secret key bound to one CRM intake record in `server` mode; it writes
  only on a lead that intake created or matched.
- A key that holds `helpdesk.tickets.create` is bound to one helpdesk intake record (model name P6a's).
- A key cannot hold scopes that need two different bindings.
- `subscriptions.*` and `finance.paid_invoices.read` keys are unbound (`bound_record: null`); their record checks are the
  company's records.

### Website keys (owner decision 2027-01-01)

Design: `2027-01-01-site-connection-foundation-design.md`. This subsection records what it changes here.

- A website record (`liwan.integration.site`, per company) is the binding of every publishable key, and has exactly
  one. It is created, edited, rotated and deleted only through `/api/v1/integrations/sites*`
  (`packages/contracts/src/integrations/sites.ts`).
- The exception to "scopes fixed at create", for site keys only: a site key stores no scopes. It holds a scope while
  a component of its site that lists the scope is switched on, so components change without changing the key value.
  Company, kind and binding stay fixed at create, and secret keys keep every rule above.
- The site owns the human-check connection and the per-visitor write limit. `allowed_origins` (1 to 20 exact origins
  `https://host[:port]`, lowercase host, no path, no trailing slash, no wildcard) and `rate_limit_per_minute` stay on
  the key.
- Sites and site keys need the feature `integrations.sites`.

### Who writes keys

The session settings routes (section 5, and the website routes for site keys) are the only writers of keys. The technical user of section 9 has read-only
access to the key model (no create, write or unlink), and no `/api/v1/integration/*` route serializes key rows.
Usage lives in separate usage models, on which the technical user has read access only (no create, write or unlink). The
counters and the last use are written in SQL on a cursor of their own, never through the ORM
(`liwan_integrations_sa/models/integration_key_usage.py`):

- one usage row per key holds `last_used_at`, written at most once a minute; the key read shape takes
  `last_used_at` from it;
- rate counters are one bucket row per key, budget (`requests`, `reads`) and minute, and for publishable keys also
  one per key, budget, client IP and minute; a request increments its bucket, it never adds a row per request;
- a cron, running as the cron's own user, deletes buckets older than 24 hours.

This is what lets the auth method work with no `sudo()`.

### Rate limit

A secret key is counted per minute on every authenticated request. A website key has a write budget and a read budget,
and reads never spend the writes:

| | Per visitor a minute | Per key a minute | Visitor rows a minute |
| --- | --- | --- | --- |
| Write | the site's setting, 1 to 60, default 5 | the key's setting, 1 to 600, default 60 | 50 |
| Read | 120 | 600 | 200 |

Visitors past the row maximum share one count with the key's limit. The auth method counts and judges a read. For a
write it only counts the visitor, and the route's `site_write_guard` then judges the visitor, runs the human check and
charges the key, so a failed check spends nothing of the key's. Above a limit the answer is 429 `rate_limited`
(`ApiErrorSchema` body) with a `Retry-After` header in whole seconds.

## 9. Machine auth: `integration_key` (decision F)

- The caller sends `Authorization: Bearer <key value>`, for both kinds. The scheme name is matched without regard
  to case and is followed by exactly one space; the hashed value is the token after it. A missing header or another
  scheme is the single refusal below.
- The AGENTS.md exception that part 0.2 writes covers both flows: server-to-server calls with secret keys, and the
  browser publishable-key flow, where a browser sends a bearer token and no cookie. AGENTS.md otherwise says browser
  traffic uses the session cookie, so the exception must name this flow explicitly.
- Routes live under `/api/v1/integration/*` with `auth='integration_key'`, `save_session=False`, and no cookie is
  read or set. Each is listed in `tools/route_gate_allowlist.json` with its reason, by the orchestrator in the branch
  of the part that adds it.
- The request runs as one dedicated technical user per database, owned by `liwan_integrations_sa`, with no password
  and no sign-in. Its groups give exactly the ACLs the v1 scopes need, contributed by each owning application from
  its own addon. The route checks the key's scope, bound record and customer on every call. No `sudo()` anywhere on
  this path. Precedent: `liwan_inbox/models/ir_http.py:12`.
- Company scope: the auth method runs every request with `allowed_company_ids = [key.company_id]` and that company
  as the current company. Every record check uses it, so a key never reads or writes another company's records.
- Lookup: the server computes the SHA-256 of the token after the scheme (the empty string when the header is missing
  or malformed) and does one indexed lookup by that hash. That lookup is the only lookup before the answer is chosen.

### The single refusal

These all answer the same `404` with the shared `ApiErrorSchema` not-found body (`{ code: "not_found", message }`,
the same message text), the same headers, and no timing branch on which check failed:

- missing or malformed `Authorization` header;
- unknown value, rotated-out value, disabled or deleted key;
- a scope the key does not hold;
- a record outside the key's binding;
- a publishable key whose request has no `Origin` or an `Origin` not in its allowlist, whose site is archived, or
  whose tenant does not include `integrations.sites` or the application's feature;
- the owning application's feature disabled;
- the intake disabled.

Only after a successful authentication:

- `422 invalid` for a bad body, with `field` when one field is at fault. A failed human check is `422 invalid` with
  `field: "human_check"`.
- `429 rate_limited` with `Retry-After`.

### CORS

Only routes that accept publishable keys (v1: `POST /api/v1/integration/crm/leads`) answer CORS, and only for an
allowlisted origin of the key: `Access-Control-Allow-Origin` echoes that origin, `Vary: Origin`, the route's declared
methods, allowed headers `Authorization, Content-Type`, `Access-Control-Expose-Headers: Retry-After`, no credentials.
Because a preflight carries no `Authorization` header, it is answered only for an origin allowlisted on an active
publishable key of an unarchived website with a component of the route's scope switched on, whose features are open.
Any other preflight gets the same 404 as above. Whether a preflight is judged as a read or a write comes from the
route's declared methods, and one CORS route declares only reads or only writes. A read's 200 answer carries
`Cache-Control: private, max-age=60` and `Vary: Origin, Authorization` (a route may forbid caching); refusals and 429s
carry `Cache-Control: no-store`. The real request then runs every check above.

The origin allowlist only constrains browsers. A script can send any `Origin` header, so the allowlist is not an
authentication of the caller; the visitor limit and the required human check of a website's writes are what limit abuse
of a publishable key.

### Logging

Key values, endpoint secrets, the `Authorization` header and the `Liwan-Signature` header values are redacted in
every log line, error message and delivery-log `error`.

## 10. Subscriptions: write-back and pull (zod: P3a)

| Route | Scope | Body or query | Answer |
| --- | --- | --- | --- |
| `PUT /api/v1/integration/subscriptions/{id}/delivery` | `subscriptions.delivery.write` | `{ state: pending or delivered or failed, reason?: string (at most 500), workspace_url?: https URL, reported_at: UTC timestamp }` | 200 `{ applied: true, revision }` or 200 `{ applied: false }` |
| `PUT /api/v1/integration/subscriptions/{id}/usage` | `subscriptions.usage.write` | `{ lines: [{ product_code, used: number >= 0, limit?: number >= 0 }], reported_at: UTC timestamp }` | same |
| `GET /api/v1/integration/subscriptions?updated_since=<UTC timestamp>&after_id=<int, default 0>&limit=<1..200, default 100>` | `subscriptions.read` | | `{ items: SubscriptionSnapshot[], total }` |

- `GET /api/v1/integration/subscriptions/{id}/logo` (scope `subscriptions.read`) answers the logo of the subscription's customer: the
  image itself, written again as `image/png` or `image/jpeg`, scaled down until it is at most 512 KiB, with `nosniff` and
  `no-store`. A customer without a PNG or JPEG image, or with one that cannot be decoded, is the same 404 as every refusal.
- The dedicated secret-key scope `subscriptions.founding.execute` authorizes the founding execution POST.
  Its [request, grant and closure rules](../../../odoo-addons/liwan_subscriptions/README.md#durable-founding-execution-authority-local-190170)
  bind one attempt. Provisional delivery keeps the refund hold. Only exact confirmation before the original
  failure deadline completes delivery. Aborting records the first failure if no clock exists.
- A generic delivery report can receive `{ applied: false, reason: "founding_execution_required" }` for a managed
  execution or `{ applied: false, reason: "delivery_deadline_reached" }` for late delivery. Hold these responses
  for reconciliation without acknowledging them or refreshing their timestamp.
- Both timestamped writes are idempotent; the last write wins by `reported_at`. A `reported_at` older than or equal to the stored
  one is ignored and answered `{ applied: false }`. A `reported_at` more than 300 seconds ahead of the server's clock
  is refused with 422 `invalid`, `field: "reported_at"`.
- Unless an unresolved or closed founding execution bars it, a delivery write on an ended subscription is answered `{ applied: true, revision }` with its current revision and is
  not stored, whatever its `reported_at` (within the 300 seconds); nothing is reopened.
- A delivery write that changes `delivery_state` bumps the snapshot `revision` and emits `subscription.updated`. A
  usage write bumps nothing and emits no event.
- The pull pages by keyset, with no offset: it returns the rows with `(updated_at, id) > (updated_since, after_id)`,
  ordered by `updated_at`, then `id`. `total` counts the matches remaining from this cursor. The client continues with
  the last row's `updated_at` and `id` until a page has fewer than `limit` items. The control plane's reconciliation
  pull (C2) runs it that way.
- Each reconciliation pass starts from the previous pass's last `updated_at` minus 10 minutes, with `after_id=0`.
  Odoo's `write_date` is the transaction start, so a transaction that commits late can land below a cursor already
  passed; the overlap catches it. Rows seen twice are harmless because receivers ignore an older or equal `revision`.

## 11. Request to the team (zod: P6a)

1. Browser to the tenant's own web server (P6c, session route): `{ type: feedback or issue or app_trial or
   subscription_change or subscription_cancel, subject: 1 to 200 characters, body: 1 to 5000 characters,
   application?: string (at most 64), page: string (a path starting with "/", at most 2048) }`.
2. The tenant web server adds `{ user: { name, email, login } }` from its session, never from the browser body, and
   posts the whole to `POST /api/v1/integration/helpdesk/tickets` on the Liwan instance with a secret key holding
   `helpdesk.tickets.create`, bound to one helpdesk intake and carrying that tenant's `customer_id`. Each tenant gets
   its own key, issued by P6a. The web service is shared, so its operator configuration holds one intake URL and key
   per tenant host, keyed by that host; P6c owns that configuration and picks the entry by the request's tenant host.
   C6 may automate the delivery later. A host without an entry hides the entry point (P6c).
3. Answer 201 `{ ticket_number: string, follow_up_url: string (https), next_step: string }`. `next_step` is the text of
   what happens next, in the requester's language, taken from the `Accept-Language` the tenant web server forwards
   (`ar` when absent).

The ticket's customer is the key's `customer_id`; the body names no customer, so a tenant cannot file a ticket for
another one.

## 12. Lead intake (zod: P5, then DG3)

- `POST /api/v1/integration/crm/leads`, scope `crm.leads.create`. A secret key is bound to one `server` intake. A
  website key reaches a `web_form` intake through a lead form of its site (`liwan.crm.site.form`: a name and an intake).
- Body `{ name: string (1 to 200), email?: string (a valid address, at most 254), phone?: string (at most 32),
  company?: string (at most 200), message?: string (at most 5000), page_url?: string (https, at most 2048),
  human_check_token?: string (at most 2048), form?: string }` with at least one of `email` or `phone`. `form` names the
  site's lead form (`^[a-z][a-z0-9_-]{0,31}$`, `default` when omitted). An unknown form, and a secret key that sends
  `form`, are the single 404.
- The lead's source is the intake's configured stock `source_id`, never a body field.
- A publishable key (browser) gets `202 { status: "received" }`: no lead id goes to an anonymous visitor. A secret key
  (server mode) gets `202 { status: "received", lead_id: integer }`.
- Intake settings, per intake record: `{ name, active, mode: server or web_form, source_id, team_id?, user_id?,
  tag_ids[], dedup: email or phone or email_or_phone, business_email_only: boolean, rate_limit_per_minute }`, and
  `allow_sales_requests` (`server` only).
  - `mode: web_form` is reached only through a website's lead form; `mode: server` only by a secret key.
  - The human check and the per-visitor limit belong to the website, not the intake ("Website keys", section 8). The
    client IP is the edge's forwarded address as the platform already trusts it.
  - Dedup matches an open lead (not won, not lost, active) by the lowercased email, the normalized phone, or either.
    A match never overwrites a field that is set: it fills empty fields, appends the submission as a message on the
    lead and adds the intake's tags. The lead keeps every intake that created or matched it.
  - `business_email_only: true` refuses a free-mail address with 422 `invalid`, `field: "email"`. The free-mail list
    moves from `apps/control-plane/src/public-site/free-mail.ts` into `liwan_crm` (P5).
  - A website write verifies `human_check_token` with Cloudflare Turnstile on the server, on the site's connection,
    before the lead is written; a missing or failed token, or a site without a usable connection, is 422 `invalid`,
    `field: "human_check"`. The `hostname` that Turnstile returns must be the host of one of the key's
    `allowed_origins`. The Turnstile site key and secret are an ordinary connection of `liwan_integrations_sa` (secret
    write-only), and the lead form cannot be switched on for a site without one.
  - The intake's `rate_limit_per_minute` applies on top of the key's limit; any limit exceeded answers 429. A website
    request counts against the key and intake limits only after its human check passes.

### Lead reference

One external record attached to a lead, one per lead and `kind`. CRM shows it on the lead and never interprets or
translates `title` and `detail`, which are the caller's display text.

- `PUT /api/v1/integration/crm/leads/{id}/reference`, scope `crm.leads.reference.write`, key bound to one intake record.
  Zod: `CrmLeadReferenceWriteSchema`.
- Body `{ kind: string (1 to 64), id: string (1 to 128, the caller's id of the record), title: string (1 to 200),
  state: pending or active or ended or failed or refused, detail?: string (at most 500, one line), url?: http or https
  URL (at most 2048), expires_at?: UTC timestamp, reported_at: UTC timestamp }`. Unknown keys are refused with 422.
- Answer 200 `{ applied: boolean }`. A write replaces the reference of its `kind`: an optional value left out is
  cleared. A `reported_at` older than or equal to the stored one changes nothing and answers `{ applied: false }`. A
  `reported_at` more than 300 seconds ahead of the server's clock is 422 `invalid`, `field: "reported_at"`.
- The single 404 (section 9) also answers an unknown lead, a lead of another company, and a lead the key's bound intake
  neither created nor matched. A won or lost lead still takes a write.
- The opportunity carries `references`, ordered by `kind`: `{ kind, id, title, state, detail: string or null,
  url: string or null, expires_at: string or null, reported_at }`, times as `YYYY-MM-DDTHH:MM:SSZ`. A user reads a
  reference where they read the lead, and no user writes one. Deleting the lead deletes its references.

## 13. Statement and buy link (zod: the P7 chain)

Fixed here only at the level of plan section 4; P7c and P7f write the shapes.

- Statement portal (P7c): read shapes for the invoices and payments of one customer, reached by a per-customer token.
  The token check is constant-time and rate limited, and a token never reads another customer's rows. The tenant
  subscription page reads it through the portal's public API with the `customer_portal_url` token, when the snapshot
  carries one (null means there is no portal yet).
- Buy link (P7f): `/pay/buy/<link token>` opens an online order for a priced product, with an optional customer
  binding and quantity bounds `{ min, max }`; a link bound to a customer cannot be used for another.

## 14. Platform API (zod: C3)

Control-plane routes `/v1/platform/*`, signed by the Liwan instance's service key, each call carrying
`actor_user_id` (the Liwan user id). Eleven capabilities: `workspaces.read`, `workspaces.suspend`,
`workspaces.deletion.withdraw`, `workspaces.admin_contact.manage`, `operations.manage`, `releases.read`, `backups.read`,
`backups.start` (back up a workspace now), `health.read`, `ai_provider.manage`, `audit.read`. C3 fixes the signing scheme; it does not reuse an event endpoint secret.

## 15. Shape check across the boundary

The control plane never imports `@liwan/contracts`. Both sides test against the plain JSON files in
`packages/contracts/fixtures/events/`: the contracts package parses them with `EventV1Schema` and verifies their
signatures; P1b signs them in its Odoo tests and must produce each file's `signed.header` for its `signed.body` and
`t`; C0 reads them in its receiver tests (signature, tolerance, replay, unknown type) and C2 in its handler
tests. Each file holds the event, the exact raw body, `t`, the header and a test secret (README in that directory).
`tools/contract_fixtures.py` and `packages/contracts/src/fixtures.test.ts` skip `events/`, which is not part of the
recorded Odoo fixtures.

## 16. Coverage of plan section 4

| Section 4 row | Here |
| --- | --- |
| Event envelope | sections 3, 4, 5 |
| Key scopes | section 8 |
| Event catalogue v1 | section 6 and the fixtures |
| `SubscriptionSnapshot` | section 7 |
| Write-back | section 10 |
| Request to the team | section 11 |
| Lead intake | section 12 |
| Statement and buy link | section 13 |
| Machine auth | sections 1 and 9 |
| Shape check across the boundary | section 15 |
| Platform API | section 14 |

## 17. Paid invoices: pull (zod: integrations/paidInvoices.ts)

`GET /api/v1/integration/finance/paid-invoices?updated_since=<UTC timestamp>&after_id=<int, default 0>&limit=<1..200, default 100>`,
scope `finance.paid_invoices.read` (secret key, unbound, not browser-safe), feature `finance.enabled`. Answer
`{ items: [{ announced_at: UTC timestamp, data }], total }`. `data` is exactly the `data` of `finance.invoice.paid`.
`announced_at` has whole seconds, so the cursor round-trips.

- An announcement is written once, in the transaction that announces the invoice, and never changes. The event and the
  pull are serialized from it, so later credit notes, renamed products or a changed customer reference do not alter it.
  It is written also when no endpoint is active or no event is recorded.
- Order `(announced_at, data.invoice_id)`; rows with `(announced_at, invoice_id) > (updated_since, after_id)`. `total`
  counts the matches after the cursor. The client continues from the last row until a page has fewer than `limit` items.
- `announced_at` precedes the commit, so each pass starts 24 hours before the previous pass's last `announced_at`, with
  `after_id=0`. Repeated rows are harmless. The first pass starts at the cutoff below, and no pass starts earlier.
- A client moves its cursor only after a pass in which every item was applied or changed nothing. An item that fails
  leaves the cursor where it was; the other items of the pass are still applied and the failure raises an alert.
- Announcements are kept as long as their invoice, or until the customer's data is erased: an erasure deletes them in the
  same transaction as the customer reference, so a paid event that was lost before the erasure is not repaired by the
  pull afterwards. Invoices announced before the Finance release that stores announcements have none and are never
  returned (an invoice whose cheque had not yet cleared is announced, and stored, when it clears). The pull cannot repair
  a lost event of an invoice without one, so the operator should set the cutoff no earlier than that release on the
  Liwan instance.
- A payment reversed later is not retracted, as with the event.
- Refusals follow section 9; a bad query is 422 `invalid` with `field`.
- Receivers are idempotent on the key `(invoice_id, position)`, where position is the 0-based index in `data.lines`.
  The content of a row is `customer_external_ref`, `product_code` and `quantity`. A row with the same key and other
  content changes nothing and raises an alert.

**Automatic pack credits (owner decision, 2026-12-23).** Paid invoices credit packs automatically only from a cutoff the
operator sets when this is switched on: `LIWAN_BILLING_SOURCE_INVOICES_FROM`, a full UTC timestamp ending in `Z`.

- It is required with the key, and in every process that applies paid invoices: every process that sets
  `LIWAN_BILLING_SOURCE_MAPPING` (control API and shared worker), with the same value. Such a process refuses to start
  without it.
- The event is judged by `occurred_at`, the pull by `announced_at`. An instant equal to the cutoff counts as at or after
  it. An instant before it never credits automatically; those packs stay manual.
- The two instants of one invoice can differ by a moment. A path whose own instant is at or after the cutoff credits,
  and the line key keeps it to one credit.
