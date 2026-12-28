# liwan_platform

The platform layer over `liwan_core`: the tenant profile, entitlements, seats and branches, the feature registry,
maintenance and storage.

## The team account

`liwan.tenant.profile._liwan_ensure_support_account(name, login)` creates the vendor's one named support account of a
workspace and gives it the fixed XML id `liwan_platform.support_account` (its contact: `support_account_contact`). It is
for the trusted operator only. A second call returns the account and changes nothing, whatever name or login it is given.

- Its one group is `liwan_core.group_vendor_support`: what support may do, the support switch, the account fence, the
  approval decisions and the seat count all follow from it.
- It has no password, email, token or role. It takes no seat, also when every seat is taken: it is created archived and
  activated once it counts as support.
- It belongs to the root company and to every branch. `res.company.create` adds it to each later branch.
- Whoever is signed in as it is a visitor, so it may not give itself a way to sign in: its login, password, email and
  mobile number, API keys, passkeys, second step, sign-in codes, links and remembered devices answer `403` to the account
  itself too. It keeps its preferences (language, time zone, display). This holds for the team account alone; another
  support account manages its own sign-in as before.
- `LiwanSupportAccountFence` (`models/support_account.py`) refuses everybody but the system identity any change of the
  account, its contact, its groups, companies, roles, links or credentials with
  `403 protected_user`, also under `sudo()`. It reads the account declarations of `liwan_core`'s fence, so a model that
  declares its account fields there is covered on both sides. A method that changes an account with raw SQL is out of
  its reach: the API key generator asks for itself, and the account services refuse support accounts by group. The stock
  contact merge also repoints with raw SQL, but always writes the contact it keeps and deletes the others through the ORM,
  so the fence refuses it and the transaction is taken back.

## Support-entry verification library

`support_entry.py` implements the customer verifier for the normative
[support-entry contract](../../packages/commercial-contracts/src/support-entry.ts), using Odoo's existing
`cryptography` Ed25519 implementation. It is a pure library: no route, startup wiring, session, replay record or
external call is added here.

The trusted operator adapter calls `load_support_entry_config(settings, commercial_mode=...)` before handling tokens.
`SUPPORT_ENTRY_PUBLIC_KEYS` is a mapping, or a JSON object, from key id to the canonical base64url encoding of a raw
32-byte public key. Load all rotation keys together. The loader rejects malformed keys, duplicate JSON key ids,
`test-` key ids, the contract's fixture public key under any id, and every small-order key encoding prohibited by the
contract. Configuration errors name the setting and never its value. Never supply this map from a browser or a
customer-editable setting. Absence disables entry, including in SaaS; an explicitly empty or invalid map is an error.
The mode defaults to `non_saas`, which accepts no configured entry keys and requires no vendor connection.

`verify_support_entry(token, config.public_keys, workspace_id=<local workspace id>, now=<local Unix seconds>)`
returns immutable `CheckedSupportEntry` claims: `entry_id`, `workspace_id`, `employee.id`, `employee.name`, `iat`,
`exp`. Omit `now` to use the local clock; fractions are rounded down. Read the audience from the workspace's trusted
local identity, never the request. `SupportEntryRefused.reason` is an internal diagnostic; every public refusal is
`support_entry_refused`. The library logs and retains no token.

These claims establish authenticity only. Before any future session can open, its owner must atomically recheck the
customer support switch and uniquely consume `entry_id`, retaining it through `exp`; obtain both live support grants,
the trusted employee identity and mandatory reason through the owning authority contract; and bind employee/visit
attribution to the session. Recheck that authority on every request, stop on revocation or unavailability, and end the
visit within 30 minutes. The 60-second token expiry is the redemption window, not the visit duration. No `reason`
claim is added to the signed format.

Offline tests read `packages/commercial-contracts/fixtures/support-entry.json` in place. Do not copy that fixture into
a customer addon. Run without Odoo or a database:

```sh
/Users/tariq/code/odoo/.venv/bin/python -B odoo-addons/liwan_platform/tests/test_support_entry.py
ruff check odoo-addons/liwan_platform/support_entry.py odoo-addons/liwan_platform/tests/test_support_entry.py
```

## Private support visits

`models/support_visit.py` owns `liwan.support.visit`, the persisted spent-entry and attributable visit record.
It has no customer ACL, route or public mutation API. `create`, `write` and `unlink` refuse even the operator;
the private admission methods alone write it. No bearer token is stored and spent entry ids are never deleted
by runtime code.

The system operator calls `_liwan_redeem(CheckedSupportEntry)` after signature verification. The private adapter
`_liwan_local_workspace_id()` must return the immutable locally configured audience and
`_liwan_live_authority(entry_id)` must resolve fresh `SupportVisitAuthority` from the original issuance. Both
currently return `None`, so unconfigured installations deny admission. The proof binds exact issuer, subject,
original immutable grant, employee id/name, required reason, entry/workspace ids and protected worker account,
with explicit granted decisions on both sides. A new grant never replaces the original grant. These values
never come from browser input or context. Provider exceptions refuse access. Proof is fetched before acquiring
local locks; the real adapter must settle proof freshness across lock waits before it is enabled.

Admission locks company then profile, flushes the dedicated `support_visit_revision` write dependency for Odoo's
REPEATABLE READ transactions, checks for an already spent `entry_id`, and inserts the unique id inside a savepoint. The precheck avoids failed-INSERT
logs for ordinary replay; the database constraint remains the final race invariant. The revision belongs only
to this serialization boundary; it changes no entitlement or quota counter. A stale transaction must retry.
After locks, admission rechecks customer permission, active tenant state, exact audience, identity and the
60-second redemption window. A visit ends at its fixed start plus 30 minutes, with no extension API.

`visit._liwan_check_request(worker_user_id)` rechecks fresh exact original authority, customer permission,
worker, audience, tenant state and fixed deadline. A refusal writes a terminal `ended_at`/`end_reason` and
returns `False`. The adapter **must commit that denial**, without raising an exception that rolls back the
end. `_liwan_close()` records normal closure. Every profile write that disables support ends outstanding
visits in that same transaction, including trusted policy delivery; reopening support never revives them.

No HTTP/Odoo session adapter is installed yet. Request enforcement, denial commits, restoration boundaries,
provider freshness, browser session attribution and connection to a real authority remain integration gates.
The schema is `19.0.1.20.0`, authorized locally for the identity branch after `19.0.1.19.0`; neither version
composition nor a production migration is established by this change alone.

`TestSupportVisit` covers native ORM admission, replay, permission/identity changes, time boundaries and
terminal visits. `TestSupportVisitConcurrency` includes two independent cursors racing the same entry,
bounded waits/retry, and uniquely owned committed-fixture cleanup; it hard-fails outside a
`liwan_scratch_` database. These tests need the authorized SaaS scratch runner, unlike the pure verifier tests.
