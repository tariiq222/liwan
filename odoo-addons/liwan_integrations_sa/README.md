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

## Upgrade

`migrations/19.0.1.1.0/pre-connection-shape.py` deletes the old status-only rows and drops the `kind` column.
