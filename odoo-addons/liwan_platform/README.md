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
`cryptography` Ed25519 implementation. The verifier stays a pure library; the private broker and HTTP
session adapter described below own admission and request enforcement.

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

These claims establish authenticity only. Before a session opens, the adapter atomically rechecks the
customer support switch and uniquely consumes `entry_id`, retaining it through `exp`; obtains both live support grants,
the trusted employee identity and mandatory reason through the private broker; and binds employee/visit
attribution to the session. It rechecks that authority on every request, stops on revocation or unavailability, and ends the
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
use the protected environment and private Unix broker. Unconfigured installations deny admission. The proof binds exact issuer, subject,
original immutable grant, employee id/name, required reason, entry/workspace ids and protected worker account,
with explicit granted decisions on both sides. A new grant never replaces the original grant. These values
never come from browser input or context. Provider exceptions refuse access. Proof is fetched before acquiring
local locks; after acquiring locks the adapter refuses proofs older than the combined 1500 ms transport budget.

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

The Odoo session adapter uses the stock `Session.finalize` hard rotation and session token. Its server-side
`liwan_support_visit` value binds a session to the spent entry. `ir.http._match` rechecks a marked session before
routing reads or business dispatch, including stock routes and fallbacks. A separate primary cursor commits
terminal denial before the request is refused, so readonly requests and handler rollbacks cannot undo it.
Ordinary request checks do not bump `support_visit_revision`: they retain the common company advisory lock
and take the profile lock shared, then lock the visit. This serializes only the short local check, avoiding
stock `lock_for_update`'s SKIP LOCKED contention; authority calls happen first. Redemption alone flushes the
revision dependency. Serialization failures and deadlocks retry at most three times on a fresh primary cursor,
fetching authority again each time; an earlier positive proof is never reused. One absolute 1500 ms
monotonic deadline covers transport, lock waits, retries and terminal cleanup together. Session authorization
uses the first 1200 ms; the final 300 ms is reserved to invalidate the exact visit without network or unrelated
company/profile locks. Timeout or refusal never resumes grant checks during cleanup. Admission and check
locks apply transaction-local `lock_timeout` from the remaining budget, preserving a shorter existing setting
and restoring it afterward (savepoint rollback restores it on errors). Native logout uses the same narrow
visit-only terminal operation and the original deadline. An independently blocked exact visit row or an
unavailable database can still prevent persistence within a finite budget; the native cookie is cleared and
rotated, and no late access is granted.
`ir.http._post_logout` closes the visit; restoring an old cookie cannot reopen a terminal visit. When configured,
the protected worker has no session fallback without a visit. Ordinary customer sessions remain native.

`models/support_visit_audit.py` links each access, finance or HR audit event created during an admitted
support request to its original visit. `liwan.support.visit.audit` stores only a visit foreign key and the
actual immutable audit row's model/id reference, with one link per audit row. Employee identity, name,
original grant and reason remain solely on the private visit; no audit payload, URL, credential or token
is copied. The link model has no customer or support read ACL and no public mutation API.

The HTTP gate installs an immutable, server-only marker after its successful fresh check. The logger
accepts only that typed marker bound to the exact HTTP request, database and original worker. Neither
session claims alone nor ORM context establish attribution. Each owning logger creates its existing
event (and HR change rows) plus the private link inside one savepoint; any link failure rolls back the
event even when the caller catches the error. HR's existing postcommit refusal logger retains the same
request binding and creates event and link together on its new cursor. Ordinary customer or independent
ORM calls create their existing audit rows without a support link. No additional capability or role is granted.

### Operator configuration and entry transport

All configuration comes from the server environment, never a tenant setting or request context:

- `LIWAN_SUPPORT_WORKSPACES`: JSON object mapping each trusted local database name to its immutable workspace UUID.
  An absent mapping, a database not listed in it, or non-SaaS mode disables this transport. Reusing a UUID across
  database names is refused.
- `LIWAN_SUPPORT_BROKER_SOCKET`: absolute Unix socket path mounted by the operator. The broker directory and socket
  are operator-only; there is no TCP, HTTP URL, provider credential or network fallback in the customer addon.
- `LIWAN_SUPPORT_ENTRY_PEERS`: nonempty JSON list of exact upstream socket-source IP addresses allowed to send the
  server-to-server entry request. Use the BFF's actual upstream address. Forwarded headers never identify the peer;
  when ProxyFix is applied, its saved original `REMOTE_ADDR` is checked.
- `SUPPORT_ENTRY_PUBLIC_KEYS`: the existing public verification-key map. No vendor private signing key or platform
  service credential is installed in the customer build.

The BFF calls `POST /api/v1/auth/support/enter` with JSON `{"token":"..."}` and
`X-Liwan-Support-Entry: server-to-server`, using a fresh session with no cookie, pending sign-in, Origin or
Sec-Fetch headers. It strips client headers/cookies before forwarding. The edge must restrict this upstream entry
to the configured BFF peers; the marker header alone is not authentication. Query parameters are refused.
Admission returns only `{"ok":true}` and Odoo's native rotated session cookie. A refusal returns the fixed
`403 support_entry_refused`, without ticket, staff identity or provider diagnostics.

The customer sends `POST /check` over the private Unix socket with
`{"entry_id":"...","workspace_id":"...","database":"..."}`. A positive JSON response contains exactly
`entry_id, workspace_id, issuer, subject, grant_id, employee_id, employee_name, reason`. Both grants must have
been freshly checked by the broker against their original immutable identities. The worker user id is resolved
locally from `liwan_platform.support_account`. Connect, send and response reads share a 1500 ms deadline; malformed,
oversize, refused or unavailable broker responses fail closed. The addon logs neither tickets, cookies nor response
payloads. A local database failure logs a fixed diagnostic and still clears/rotates the native session; a database
outage cannot establish that a visit termination was persisted.

No model or schema changes are introduced by this adapter. Deployment and runtime configuration remain outside
these local implementation checks.

`TestSupportVisit` covers native ORM admission, replay, permission/identity changes, time boundaries and
terminal visits. `TestSupportVisitConcurrency` includes two independent cursors racing the same entry,
bounded waits/retry, and uniquely owned committed-fixture cleanup; it hard-fails outside a
`liwan_scratch_` database. These tests need the authorized SaaS scratch runner, unlike the pure verifier tests.
