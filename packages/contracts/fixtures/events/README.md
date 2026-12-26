# Event fixtures (catalogue v1)

One file per event type of catalogue v1 of the signed outbound events of `liwan_integrations_sa`.
The contract is `docs/superpowers/specs/2026-12-21-integration-keys-and-events-contract.md`; the zod is
`packages/contracts/src/integrations/events.ts`.

These files are plain JSON so that both sides of the boundary test against the same bytes: the contracts
package (`packages/contracts/src/integrations/__tests__/events.test.ts`) and the control plane, which never
imports `@liwan/contracts` and reads these files in its own tests (C0 for the receiver core, C2 for the
billing-source handlers). They are hand-written, not recorded from Odoo, so `manifest.json` does not list
them and `tools/contract_fixtures.py` never deletes or reports them.

## File shape

```json
{
  "event": { "id": "...", "type": "...", "version": 1, "sequence": 1, "occurred_at": "...", "data": {} },
  "signed": { "secret": "...", "t": 1797843601, "body": "<compact JSON of event>", "header": "t=1797843601,v1=<hex>" }
}
```

- `signed.body` is the exact raw request body, the compact JSON of `event` as UTF-8 text. `JSON.parse(signed.body)`
  equals `event`.
- `signed.header` is the value of the `Liwan-Signature` header for that body at time `t`.

`subscription.updated.json` has a chosen workspace address (`workspace_slug`); the other two leave the key out, as a snapshot without one does.

## Redacted bodies

`redacted/<type>.json` (`{ "event": ... }`, unsigned) is the same event after its customer was erased: the outbox replaces the
personal values its type declares (`personal` in the owning application's `models/integration_registry.py`) and keeps the
envelope. The contracts package proves that each one still parses, and the Odoo tests of the owning application prove that
redacting the event of `<type>.json` gives exactly this one.

## Shared cases

`cases/workspace-slugs.json` lists workspace addresses a seller may type: `accepted` with the text that is kept, and `refused`. The
contracts package and the Odoo tests of `liwan_subscriptions` run the same list. It holds the shape only: a reserved or taken name is
the control plane's to refuse.

## Header scheme

`Liwan-Signature: t=<unix seconds>,v1=<lowercase hex of HMAC-SHA256(secret, t + "." + raw body bytes)>`.
The HMAC key is the UTF-8 bytes of the whole secret string, `whsec_` prefix included.
During a secret rotation the sender may send two `v1` entries (new secret first); a receiver accepts when any
matches. A receiver verifies over the raw body bytes before parsing JSON, compares digests in constant time and
accepts only `|now - t| <= 300`.

## Test secret

`whsec_test_fixture_only_not_a_secret`

This is a test value, not a real secret, never use it anywhere else. It does not have the format of a real
endpoint secret (`whsec_` + 43 base64url characters) on purpose.

## Recompute a header

Python:

```python
import hmac, hashlib, json
f = json.load(open('subscription.created.json', encoding='utf-8'))['signed']
print('t=%d,v1=%s' % (f['t'], hmac.new(f['secret'].encode(), b'%d.' % f['t'] + f['body'].encode('utf-8'), hashlib.sha256).hexdigest()))
```

Node:

```js
const { createHmac } = require('node:crypto')
const f = require('./subscription.created.json').signed
console.log(`t=${f.t},v1=${createHmac('sha256', f.secret).update(`${f.t}.${f.body}`, 'utf8').digest('hex')}`)
```

Both print the file's `signed.header`.
