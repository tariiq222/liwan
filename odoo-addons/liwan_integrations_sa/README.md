# liwan_integrations_sa

Shared service (rank 3, depends on `liwan_api` only) that owns provider connections: which provider accounts a
company has connected, their encrypted secrets, token refresh, test and state, and which application uses which
account. No application is imported; applications register through `liwan.integration.registry`.

## Model

- `liwan.integration.registry` (abstract): providers and uses, composed through `super()`.
  `meta` (auth `keys`) and `tiktok` (auth `oauth`) are defined here. An application or bridge adds an
  `external` provider (its owner derives the status in `_liwan_external_status`, no row is stored) and its uses
  (`_liwan_use_definitions`), and extends `_liwan_connection_uses` so a connection that a use holds cannot be deleted.
- `liwan.integration.connection`: one row per connected account of a company, unique on
  `(company_id, provider, external_id)`.
- `liwan.integration.secret`: one `secret_box` ciphertext per name (purpose `liwan_integrations`). Only
  `integrations.manage` has an ACL row. A consuming addon grants its own capability groups read access with its own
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

## Integration keys

Machine credentials of the `integration_key` auth method on `/api/v1/integration/*` (owner decision F, spec
`docs/superpowers/specs/2026-12-21-integration-keys-and-events-contract.md`, sections 8 and 9). The service is
country-neutral and names no application: it defines no scope.

### Models

- `liwan.integration.key`: one key of one company (`company_id` fixed at create to the creator's current company).
  `kind` (`secret` or `publishable`), `value_hash` (SHA-256 hex of the full value, unique), `prefix` (the first 12
  characters after `liwan_sk_` / `liwan_pk_`), `scopes` (a list of registered scope keys), `bound_model` +
  `bound_res_id`, `customer_id`, `rate_limit_per_minute` (1 to 600, default 60), `allowed_origins` (publishable only),
  `active`, `rotated_at`. The value is `liwan_sk_` or `liwan_pk_` + 32 random bytes in base64url; only its hash is
  stored, and it is returned once, by `_liwan_create_key` and `_liwan_rotate`. Rotation stops the old value at once.
  Company, kind, scopes, binding and customer cannot change after create. The rules of spec section 8 are model
  constraints (422 at the routes).
- `liwan.integration.key.usage`: one row per key, `last_used_at`, written at most once a minute. The key's
  `last_used_at` is computed from it.
- `liwan.integration.key.bucket`: one row per key per minute (`request_count`), and for a publishable key one per
  key, client bucket and minute. The counters are one `INSERT ... ON CONFLICT DO UPDATE ... RETURNING` each, in one
  transaction of their own at READ COMMITTED (committed at once, the usage row in the same transaction), so no count is
  lost between two requests, no replayable serialization failure reaches a request and no bucket row lock is held
  through a handler. Raw SQL on these two tables of ours only, because the ORM cannot do an atomic in-place counter
  (the same reason and cure as `liwan.login.throttle`). A client bucket is an IPv4 address, or the /64 of an IPv6
  address; a client's count stops at 61 a minute, a key has at most 50 client rows a minute and further clients are
  counted in one `overflow` row, and nothing is written for an invalid address. An hourly cron (as the cron user)
  deletes buckets older than 24 hours. Refusals are not counted in rows; the audit log line of each one is their trail.
  The counters never go through the ORM, so a tenant suspended for non-payment or in a read-only branch still
  answers an integration read.
- `liwan.integration.key.audit`: the management audit trail. create, update, rotate, disable, enable and delete of the
  settings routes, with the actor and the key's id and name, never a value or a hash; readable (and written) by the
  `integrations.manage` capability group. Every use and refusal of a key is the audit log line below, not a row.

The settings routes are the only writers of keys. The machine identity `user_integration_key` (inactive, no
password, group `group_integration_key`) reads keys, usage rows and buckets, and nothing else of this addon. It is a member of every company (the data file sets it, `res.company.create` links new ones) so a
request can run in its key's company alone; membership gives it nothing without an ACL row. It is a protected technical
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
            intakes = self.env['crm.lead.intake'].search([('company_id', '=', self.env.company.id)])
            return [{'id': intake.id, 'name': intake.name} for intake in intakes]

A browser-safe scope needs a binding model and no customer. A scope no installed addon registers cannot be granted
(422) and never authenticates. The owning application grants the machine identity what its routes need, with ACL rows
in its own addon, for example in `liwan_crm/security/ir.model.access.csv`:

::

    access_crm_lead_integration_key,crm.lead.integration.key,crm.model_crm_lead,liwan_integrations_sa.group_integration_key,0,0,1,0

and, when its record rules are group-specific, a rule for that group as well.

### The route guard

::

    from odoo.addons.liwan_integrations_sa.controllers.integration import (
        charge_publishable_key, integration_key, integration_route,
    )

    class LeadIntake(http.Controller):

        @integration_route('/api/v1/integration/crm/leads', scope='crm.leads.create', methods=['POST'], cors=True)
        def create_lead(self, **body):
            key = integration_key()                                       # the authenticated key, in its company
            intake = key._liwan_require_bound('crm.lead.intake', key.bound_res_id)
            ...                                                           # the intake's human check (Turnstile)
            if key.kind == 'publishable':
                charge_publishable_key(key)                               # the key's limit, only after the check
            ...
            return request.make_json_response({'status': 'received'}, status=202)

`integration_route(route, *, scope, methods, cors=False)` is `http.route(type='json2', auth='integration_key',
save_session=False)` plus the scope the auth method checks before the handler runs, and wraps the handler in
`api_handler`. Before the handler, `ir.http` hashes the bearer token, does one indexed lookup, checks that the key is
active and holds the scope, that a publishable key's `Origin` is allowlisted, that its bound record exists and is not
archived, that the tenant may run the request and that `integrations.enabled` and the scope owner's feature are open.
Every refusal, there or from the handler (`IntegrationRefused`, which `_liwan_require_bound` raises), is the same 404
`{code: 'not_found', message: 'Record does not exist'}`. Any failure of that decision but one Odoo replays is the same
404 too, logged with the key id and the exception class only. Every path runs the same lookups, including one binding
probe (against the key model itself when no bound record is known). The handler runs as the machine identity in the
key's company alone (`allowed_company_ids = [key.company_id]`, and the key's company as the working company
`api_handler` pins, so its payload and lifecycle checks see that company).

