# liwan_integrations_sa

Shared service (rank 3, depends on `liwan_api` only) that owns provider connections: which provider accounts a
company has connected, their encrypted secrets, token refresh, test and state, and which application uses which
account. No application is imported; applications register through `liwan.integration.registry`.

## Model

- `liwan.integration.registry` (abstract): providers and uses, composed through `super()`.
  `meta`, `twilio`, `unifonic` and `turnstile` (auth `keys`) and `tiktok` (auth `oauth`) are defined here. An
  application or bridge adds an `external` provider (its owner derives the status in `_liwan_external_status`, no row is stored) and its uses
  (`_liwan_use_definitions`), and extends `_liwan_connection_uses` so a connection that a use holds cannot be deleted.
- `liwan.integration.connection`: one row per connected account of a company, unique on
  `(company_id, provider, external_id)`.
- `liwan.integration.secret`: one `secret_box` ciphertext per name (purpose `liwan_integrations`). Only
  `integrations.manage` and the machine identity of the integration keys (see Turnstile) have an ACL row. A consuming addon grants its own capability groups read access with its own
  ACL rows, and write access too when it refreshes an oauth token. The secret names are readable through
  `connection.secret_names`; a value is never serialized, except the answer of the rotate route, once.

## Python API for applications

```python
Connection._liwan_for_use(use_key)         # connections of the current company to the use's provider, not disabled
connection._liwan_access(use_key)          # {'external_id', 'app_id', **secrets}; checks use, feature, scopes, state
connection._liwan_test()                   # provider probe; writes state, status_message, last_checked
connection._liwan_secret(name)             # one decrypted secret
```