Rate limits. A secret key is charged by the auth method: over its per-minute limit the route answers 429
`rate_limited` with `Retry-After` before the handler runs. A publishable key is not charged by the auth method, which
only counts its client. Address source: on the shared stack (`LIWAN_TENANCY_MODE=shared`, which the shared Odoo container
sets) the client is the `X-Liwan-Client-Ip` header, which the edge (Caddy) sets from the socket peer and the guard relays when
it is a valid IP from its trusted peer; there a request with that header missing or not a plain IP address is the single
404, because one shared bucket would let anyone use up every other client's limit. On every other deployment (dedicated,
development) the client is `REMOTE_ADDR`, with Odoo's `proxy_mode` set by the operator so that the proxy's
`X-Forwarded-For` applies, and the header is ignored whatever the request says. The deployment decides it, never a
request's `Host`. A secret key needs no client. A publishable key's route
charges it with `charge_publishable_key(key)` after the human check passes (spec section 12), which answers the same
429 when the key is over its limit, so failed human checks never use up a form's limit. Charging a secret key there is
a programming error (`TypeError`).

Key methods for handlers: `_liwan_require_bound(model, id_or_record)` (the bound record or the single refusal),
`_liwan_customer()` (the key's `res.partner`). `integration_client_requests()` of the controller module is this
minute's requests of the publishable key's client bucket, this one included, for the route's own per-client limit: the
auth method's counter statement returns it (never a stale read) and carries it in its decision. It is `None` for a
client counted in the shared `overflow` row (more than 50 distinct clients in the minute): that count belongs to no
client, so the per-client limit does not apply to overflow clients, and the route's human check and the key's own
limit are what cover them. A bound record must
still exist, be active and belong to the key's company.

`cors=True` (publishable routes only) also routes `OPTIONS`: a preflight is answered (204, the origin echoed,
`Vary: Origin`, the route's methods, `Authorization, Content-Type`) only for an origin allowlisted on an active
publishable key holding the scope; every other preflight is the single refusal, and every check runs on every path.
Every answer but a 404 carries `Access-Control-Allow-Origin` and `Access-Control-Expose-Headers: Retry-After`. Any 404
that leaves a route is exactly the single refusal (fixed English text), whatever raised it, so a handler's own
missing-record answer is never worded in the caller's language.

The logger `odoo.addons.liwan_integrations_sa.integration_audit` records every use and refusal (key id or `none`,
path, `ok` / `refused` / `rate_limited` / `preflight`); a key value, its hash or the `Authorization` header is never
logged.

### Settings routes

`/api/v1/integrations/` `keys` (`GET` list, `POST` create: 201 with the value), `keys/<id>` (`PATCH`: name, limit,
origins of a publishable key, active; `DELETE`: 204), `keys/<id>/rotate` (`POST`: the new value), `key-scopes`
(`GET`: the registered scopes whose owner feature is open) and `key-scopes/<scope>/binding-options` (`GET`).
Reads need `integrations.read`, writes `integrations.manage`, all behind `integrations.enabled`, in the current
company only: another company's key answers 404.

## Upgrade

`migrations/19.0.1.1.0/pre-connection-shape.py` deletes the old status-only rows and drops the `kind` column.