An oauth connection refreshes its access token inside `_liwan_access`. A token still valid is returned as it is.
Otherwise the refresh runs on a cursor of its own: READ COMMITTED, it takes the advisory lock
(`pg_advisory_xact_lock`; a concurrent caller waits, then reads the committed token and does not call the provider),
calls the provider with no row lock held, and stores the new grant on that same cursor under a waiting
`FOR NO KEY UPDATE` row lock (a row that references the connection does not block it). The advisory lock and the row
lock each wait at most `ROW_LOCK_TIMEOUT` (30 s, longer than the provider's 10 s timeout), then raise
`LockNotAvailable`, which the request retry answers. The OAuth callback takes the same advisory lock before it stores a
grant. A refresh refused by the provider commits the state `error` the same way (unless the grant changed meanwhile or
another writer holds the row: the marker never waits), so it stays when the caller rolls back, and raises
`ReconnectRequired` (a `UserError`). The mark is the state `error`: an automatic caller (a send, a cron, a webhook)
does not send a marked connection to the provider again, while the administrator's test (`_liwan_test`, the test
route, a patch to `pending`) asks the provider again and heals the connection when it answers.
The caller's snapshot does not see either commit: `_liwan_access` returns the token to use, and a transaction that
writes the connection row after a refresh gets a serialization failure (a request is retried; a cron run is not).
A row that another transaction holds locked (the caller's own flushed writes, savepoint writes included) gets a retryable
`ConcurrencyError` just before the provider would be called: a `FOR NO KEY UPDATE NOWAIT` probe on the refresh's cursor,
rolled back to its savepoint, so a request that has to probe writes the row after the probe (the patch route does).
The refresh token never leaves the service.

## Routes

`/api/v1/integrations/` `providers`, `connections` (list, read, create, patch, delete), `connections/<id>/test`,
`connections/<id>/secrets/<name>/rotate`, `oauth/<provider>/start` and `oauth/<provider>/callback` (`GET`, the provider
redirects back). Reads need `integrations.read`, writes `integrations.manage`, all behind `integrations.enabled`.

The controllers also serve the messaging and voice logs and the sender directory:

- `GET messaging/templates`, `POST messaging/test`, `GET messaging/test/<id>` — `integrations.manage`;
  `GET messaging/messages` and `GET messaging/messages/<id>` — `integrations.log.read`;
  `POST messaging/messages/<id>/retry` — `integrations.manage` + `integrations.log.read`.
- `POST voice/test`, `GET voice/test/<id>` — `integrations.manage`; `GET voice/calls` and
  `GET voice/calls/<id>` — `integrations.log.read`; `POST lookup/test` — `integrations.manage`.
- `GET senders` and `GET communication-settings` — `integrations.read`; `GET senders/available`,
  `POST senders`, `PATCH senders/<id>`, `DELETE senders/<id>` and `PATCH communication-settings` —
  `integrations.manage`.
- `POST /api/v1/public/integrations/hooks/<provider>/<connection>/<kind>` (`auth='public'`, `save_session=False`):
  a provider's server-to-server status callback relayed by Nuxt. No session, no feature gate and no capability:
  the provider signature over the URL stored on the log row is the whole authentication.

Provider network calls live in `providers/` as pure functions; tests patch them and never reach the network.
TikTok keys are operator configuration: `LIWAN_TIKTOK_CLIENT_KEY`, `LIWAN_TIKTOK_CLIENT_SECRET`,
`LIWAN_TIKTOK_REDIRECT_URI`.

## Turnstile

The provider `turnstile` (Cloudflare) and its use `turnstile.human_check` serve the human check of a public form of any
application, behind `integrations.enabled`. The site key is the account id of the connection (it is public and names the
widget), the secret key its one secret (encrypted, write-only); the connection test asks Cloudflare whether the secret is
accepted (`providers/turnstile.py`). Nothing of Turnstile is in the repository or the environment.

A website names its connection (`human_check_connection_id`, a provider with the `human_check` capability), and a
connection that a website names, archived ones included, holds the use and cannot be deleted. The write guard of a
website route (`site_write_guard`, below) runs `verify_human(key, token, connection)` (`controllers/human_check.py`). It
raises 422 `invalid` with field `human_check` unless Cloudflare accepts the token for a host the key allows. It fails
closed, and the verdict is asked once per request, replays included.

The machine identity of the integration keys reads `liwan.integration.connection` and `liwan.integration.secret`, limited
by a group rule to the connected Turnstile connection of the request's company and its secrets
(`security/integrations_rules.xml`), and nothing of any other provider.

## Integration keys

Machine credentials of the `integration_key` auth method on `/api/v1/integration/*` (owner decision F, spec
`docs/superpowers/specs/2026-12-21-integration-keys-and-events-contract.md`, sections 8 and 9). The service is
country-neutral and names no application: it defines no scope and no website component. Websites and their keys are
designed in `docs/superpowers/specs/2027-01-01-site-connection-foundation-design.md`.

### Models

- `liwan.integration.key`: one key of one company (`company_id` fixed at create to the creator's current company).
  `kind` (`secret` or `publishable`), `value_hash` (SHA-256 hex of the full value, unique), `prefix` (the first 12
  characters after `liwan_sk_` / `liwan_pk_`), `scopes` (a list of registered scope keys; null on a website's key, and a
  CHECK keeps it so), `bound_model` + `bound_res_id`, `customer_id`, `rate_limit_per_minute` (1 to 600, default 60),
  `allowed_origins` (publishable only), `active`, `rotated_at`. The value is `liwan_sk_` or `liwan_pk_` + 32 random
  bytes in base64url; only its hash is stored, and it is returned once, at create and at rotate. Rotation stops the old
  value at once. Company, kind, scopes, binding and customer cannot change after create. A publishable key is always the
  key of one website, holds no scopes of its own and names no customer; a secret key is never bound to a website.
- `liwan.integration.site`: one customer website of one company: `name`, `active` (the only on/off switch of the site),
  `human_check_connection_id`, `visitor_limit_per_minute` (1 to 60, default 5), `component_ids`, `revision`. It has
  exactly one publishable key, named after it; deleting the site deletes the key.
- `liwan.integration.site.component`: `site_id`, `component`, unique pair. A row means the component is on, and the rows
  are the only source of what the site's key may do, so switching one never changes the key value. Switching a
  component off keeps the values of its fields.
- The tenant data export (`models/tenant_export.py`) has the websites, their switched-on components and the settings of
  their keys (prefix, origins, limit, rotation), each by an explicit column list. No value, hash or secret key is in it.
- `liwan.integration.key.usage`: one row per key, `last_used_at`, written at most once a minute. The key's
  `last_used_at` is computed from it.
- `liwan.integration.key.bucket`: one row per key, budget (`requests` or `reads`) and minute (`request_count`), and for
  a publishable key one per key, budget, visitor and minute. The counters are one `INSERT ... ON CONFLICT DO UPDATE ...
  RETURNING` each, in one transaction of their own at READ COMMITTED (committed at once, the usage row in the same
  transaction), so no count is lost between two requests, no replayable serialization failure reaches a request and no
  bucket row lock is held through a handler. Raw SQL on these two tables of ours only, because the ORM cannot do an
  atomic in-place counter (the same reason and cure as `liwan.login.throttle`). A visitor is an IPv4 address, or the /64
  of an IPv6 address; a visitor's count stops one above its limit, visitors past the budget's row maximum share one
  `overflow` row that stops one above the key's limit, and nothing is written for an invalid address. The key's own row
  has no such stop. An hourly cron (as the cron user) deletes buckets older than 24 hours. Refusals are not counted in
  rows; the audit log line of each one is their trail. The counters never go through the ORM, so a tenant suspended for
  non-payment or in a read-only branch still answers an integration read.
- `liwan.integration.key.audit`: the management audit trail. create, update, rotate, disable, enable and delete of the
  settings routes, with the actor and the key's id and name, never a value or a hash; readable (and written) by the
  `integrations.manage` capability group. A website's changes are recorded on its key: switching the site off or on is
  `disable` / `enable`, and a component write is `update` (the row does not name the component). A change of only the
  human-check connection or the visitor limit leaves no row. Every use and refusal of a key is the audit log line below,
  not a row.

The settings routes are the only writers of keys and websites. The machine identity `user_integration_key` (inactive, no
password, group `group_integration_key`) reads keys, usage rows, buckets, websites, their switched-on components and the
connected Turnstile connection with its secrets (see Turnstile), and nothing else of this addon; an application grants
it the rows its own routes read. It is a member of every company (the data file sets it,
`res.company.create` links new ones) so a request can run in its key's company alone; membership gives it nothing without an ACL row. It is a protected technical
account (`_liwan_technical_user_ids`): no administrator can see, scope or reactivate it. While it acts as itself, the
company fence of `liwan_core` applies its group's ACL rows in `env.companies` (every company for the key lookup, then
the key's company alone), not in its home company only (`models/access_service.py`).

### Registering a scope (owning application)

::

    class CrmKeyScopes(models.AbstractModel):
        _inherit = 'liwan.integration.registry'

        @api.model
        def _liwan_key_scope_definitions(self):
            return super()._liwan_key_scope_definitions() + ({
                'key': 'crm.leads.create', 'owner': 'liwan_crm', 'feature': 'crm.enabled',
                'browser_safe': True, 'binding_model': 'crm.lead.intake', 'needs_customer': False,
            },)

        @api.model
        def _liwan_key_binding_options(self, scope_key):
            if scope_key != 'crm.leads.create':
                return super()._liwan_key_binding_options(scope_key)
            intakes = self.env['crm.lead.intake'].search([('company_id', '=', self.env.company.id), ('mode', '=', 'server')])
            return [{'id': intake.id, 'name': intake.name} for intake in intakes]

`binding_model` describes the secret key of the scope, and `_liwan_key_binding_options` lists the records it may be bound
to: creating a key on any other record is 422 `invalid`. `browser_safe` lets a website component list the scope, which is
the only way a publishable key comes to hold it; such a scope needs no customer. A scope whose `binding_model` is
`liwan.integration.site` is browser-only. A scope no installed addon registers cannot be granted (422) and never
authenticates. The owning application grants the machine identity what its routes need, with ACL rows in its own addon,
for example in `liwan_crm/security/ir.model.access.csv`:

::

    access_crm_lead_integration_key,crm.lead.integration.key,crm.model_crm_lead,liwan_integrations_sa.group_integration_key,0,0,1,0

and, when its record rules are group-specific, a rule for that group as well.

### Registering a website component (owning application)

An application exposes something to websites by describing a component and adding its per-site fields to
`liwan.integration.site` through `_inherit`. Nothing in this addon changes.

::

    @api.model
    def _liwan_site_component_definitions(self):
        return super()._liwan_site_component_definitions() + ({
            'key': 'desk.ticket_form', 'owner': 'liwan_desk', 'scopes': ('desk.tickets.create',),
            'manage_capability': 'desk.settings.manage', 'label': 'integrations.sites.component.desk.ticket_form.label',
            'fields': ({'name': 'desk_team_id', 'type': 'relation', 'label': '...', 'required': True},),
        },)

Field types are `boolean`, `integer`, `selection`, `text`, `relation`, `relations` and `rows` (with `columns`); each
field names a real field of the site model. A component's label keys live under
`integrations.sites.component.<component key>.*` in the web's `integrations` namespace, because the website pages load only
that namespace (as `integrations.use.*` and `integrations.keys.scope.*` do). Relation options come from
`_liwan_site_component_options(component, path)`, composed through `super()`. A scope is listed by at most one component. The service stores, validates, serializes and
renders these fields generically. `manage_capability` is what changing the component needs besides
`integrations.manage`. Each component also needs the feature of the scopes it lists.

### The route guard

::

    from odoo.addons.liwan_integrations_sa.controllers.integration import integration_route
    from odoo.addons.liwan_integrations_sa.controllers.site_guard import integration_site, site_write_guard

    class DeskSite(http.Controller):

        @integration_route('/api/v1/integration/desk/topics', scope='desk.topics.read', methods=['GET'], cors=True)
        def list_topics(self, **_):
            site = integration_site()              # the website of the key; the auth method has charged the read
            ...
            return {'items': items, 'total': total}

        @integration_route('/api/v1/integration/desk/tickets', scope='desk.tickets.create', methods=['POST'], cors=True)
        def create_ticket(self, **body):
            token = ...                            # validate the body first
            site_write_guard(token)                # visitor limit, human check, key limit
            ...
            return request.make_json_response({'status': 'received'}, status=202)

`integration_route(route, *, scope, methods, cors=False, cache=True)` is `http.route(type='json2',
auth='integration_key', save_session=False)` plus the scope the auth method checks before the handler runs, and wraps
the handler in `api_handler`. `integration_key()` is the authenticated key, in its company. A route that also takes
secret keys calls the guard and `integration_site()` only when `integration_key().kind == 'publishable'`: for a secret
key `integration_site()` is the single refusal and `site_write_guard` a programming error (`TypeError`). Nothing forces
a website's write route to call the guard, and a route that does not has no visitor limit, human check or key limit.

Before the handler, `ir.http` hashes the bearer token, does one indexed lookup and checks that the key is active and
holds the scope (a secret key in `scopes`; a website's key through a component row of its site that lists it), that a
publishable key's `Origin` is allowlisted, that its bound record exists and is not archived, that the tenant may run the
request, and that `integrations.enabled` and the scope owner's feature are open. A website's key also needs
`integrations.sites` and the scope owner's feature to be included in the policy now: a switched-off feature that is kept
readable for the tenant does not keep a website's reads open. Every refusal, there or from the handler
(`IntegrationRefused`, which `_liwan_require_bound` raises), is the same 404
`{code: 'not_found', message: 'Record does not exist'}` with `Cache-Control: no-store`. Any failure of that decision but
one Odoo replays is the same 404 too, logged with the key id and the exception class only. Every path runs the same
lookups, including one component search and one binding probe (against the key model itself when no bound record is
known). The handler runs as the machine identity in the key's company alone (`allowed_company_ids = [key.company_id]`,
and the key's company as the working company `api_handler` pins, so its payload and lifecycle checks see that company).

Rate limits. A secret key is charged by the auth method: over its per-minute limit the route answers 429 `rate_limited`
with `Retry-After` before the handler runs. A website's key has two budgets, and reads never spend the writes' one:

| | Per visitor a minute | Per key a minute | Visitor rows a minute |
| --- | --- | --- | --- |
| Write | the site's `visitor_limit_per_minute` | the key's `rate_limit_per_minute` | 50 |
| Read | 120 | 600 | 200 |

The auth method charges a website's read itself, the visitor first, so a visitor over 120 does not spend the key's 600.
For a write it only counts the visitor. `site_write_guard` then stops a visitor over the site's limit (visitors in the
shared row have the key's limit between them), runs the human check and charges the key, once per request, so a failed
check spends nothing of the key's.

The visitor's address comes from `client_address` in `liwan_api/models/client_address.py`, the one reader that the
sign-in throttle uses too: on the shared stack (`LIWAN_TENANCY_MODE=shared`, which the shared Odoo container sets) it is
the `X-Liwan-Client-Ip` header, which the edge (Caddy) sets from the socket peer and the guard relays when it is a valid
IP from its trusted peer; there a publishable key's request with that header missing or not a plain IP address is the
single 404, because one shared bucket would let anyone use up every other visitor's limit. On every other deployment
(dedicated, development) the client is `REMOTE_ADDR`, with Odoo's `proxy_mode` set by the operator so that the proxy's
`X-Forwarded-For` applies, and the header is ignored whatever the request says. The deployment decides it, never a
request's `Host`. A secret key needs no client.

Key methods for handlers: `_liwan_require_bound(model, id_or_record)` (the bound record or the single refusal) and
`_liwan_customer()` (the key's `res.partner`). A bound record must still exist, be active and belong to the key's
company.

`cors=True` (website routes) also routes `OPTIONS`. Such a route declares reads (`GET`, `HEAD`) or writes, never both
(a `ValueError` at declaration), and a preflight is judged as the one the route declares, so a read's preflight passes
in a tenant that may no longer write. A preflight is answered (204, the origin echoed, `Vary: Origin`, the route's
methods, `Authorization, Content-Type`) only for an origin allowlisted on an active publishable key of an open website
with a component of the route's scope switched on; every other preflight is the single refusal. Every answer but a 404
carries `Access-Control-Allow-Origin` and `Access-Control-Expose-Headers: Retry-After`, 429s included. A 200 of a read
route carries `Cache-Control: private, max-age=60` and `Vary: Origin, Authorization` (`cache=False` sends `no-store`),
and 429s carry `no-store`. Any 404 that leaves a route is exactly the single refusal (fixed English text), whatever
raised it, so a handler's own missing-record answer is never worded in the caller's language.

The logger `odoo.addons.liwan_integrations_sa.integration_audit` records every use and refusal (key id or `none`,
path, `ok` / `refused` / `rate_limited` / `preflight`); a key value, its hash or the `Authorization` header is never
logged.

### Pull routes and write bodies

An application does not import another one to read a machine request: `controllers/pull.py` owns the shared rules.
`refuse_bound_key()` answers the single refusal to a bound key, for scopes that take no binding, and is called before
the body or query is read. `parse_pull_query(request.httprequest.args)` returns `(updated_since, after_id, limit)` of
the keyset pull (422 naming the field otherwise; `limit` 1 to 200, default 100). Write bodies use
`refuse_unknown_fields(payload, allowed)` and `parse_utc_timestamp(value, field)`.

### Settings routes

`/api/v1/integrations/` `keys` (`GET` list, `POST` create: 201 with the value), `keys/<id>` (`PATCH`: name, limit,
active; `DELETE`: 204), `keys/<id>/rotate` (`POST`: the new value), `key-scopes` (`GET`: the registered scopes a secret
key may hold whose owner feature is open) and `key-scopes/<scope>/binding-options` (`GET`). They serve secret keys only:
a website key's id answers like an unknown one.
Reads need `integrations.read`; writes and the binding-options lookup used to create a key need
`integrations.manage`. All are behind `integrations.enabled`, in the current company only: another company's key
answers 404. The binding lookup uses the owning application's ordinary record rules and does not grant access to
its other settings.
`key-scopes/<scope>/customer-options?q=` (`GET`) is the matching lookup for a scope that needs a customer (404 for any
other scope). Who: a holder of `integrations.manage`, without any customers capability; `integrations.read` alone is 403.
What: the `id` and the `name` of a customer and no other field, at most 50 rows, with `total` counting every match. Why:
naming the customer is part of making the key. The owning application answers from `_liwan_key_customer_options` under
the caller's ordinary record rules, and nothing else of the customers service opens. Helpdesk lists the active
registered customers of the company and the shared ones; the create route and every request of the key accept exactly
those, and its machine request reads only the one customer of its key. The default for a scope that says nothing else is a contact of the key's company.
A key answers its customer as `{id, name}`; `name` is given to a holder of `integrations.manage`
whose own access reads that customer, and is null for anyone else, a holder of `integrations.read` only included.

### Website settings routes

`controllers/sites.py`, the only writers of websites and their keys, behind the sub-feature `integrations.sites` (parent
`integrations.enabled`), in the current company only (another company's site answers 404). The value of a site's key
leaves only in the answers of create and rotate.

| Route | Capability | Notes |
| --- | --- | --- |
| `GET /sites`, `GET /sites/<id>` | `integrations.read` | archived sites included |
| `POST /sites` | `integrations.manage` | 201 `{site, value}` |
| `PATCH /sites/<id>` | `integrations.manage` | needs `revision`, a stale one is 409; the human check cannot be cleared while a component that accepts writes is on |
| `POST /sites/<id>/rotate` | `integrations.manage` | the old value stops at once, there is no overlap |
| `DELETE /sites/<id>` | `integrations.manage` | 204 |
| `PUT /sites/<id>/components/<component>` | `integrations.manage` and the component's `manage_capability` in the current company | `{revision, enabled, values}`; required fields must be set, and a component that accepts writes needs a human-check connection |
| `GET /site-components` | `integrations.read` | components whose application is open |
| `GET /site-components/<component>/options/<path>` | `integrations.manage` | what a selection or relation may be set to |

The zod shapes are in `packages/contracts/src/integrations/sites.ts`.

## Signed outbound events

Applications publish events to the endpoints a company registered; the service signs and sends them (spec
`docs/superpowers/specs/2026-12-21-integration-keys-and-events-contract.md`, sections 3 to 5). The service defines no
event type and names no application.

### Register and emit (the three lines an application writes)

::

    # 1. register the type, in the owning application (a model that extends the registry)
    class FinanceEventTypes(models.AbstractModel):
        _inherit = 'liwan.integration.registry'

        @api.model
        def _liwan_event_type_definitions(self):
            return super()._liwan_event_type_definitions() + (
                {
                    'type': 'finance.invoice.paid', 'owner': 'liwan_finance', 'feature': 'finance.enabled',
                    'personal': {'customer_external_ref': None},
                },
            )

    # 2. emit, inside the business transaction that makes it true
    self.env['liwan.integration.event']._liwan_emit('finance.invoice.paid', {'invoice_id': invoice.id, ...}, partner)

`personal` names every personal value of the type's `data` and what replaces it (a text or `None`) once its customer is
erased; the replaced body must still parse with the type's contract. `{}` states that there is none, and a type without the
key is refused. `partners` is the parties whose personal data the body carries (`res.partner`), empty exactly when the type
declares none.

`_liwan_emit(type, data, partners)` raises `ValidationError` for a type nobody registered, data that is not a JSON object
(or is over 256 KB) or lacks a declared personal path, and partners that do not match the type; all but the size are checked
even when nobody listens. It records nothing while the owner's feature or `integrations.enabled` is closed, and nothing when
no active endpoint of the current company receives the type. Otherwise it writes the event (the envelope body, once, as
every attempt will send it) and one dispatch per receiving endpoint in the caller's transaction: a rollback leaves no
trace and nothing is ever sent. It does no network I/O and no commit, and leaves the caller's precommit callbacks and
policy markers alone. It elevates once (one documented `sudo()`), because the emitting application holds no ACL on the
outbox models.

Concurrent emitters of one company take their numbers from the same counter row. Under REPEATABLE READ the second one
waits for the first transaction and then fails with a serialization error: an HTTP caller is retried by Odoo, a cron
emitter is not and must catch `psycopg2.errors.SerializationFailure` and run again. Numbers stay unique, gap-free and in
commit order.

### Models

- `liwan.integration.endpoint`: one address of one company: `name`, `url`, `event_types` (registered names), `state`
  (`active`, `disabled_failing`, `disabled`), `consecutive_failures`, `last_success_at`, `disabled_at`. There is no
  `active` field (Odoo would hide an inactive record from every search): the wire flag is `state == 'active'`. The
  secret `whsec_` + 32 random bytes in base64url is sealed (`secret_current_enc`, `secret_previous_enc` with
  `previous_valid_until`) and returned once, by `_liwan_create_endpoint` and `_liwan_rotate`. A rotation keeps the old
  secret signing a second `v1` for 24 hours; a rotation inside an overlap drops the oldest at once. Leaving `active`
  cancels the pending dispatches; re-enabling replays nothing. `_liwan_check_url(url)` raises `ValidationError` when the
  URL breaks the address rules, and is also a constraint of every create and URL update.
- `liwan.integration.event` (and `liwan.integration.event.counter`): the outbox, with the per-company `sequence`.
  The number comes from one atomic upsert on the company's counter row whose lock lasts until the emitting transaction
  ends, so numbers follow commit order, have no gaps, and a rollback gives the number back. A concurrent emitter of the
  company waits and then fails with a serialization error (see the emit recipe above). `partner_ids` are the parties whose
  personal data the body carries and `redacted_at` is when an erase replaced it.
- `liwan.integration.dispatch`: one row per (event, endpoint): `state` (`pending`, `delivered`, `exhausted`,
  `cancelled`), `attempts` (automatic ones), `first_attempt_at`, `next_attempt_at`, `claim_token`, `claimed_at`.
- `liwan.integration.delivery`: the log, one row per attempt (`attempt`, `manual`, `status`, `http_status`,
  `duration_ms`, `error`, `next_attempt_at`; `event_uuid` is the envelope `id`). It never holds response bytes, the
  secret, the signature or the body; `error` is `http_<status>`, `timeout`, `tls`, `connect`, `dns` or `blocked_address`.
- `liwan.integration.webhook` (`models/webhook_sender.py`): the one place that signs and sends. `_liwan_open` is its
  single network seam; tests patch it.

Events, dispatches and log rows are kept 30 days (daily cron), which is also how long a manual redeliver is allowed.

### The erase of a customer

The service knows no customer model; the bridge `liwan_integrations_customers` owns the privacy hook and calls three methods:

- `liwan.integration.event._liwan_serialize_emitters()` writes the counter rows of the session's companies without moving
  them, so an emitter that read the customer before the erase cannot commit the old values after it: one of the two fails with
  a serialization error and its retry reads the other's result.
- `liwan.integration.dispatch._liwan_serialize_deliveries(events)` writes the dispatch rows without changing them, so no cron
  or manual redeliver can claim one on an older snapshot. While an attempt is being sent it raises 409 `conflict`; a claim
  older than 5 minutes is a crashed attempt and blocks nothing.
- `_liwan_redact()` replaces the declared personal values in the stored bodies and sets `redacted_at`; a second call changes
  nothing. The envelope (`id`, `type`, `version`, `sequence`, `occurred_at`), the dispatches and the log stay. No event is
  cancelled: a pending one is sent redacted, under the same id and with a valid signature. A type nobody registers any more
  is left with empty `data`.

### Delivery

- Signature: `Liwan-Signature: t=<unix>,v1=<hex>[,v1=<hex>]`, HMAC-SHA256 keyed by the whole secret over `t.` and the exact
  body bytes, a fresh `t` per attempt, the new secret first during a rotation.
- Success is HTTP 2xx within 10 seconds. Anything else fails: non-2xx (a 3xx is never followed: `http_302`), timeout,
  TLS, connect, DNS, a refused address. The answer is read up to 64 KiB and dropped. The 10 seconds are one wall-clock
  budget for the whole attempt (connect, TLS handshake, request, answer): a watchdog shuts the socket down at the
  deadline, so a receiver that sends a byte every few seconds ends as `timeout` too. A name lookup is cut at 5 seconds of
  that budget and counts as an unresolved name. Only the name lookup of a forward proxy's own host cannot be cut.
- Retries: 1 min, 5 min, 30 min, 2 h, 6 h, 12 h after the previous attempt (each 0 to 10 percent longer), then one last
  attempt exactly 24 hours after the first, then `exhausted`. When that last attempt fails and the endpoint delivered
  nothing in the window, it becomes `disabled_failing` and `_liwan_notify_endpoint_disabled()` runs once (a no-op hook;
  `liwan_integrations_notify` sends the bell notice).
- Claiming: the cron claims a due dispatch with one conditional update (`FOR UPDATE SKIP LOCKED`) and commits the claim
  before the call; a claim with no result after 5 minutes settles as a failed `timeout` attempt. Two workers never send the
  same attempt, but delivery is at least once across a crash: **a receiver must deduplicate on the event `id`**. The
  transaction that read the call (URL, body, secrets) ends with that commit, so the network call holds no snapshot; the
  result is written on a fresh one and only that write is retried (3 tries) when a concurrent commit on the endpoint
  conflicts. A manual redeliver locks the endpoint row before sending, so such a conflict fails before the POST. One cron
  run makes at most 20 attempts per endpoint and stops at the cron's time budget; the rest is triggered again.
- While `liwan.entitlement.service._liwan_may_act_outward()` is false the cron sends nothing and leaves the queue as it is,
  and a manual redeliver is refused. A dispatch whose 24 hour window ended while sending was blocked becomes `exhausted`
  without an attempt and never counts against the endpoint.
- Address rules, checked at create, on every URL update and on every attempt after DNS resolution: `https` only, any port,
  no user information or fragment, and no loopback, private, link-local, CGNAT, multicast, unspecified, reserved or cloud
  metadata address (IPv4, IPv6 and IPv4-mapped alike) among any answer of the name. The connection goes to the checked
  address (the TLS handshake still names the host, and the certificate is verified against it), so DNS rebinding cannot
  move it. Where `HTTPS_PROXY` names the shared deployment's allow-listing proxy (`odoo-egress`), the call goes through it
  by name; the proxy resolves and refuses private ranges when it connects, and a name this process cannot resolve is left
  to it.

## Upgrade

`migrations/19.0.1.1.0/pre-connection-shape.py` deletes the old status-only rows and drops the `kind` column.
`migrations/19.0.1.7.0/pre-take-over-turnstile-access.py` takes the xml ids of the Turnstile access rows and rules over
from `liwan_crm` before the data files load, so the same rows are updated. Upgrade `liwan_integrations_sa` and
`liwan_crm` in the same run: upgrading `liwan_crm` alone removes the access rows and rules it no longer declares before
this addon's pre-migration has taken them over, and the human check then fails closed until this addon is upgraded.

`19.0.1.8.0` adds websites and `integrations.sites`: `pre-bucket-budget.py` empties the rate buckets and drops the old
unique index, `post-grant-sites-feature.py` adds `integrations.sites` to the stored policy lists that hold
`integrations.enabled`, and `end-publishable-keys-site-bound.py` stops the upgrade while a publishable key is bound to
anything but a website. The pre-release checks are in `docs/migrations.md`.
