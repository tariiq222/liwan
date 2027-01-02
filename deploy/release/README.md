# Release command

## Approved host roles and current command boundary

The [2026-12-29 topology](../../docs/operations/environment-bringup.md#liwan-topology) assigns the Jeddah ARM host to company
Odoo/web, unified staff UI and primary CP with separate DB/services/credentials; production x86 to customer workloads and
a scoped local executor; staging x86 to on-demand isolated test CP/acceptance only. The complete public 24-hour demo is
planned beside the public website at OVH in isolated services, with movable hosting under concrete provider/cost,
privacy/transfer, resource, purge and logging gates. Existing Riyadh storage holds encrypted off-host DB/files/config and
CP recovery backups of the three Saudi roles only after configuration and recovery have actually been verified.
Company/commercial/customer/primary-CP data and permanent backups stay Saudi-only; disposable demo DB/files are excluded.
Customer/vendor image separation, database-per-tenant and the release-proof gates remain required.

This command still implements a **co-located** stack, CP and host-local worker/effect gate. Host-role names or environment
files do not implement a secure cross-host control/executor split. Do not deploy CP to customer production, expose its
local ports/Docker socket across hosts or copy broad CP credentials to make the command fit the target. A reviewed
implementation, staging acceptance and separately authorized operational window are prerequisites. Existing halt, fence,
rollback and ownership-checked stop instructions below remain the safe path for their matching runtime.

Staging is on-demand for tests/acceptance and may simulate demos with isolated synthetic data. Existing protected staging
trials must remain in place until actual expiry/cleanup and pending work are confirmed; no drain, release interruption or
idle stop before clearance. Ordinary staging refuses active or uncertain trials and leaves their files/databases in place;
other maintenance/recovery modes retain their explicit cleanup boundary. The command does not implement standalone OVH hosting or admission
routing. A destination's active sessions drain there before deletion; exactly one destination admits new visitors. Keep a
stable entry. See the [Saudi CRM rules](../../docs/operations/environment-bringup.md#demo-sales-delivery) for registration and explicit quote requests.
Never clone/migrate trial DBs or fall back into customers. A
paid conversion creates a clean new Saudi workspace with no demo content. No resource, transfer or production action is
authorized here. The old console remains protected until role
acceptance and seven actual operating days of the unified interface, followed by a separately authorized retirement.

`release.py` applies one commit to one LiwanOS server. An Openship job runs it, and nothing else starts a release (no timer, no
polling); the one timer of the command runs `prune-snapshots` ("The hourly prune"). The same file runs on staging and production.

```sh
python3 -B /opt/liwan/current/deploy/release/release.py run      --environment staging
python3 -B /opt/liwan/current/deploy/release/release.py run      --environment production --tag release/19.0.X.Y.Z
python3 -B /opt/liwan/current/deploy/release/release.py status   --environment staging   # exit 3 when halted
python3 -B /opt/liwan/current/deploy/release/release.py status   --environment staging --pool default
python3 -B /opt/liwan/current/deploy/release/release.py rollback --environment staging --pool default
python3 -B /opt/liwan/current/deploy/release/release.py prune-snapshots --environment staging
python3 -B /opt/liwan/current/deploy/release/release.py settle-copy --environment staging --copy <id> --note '<text>'   # "A copy that is not settled"
python3 -B /opt/liwan/current/deploy/release/release.py emergency-restore --environment production --release release/19.0.X.Y.Z
python3 -B /opt/liwan/current/deploy/release/release.py rebuild  --environment production --tag release/19.0.X.Y.Z   # a rebuilt host; run twice, see "Rebuild"
```

`run` applies every pool the environment declares, in order, the owner's pool first (`deploy/release/pools.py`; each pool also runs
one image set, "Image sets and the upstream proof"): a pool that fails stops the remaining ones and rolls back only itself, and a pool that already committed keeps the new release. `status`
reports every pool, `{"order": [...], "pools": {"<id>": {"served", "run", "halted", "grace", "unsettled"}}}` (`grace` lists the snapshots kept
after the last commit, "The snapshot grace period"; `unsettled` the copies of earlier releases that wait for somebody, "A copy that is not settled"), and `--pool` narrows it to one;
`rollback`, `prune-snapshots`, `settle-copy` and `emergency-restore` name their pool with `--pool` once the environment declares several. One host renders one stack today, so a config
that declares two pools is refused `pools_per_host_unsupported` until the stack has a service set and ports per pool.

**Status: the command has run for real on staging, not on production yet.** `release/19.0.1.0.6` was served on staging on
2026-11-21 after one halt caused by the wrong group on the shared `odoo.conf` (row A4.7 of the bring-up guide). The tests use fake docker, git and psql commands
(`python3 -B -m unittest discover -s deploy/release -t . -p 'test_*.py'`). The first production run happens during the
production bring-up. The release fence ("The fence during a release": the marker gate at the edge, the old proxy stopped
before any candidate service, the worker permit) is implemented and covered by those fake-command tests, by the Caddy check of
`deploy/test_commercial_edge.py` in the pinned proxy image and by `apps/control-plane/src/__tests__/release-admission.test.ts`.
It has not run on staging or on any Linux host: the fault cases there (a reboot in each phase, a failed disk sync, a worker
or a proxy that does not stop) and the duration of each window are not verified. Two more are real-host facts: the unit
inspection depends on how systemd prints `RequiresMountsFor` and the `busctl` conditions (otherwise every run refuses
`worker_unit_unfenced`), and the instant in `opening` between the `proxy` start and its `503` probe is narrowed by the
pre-start Caddyfile check, not proven, until the staging rehearsal (row A9.10 of the bring-up guide).

## Isolated web rehearsal and online delivery boundary

On an already served staging pool, a fresh maintenance upgrade requires
`LIWAN_RELEASE_STAGING_MAINTENANCE_COMMIT=<exact full candidate SHA>` in the existing private, root-owned
`/etc/liwan-release/staging.env`. An operator may put it there only for separately owner-authorized maintenance.
Nothing provisions approval automatically. Missing, empty, broad, abbreviated or wrong-SHA approval refuses with
`staging_maintenance_not_authorized` before a new journal, product-image pulls, captures, snapshot changes, worker
fencing, maintenance or service stops. Inherited process variables, shared compose env and CLI arguments grant no
approval. Source, proof, platform, downgrade and trial checks still apply; approval never permits interruption of trials.

An unfinished pre-stop maintenance run (`verified`, `quiescing`, `captured`, `stopping`) must satisfy the same gate.
Before `stopping`, rejection safely cancels the pending run and returns the existing served worker's permit where it
had been fenced, without poisoning the candidate. A `stopping` journal might already have acted, so rejection leaves
it unchanged for explicit `rollback` recovery. A first deployment, a genuine no-op, explicit rollback/emergency recovery,
post-stop recovery from `snapshotted` onwards and post-open completion keep their existing paths. No approval is
needed to recover an outage that already occurred. These exceptions supply no live online delivery path.

During managed staging rollback, after database snapshot swaps and before the previous control API/console or worker
can start, the driver compares all recorded `public.schema_migrations` versions against the migration filenames of
that exact previous checkout. It repeats the check before restarting private services on interrupted rollback endings.
The query uses a read-only transaction, statement/lock timeouts and a bounded host command. Unknown/malformed/missing
inventories halt as `control_restart_schema_unknown`; missing, unexpected or future database versions halt as
`control_restart_schema_incompatible`, with old writers fenced. The check happens after the swap so a candidate DB at
113 can restore a matching old snapshot at 109; an old 109 checkout cannot start against a database still at 113.
Historical SQL is unchanged. This is a host-side recovery guard, not permission for code-only rollback after user writes.
Fake-host regression evidence lives in `test_staging_maintenance.py`; live Linux/psql acceptance remains separate.

`run` remains the service-stopping maintenance driver. It has no online activation path and never substitutes
maintenance for an online claim. A fresh valid `online` manifest is already refused as `document_invalid` by the source
reader: online manifests have no module upgrades, while this driver requires them. This happens before a new `run.json`,
product-image pulls or tags, maintenance, worker fencing or service stops. Reading the release document still uses the
ordinary source/proof and registry flow; this is not an offline preflight.

An unfinished online journal from another driver is refused as `online_release_unavailable` (exit 2) when its phase is
`verified`, `quiescing`, `captured`, `stopping`, `snapshotted` or `opening`. The journal, existing marker, worker permit and
services stay as found; the refusal calls neither cancellation nor automatic rollback. A recorded `stopping` phase may
already have stopped services, so refusal does not claim that the environment is healthy. Inspect `status` and the journal
before using the existing authorized `rollback` recovery. The guard preserves explicit rollback, automatic recovery at
`upgrading`/`starting`/`rolling_back`/`rolled_back`, emergency-restore recovery, post-open completion
(`opened`/`committed`/`cleanup`), and cleanup of an already recorded ending. Maintenance releases retain their current path.

The separate `rehearse-web` command exercises only a private, explicitly marked loopback lab. It reads no environment
config or credentials, creates no operational release journal, and invokes no registry, host runner or service manager.
Provisioning two isolated web pools, the actual guard, synthetic tenant/registry/route fixtures and retained immutable assets
is a prerequisite supplied by the lab harness. Neither this command nor a successful rehearsal bootstraps a host, enables
live online delivery, authorizes a release, or changes a running environment.

```sh
python3 -B deploy/release/release.py rehearse-web --environment lab < request.json
python3 -B deploy/release/release.py rehearse-web --environment lab --action switch < request.json
python3 -B deploy/release/release.py rehearse-web --environment lab --action reverse < reverse-request.json
python3 -B deploy/release/release.py rehearse-web --environment lab --action retire < retire-request.json
```

`preflight` is the default action. It performs the same measurements and probes as a switch, under the handover lock,
and returns the proposed route without publishing it. The lab may create its lock and temporary synthetic challenge
fixture. `switch` publishes the checked route through the same compare-and-swap path. `reverse` is a web route reversal,
with no database restore or data rollback. `retire` keeps the existing lease-aware generation retirement behavior; it
returns `false` while leases still require that generation and never force-closes them or stops a pool.

Input is exactly one UTF-8 JSON object, at most 65,536 bytes, with EOF within two seconds. Duplicate keys at any depth,
non-JSON constants, trailing objects, unknown fields and release/host options are refused. `--environment lab` is mandatory;
For `rehearse-web`, repeated environment/action options are refused. Input cannot override the
internal `reverse` or `dry_run` flags.

| Actions | Exact top-level input keys |
| --- | --- |
| `preflight`, `switch`, `reverse` | `root` (absolute private lab path), `tenant`, `source`, `target`, `expected`, `target_pool` (pool identifier string), `readiness` |
| `retire` | `root`, `tenant`, `expected`, `generation` |

All fields except `root` and `target_pool` are objects. `web_handover.py` owns their strict identity, manifest, registry,
generation and lab-path validation; both manifests must be explicitly reviewed for reversible online web-only operation.
`readiness` contains exact keys `tenantId`, `identityRevision`, `releaseId`, `poolId`, `routeRevision`, `fence`,
`sampledAtMs`, `memoryTotalBytes`, `memoryAvailableBytes`, `diskAvailableBytes`, `rollbackBytes`, `cpuPercent`,
`cpuWindowSeconds`, `activeTrials`, `queuedTrials`, `sessionIdentity`. Numerical values are exact integers, never
booleans. Samples must be fresh (at most 15 seconds old, never future), match the current generation, tenant identity and
target pool/release, and show no active/queued trials, at least 25% memory headroom, rollback disk space and at most 80%
CPU measured over at least 120 seconds. These capacity/activity samples are lab-harness observations, not host attestation.

The checked loopback endpoints implement `POST /.well-known/liwan-web-readiness` with a synthetic one-time challenge
in a bounded JSON request body (128 bytes maximum, `application/json`, exact `Content-Length`) and a cookie session
fixture. The probe uses standard HTTP headers only. Probes use no proxies or redirects and are bounded to two seconds
and 16 KiB per response.
The forward probe proves source-to-candidate-to-source session continuity. Both releases' immutable assets must exist
under the fixed private `root/assets` store with publication receipts and matching byte hashes. Missing/stale evidence or
identity/route/registry changes refuse before route publication. Complete source receipts still cover every physical
public file. Allowed static originals (images, favicon, robots and font licenses) must remain byte-identical between
builds; optional `.gz` and `.br` companions may be absent or use different compression streams only when each decodes
exactly to its own build's plain original. Verification rejects missing originals, compression chains, corrupt/truncated
or trailing/multiple streams and output exceeding the original size. Gzip uses bounded Python stdlib decoding; static
Brotli uses one batched Node builtin-zlib process per build verification, a clean process environment and the remaining
five-second static-validation budget. Node must be available on `PATH` when static Brotli companions exist (verified
with Node 22.24.0 and 24.22.1); unavailable or failed codecs refuse. Immutable asset sidecars and Nuxt `latest.json`
keep their existing rules. No physical files or receipt entries are removed by comparison. Use only synthetic session
identities, never real tokens.

An actual forward switch records private per-tenant readiness proof before publishing its route; preflight creates no
such proof. Reversal requires this exact forward proof, bound to the old/new generation pins, tenant identity, canonical
hashes of both reviewed manifests and pool document, and the original synthetic session identity. The sole draining
target must remain pinned and non-retired, both releases' assets must remain complete, and capacity/activity samples
must be fresh. The reverse probe checks the healthy retained target twice for session issue and cookie continuity;
it can reverse an unresponsive candidate without calling that failed pool. The forward proof and route/registry identity
are checked again after probing. This evidence authorizes only the lab web route reversal, never a database/data restore.

A verified web switch or reversal publishes `drainMode: "web-only"` only with a nonempty `draining` set. This explicit
marker lets already admitted sockets and file downloads retain their recorded pin and durable tenant lease while Odoo
and websocket destinations remain unchanged; it grants no new admission or access. Partial retirement preserves the
marker, and final retirement removes it. Unknown/inconsistent markers, stale shared destinations and an unmarked
reversal are refused. Ordinary cutovers without the marker retain their existing interruption behavior. Maintenance,
revoked sessions, changed registry identity or a missing admitted generation still terminate access.

On success stdout is only `{"action":"preflight|switch|reverse","route":{...}}` or
`{"action":"retire","retired":true|false}`. Invalid input and expected lab refusals return exit 2 and a fixed safe stderr
code, `RESULT: refused web_rehearsal_refused`, with no request or exception text. Unexpected internal failures return
exit 4 with `RESULT: failed web_rehearsal_failed`. The focused fake-host CLI tests are `deploy/release/test_web_command.py`; the measured
handover and actual-guard tests are `deploy/release/test_web_handover.py` and `deploy/shared/web-handover.test.mjs`.
They prove isolated code behavior only; operational bootstrap and per-environment acceptance remain separate prerequisites.

### Signed private web qualification

`qualify-web` admits one independently reviewed, signed presentation-only candidate into the same isolated lab CAS.
It uses `web_admission.verify_qualification`, a distinct Ed25519 lab domain and the `web_candidate` exact source receipt. It
does not read operational configuration, create release tags, contact GitHub/registries, start services or use a
maintenance fallback. A successful lab command supplies no serving-environment or deployment approval.

```sh
python3 -B deploy/release/release.py qualify-web --environment lab --action preflight < wakeup.json
python3 -B deploy/release/release.py qualify-web --environment lab --action switch < wakeup.json
python3 -B deploy/release/release.py qualify-web --environment lab --action reverse < wakeup.json
```

Both options are required exactly once. Only these three actions and `lab` are accepted. The bounded stdin/EOF
rules above apply. Stdin is exactly `{"root":"/absolute/canonical/private/temp/lab","id":"11111111111111111111111111111111"}`:
the root is an operator-chosen marked temporary directory and the id is the signed 32-character lowercase hex nonce.
It carries no token, manifest, clock, observation, key, alternate path or host argument. Repeated keys, unknown fields,
floats and noncanonical path aliases refuse. JSON whitespace is permitted in this wake-up; the signed envelope must
use the verifier's exact canonical bytes without a trailing newline.

The independent harness owns the root (0700, current uid, canonical and strictly under the resolved temporary
directory). It must provision both `.web-handover-lab` containing `isolated-loopback-only\n` and
`.web-qualification-lab` containing `isolated-qualification-only\n`. The marker or any reserved `qualification-*` role
prevents legacy rehearsal and retirement writers from touching this root, including partially marked roots; ownership
is checked again under the route lock and before publication. The host has no private signing key; even the presence of
`qualification-private.pem` refuses. Issuance occurs in a separate marked disposable root through
`python3 -B -m deploy.ci.lib.web_qualification --root <issuer-root>`; independently provision the verifier's public
key and observations, rather than treating incoming wake-up content as authority.

| Fixed role in host root | Harness responsibility |
| --- | --- |
| `qualification-public.pem` | Pinned disposable Ed25519 verifier key; 0600. Never a product/host key. |
| `qualification-envelope.json` | Canonical signed bytes issued separately; 0600, bounded to 128 KiB. |
| `qualification-observed.json` | Independent exact source/build/check/approval/identity observation; 0600. |
| `qualification-readiness.json` | Fresh existing `web_readiness.samples` object, with actual harness counts/resources; 0600. |
| `qualification-probes.json` | Exact `blue`/`green` map of private ephemeral probe strings, each 32–128 ASCII letters, digits, `_` or `-`; 0600. |
| `qualification-state.json` | Engine-owned durable single-operation journal; never provision/reset it to reuse a permit. |
| `registry.json`, `pools.json`, tenant route and retained assets | Existing handover layout, provisioned independently with the exact signed pool digest and tenant identity. |

Both pool web URLs must be distinct numeric loopback HTTP listeners; Odoo, websocket and optional AI destinations
stay identical. Only `release-check.liwan.test` and the signed existing scratch tenant may be targeted. Other validated
registry entries can serve as isolation sentinels and are never selected or written. The complete registry snapshot
is checked across probes and retained in the journal for reversal/recovery. The independently measured full public
receipts' `sourceDigest` values, complete original trees and every retained managed byte must match the signed pins.

In addition to the existing synthetic session challenge, the command makes native direct
`GET /_liwan/release-readiness` requests with `x-liwan-release-probe`, never a tenant cookie. No proxy, redirect or
arbitrary path is followed. The response has exactly `releaseId`, `poolId`, `assetsId`, `aiStateVersion`, `assets` and
must match the selected manifest/pool. Samples contain 1–3 top-level Nuxt `.js` paths and exactly one hashed i18n
`ar/messages.json` and `en/messages.json` path. Each sample is fetched without the private header and compared byte
for byte against the complete retained public tree and immutable receipt. Script names may start with a digit or
hyphen; locale bodies may exceed 1 MiB. Each pool's native HTTP sequence has a two-second deadline covering trickled
headers/body; local sample verification also rejects once that budget has elapsed. JSON is at most 16 KiB, each asset at most 64 MiB, within the existing
256 MiB public-tree cap. Native checks and the synthetic challenge use only loopback. Reverse needs only the retained
baseline listener, while both complete asset generations remain required.

`preflight` performs qualification and probes without consuming the permit or publishing proof/route/journal. The
operation lock serializes wake-ups. Under the existing handover writer lock, a real action checks the session challenge,
native endpoint, signed authority, samples and retained bytes; writes durable `switching`/`reversing` intent; uses the
existing forward proof; then rechecks authority/expiry, samples, assets, registry, pools, exact generation and idle markers
immediately before route CAS. Existing run/halt/maintenance markers, pending registry publication, and any
`active-jobs.json`, `uncertain-jobs.json`, `active-trials.json` or `uncertain-trials.json` marker refuse. Missing or stale
samples never become zero activity. Journal transitions are monotone: `switching → switched → reversing → reversed`.
The private probe map stays identical for the whole action/recovery; rotating settings after the native check refuses.
After expensive scans/signature verification, a final lightweight guard re-reads the exact durable journal and forward
proof, fixed roles and current/proposed/draining generation markers. A fresh clock is sampled after verification and
last before publication, completion and recovery; expiry or a backwards clock observation refuses. Completion stays
under the same handover writer lock. Losing proof or expiry during CAS leaves the durable intent uncertain, without
recording false completion or replaying the route. This guard starts no additional full asset scan or signature check.

This deliberately conservative lab root supports one signed operation and its reversal. Changed/reused ids, sequences,
approval or envelopes, a second forward, and repeated completed actions refuse. There is no root reset, automatic
retirement, lease release, pool stop or deletion. Prior generation pins, forward proof and leases remain retained.
An interrupted intent is never replayed. Recovery succeeds only when exact current **and draining** route readback equals
the journal's expected target and the original forward proof matches the signed pins. The harness must supply fresh
readiness for that actual current routeRevision/fence and the original session identity. Recovery repeats native/session
and local authority checks and records completion without republishing any route. Old-route, mixed, expired, missing-proof
or otherwise ambiguous states remain refused with their evidence untouched; the command performs no automatic cleanup.

Success emits only `{action,id,sequence,generation,recovered}`; preflight's generation is the proposed target. Refusals
return exit 2, empty stdout and `RESULT: refused web_qualification_refused`; unexpected defects return exit 4 and
`RESULT: failed web_qualification_failed`. Neither includes arbitrary content, exception details, tokens or key material.
`test_web_qualification.py` covers disposable Git composition through issuance and signed loopback switch/reverse,
concurrency, deadlines, cross-tenant/identity/asset refusals, changed activity/expiry and recovery on both sides of CAS.
This is synthetic lab evidence; independent full-build/Odoo, operational bootstrap and per-environment acceptance remain
separate gates.

## Independent staging web source

The controller on protected main owns `deploy/ci/staging-web-source.json`. Change the reviewed
base and merge pins only through review. The [manual check](../../docs/testing.md#what-each-event-runs)
reconstructs the exact tree in each disposable runner before the selected source executes. Its local
commit is a deterministic checkout vehicle with the accepted base as parent. GitHub retains the
controller SHA for the workflow and no remote branch is created for the composed tree.

The [designated test jobs](../../docs/testing.md#what-each-event-runs) each materialize one
disposable test commit directly on the canonical checkout. Each job selects a fixed set of
reviewed changes through a single option.

- Four jobs use the complete date-test correction from merged PR #1653 for the meetings
  calendar, finance closing and payroll settlement tests. Copying the entire HR test from
  main would introduce unrelated tests for later features.
- Among those four, only `e2e-mock` also applies the complete correction from merged PR #1624
  to `finance-cheques-mocked.spec.ts`. It sets the Playwright page clock before the sample
  cheque matures and waits for the form state in the partial payment test. The browser
  checkout must match the pinned four-file tree. The host clock and application remain unchanged.
- Only `static (tests)` uses the complete correction from merged PR #1538 for
  `useAppCards.test.ts`. It waits for all 14 figures and the original badges before mounting
  the phone badges. The expected values, request counts and filters remain enforced.

For each correction the helper pins the reviewed blobs and modes, the complete patch digest
and the resulting Git tree. It checks every file on disk. The jobs report their correction,
extra commit and tree under `testCopy`. Their `checkoutCommit` always identifies the canonical
parent. For the browser job, verify both merge and parent pairs in `testCopy.corrections`
in application order (#1653, then #1624). The other test checkouts each report their single
pair directly in `testCopy`. There is no input for an operator-supplied patch. A change to the
source, the reviewed tests or any pin requires fresh review and verification.

The image job, fixture comparison and publisher always consume the canonical checkout.
The signer binds the controller commit that selects this fixed test policy, the original
source identity and both complete CI results. Never build from a test job's workspace.

Check the [two separate verdicts](../../docs/agents/integration-rules.md#independent-staging-web-checks-owner-decision-2027-01-01)
before building for delivery. The check cannot push images, sign a release or wake OpenShip.
The lab commands remain private, and `run` retains its maintenance boundary.

### Signed web image and host verification

`staging-web-publish.yml` is separate from the whole-release publisher. For each accepted
manual run, the two native runners repeat the controller and candidate checks, retain an
alias of the selected shared customer web image during the smoke and security checks, and
verify immutable image identities in the existing private `liwan-web` package. The image
check builds ancillary images locally. Only the web images and the document carrier are
eligible for upload. An architecture mismatch, failed scan or missing proof blocks delivery.

The signing step binds both digest references, both CI receipts, source and lockfile,
controller SHA, publisher run and opaque audience to a dedicated Ed25519 signature.
The envelope has a 900-second lifetime measured from issuance. The private
`liwan-release:staging-web-<run-id>` carrier holds `/staging-web.json`. The receiver
reads the file from a container that it never starts, then removes the container. It checks
the latest first-attempt publisher on the current GitHub main branch, private registry
identity, the pinned public key and the host's independently established permit. A replay,
tag change, missing condition or ambiguous response refuses. Public GitHub API reads can be
rate limited. A receiver refusal must be investigated before issuing a new approval.

The dedicated staging controller exposes two operator checks under the existing release locks.
Run them only on the [prepared host](../../docs/operations/environment-bringup.md#internal-staging-web-job)
using the reviewed controller installed at its exact SHA. The fixed `preflight` argument checks
local authority, live status, trials and capacity. The fixed `verify` argument additionally
requires current signed delivery evidence. Neither command switches the serving route,
claims a deployment or consumes the operator permit. A hook acknowledgement records a job
request only. Verify the serving route, returned web generation and independent rollback
readiness before reporting deployment. Never attach a hook to a lab command.

Admission preserves the complete registry row and its raw snapshot digest. The optional
`retired` field must be absent or exactly false. An ordinary restore registry must contain
no targets. For the [disabled staging restore site](../security/edge-rate-limit.md), a
never-published registry can be absent only when both the configured and running proxy
allowlists are explicitly empty, the default read-only restore mounts point to the verified
empty release directory, the worker directory is trusted and empty, and both restore tables
have zero entries. Recheck these observations under the release locks. Never manufacture a
registry file to satisfy this check.

Docker can omit the health field for a service without a healthcheck. Only the named egress
services may be running without health data. A classic Docker image ID identifies the image
configuration. On the staging containerd store, the image ID and its single-image descriptor
must both match the pinned manifest digest. An inconsistent descriptor blocks the switch
even if the configuration digest matches.

### First internal web activation

The separate [staging-only entry](staging-web/) is for the operator-approved internal name on
baseline 30. It never changes the wildcard or the OpenShip project deployment. The public
edge continues to own TLS. The proposed internal name gets its own managed route, with the
existing A2.3a limits and a fixed target of `http://127.0.0.1:18180`. Never put the token,
an operator approval file, a command or a host name in a webhook body.

The stock systemd front relay resolves the protected `selected.sock` link for every new
connection. Its three fixed UNIX listeners lead to the original proxy on loopback port 18080,
the qualified candidate on 18181, or the recovery proxy on 18182. Existing connections keep
their original peer. The recovery proxy reaches the original guard and serves its generation,
with the same read-only retained asset set as the candidate. A browser that already saw
the new page must still be able to load its chunks through a fresh connection after a reversal.
Keep the required endpoints and assets until drain is independently proven.
Do not unlink the registered name or force certificate issuance as a rollback procedure.

After the first signed verification, [the preparer](web_prepare.py) reserves the run ID,
checks the operator's pinned origin and prepares only the isolated `liwan-staging-web` slot.
[The plan renderer](web_slot.py) consumes the trusted normalized Compose model with the baseline
images resolved to approved digests. The in-memory model contains secrets. Only its allowlisted
projection may appear in evidence. Verify isolated Docker names, network memberships, the exact
gateway, forwarded client address and scoped Caddy policy. The only asset fallback is for a
canonical immutable URL on an eligible 404 response from the guard. The upstream response is
preserved when it sets a cookie. The activation refuses ambiguous static assets or changed authority.

The same job verifies the delivery again and rechecks capacity, host identities, trials and
the candidate before switching. It cannot renew an expired signature. A failure before any
possible selection can remove only this attempt's proven objects. If even one request could
have reached the candidate, keep its assets, network and containers for drain and reconcile
with the journal. No global cleanup is appropriate. Candidate preparation and activation
each have a monotonic run record. Do not reset either one to manufacture a retry.

Install the reviewed controller under its full commit ID. Render the one placeholder in the
activation unit with that ID. Run systemd verification before enabling any socket. Require
the original destination to be selected and healthy before the first managed route is added.
Validate the generated vhost, both incumbent vhosts, the unchanged wildcard and TLS through
the exact host. Record the operator evidence in the [bring-up procedure](../../docs/operations/environment-bringup.md#internal-staging-web-job).

The sole incoming job starts `liwan-staging-web-activate.service`. It has no retry or schedule.
The one-shot receives the encrypted staging reader, which exists as Docker JSON only under the
unit's private runtime directory during the run. The service checks the signed delivery, holds
the release locks, verifies both destinations and records the intent and consumed run before
the selector changes. Check the real response path and the final journal as well as the job's
exit code. A reversal counts as a failed activation.

For operator recovery on that same verified host and controller, the fixed command is
`/usr/bin/python3 -I -B /opt/liwan/release-engine/<commit>/deploy/release/web_activate.py restore`.
It acquires the locks separately and only returns to the original generation. After possible
exposure, probe recovery directly before selecting it. Require both generations' assets over
the active name. Emergency return to the direct origin during a recovery fault is still
an incomplete result. Preserve the journal and reconcile it. Authorization
expiry cannot grant a forward switch. Recovery must still verify the original signed release,
its live services and its served generation. A changed socket identity or an uncertain journal
requires independent reconciliation. Do not delete the journal or reset the last accepted run ID.
Keep other releases blocked for this host while the internal override is active.

## Who builds and how each environment starts

GitHub is the only system for source, CI, image build and release. The GitHub Actions workflow
`.github/workflows/publish.yml` runs on `release/**` tags only. It builds the images, pushes them
to the private GHCR registry under `ghcr.io/tariiq222` and publishes the release document image
`ghcr.io/tariiq222/liwan-release:<commit>`.

A push to `main` builds and publishes nothing. A `release/**` tag builds the images for `linux/amd64` and `linux/arm64`, each in
its own native job in parallel (see [arm64 vendor host](#arm64-vendor-host-owner-decision-2026-12-22)), and publishes the
document `liwan-release:<commit>` only when both jobs pass; a failed leg leaves no document and no staging call. The document
is uniform: every published reference records both platforms. A valid document that exists is final. Every document
published before arm64 was added records `linux/amd64` alone; such a commit is never rebuilt (the document is keyed by commit
and final), so it needs a new commit to gain arm64. A host requires only its own platform: an arm64 host refuses an
amd64-only release (`document_invalid`). Use one release tag per commit: the image tags are `<commit>` (amd64) and
`<commit>-arm64`, so a second tag on the same commit could overwrite them. The carrier image is always pulled and created with
`--platform linux/amd64` (a scratch image that is never run), so reading the document does not depend on the host's
architecture. The carriers published before the build moved to amd64 are arm64-only and cannot be read this way. The command never reuses a local copy: it pulls the document fresh for the
candidate commit on every run and removes the image afterwards.

- staging: waits for the build that the release tag starts; the workflow's hook starts the job after it. Preserve any existing protected staging trials before either action: close their admissions, wait for actual expiry and verify cleanup/pending work. After clearance, staging remains on-demand and is not required to stay on for public visitors. If the staging host is already stopped, an authorized operator starts it and verifies it answers before pushing the release tag. Verify the actual hook/panel owner is reachable too: coordinator verification on 2026-12-30 places the OpenShip panel on Jeddah ARM management, with both x86 hosts managed as separate remote SSH targets and each retaining its own edge. The older production-host panel placement is historical. A failed hook requires inspection and an authorized manual job start, not a second release tag.
- production: only the owner starts the job from Openship, with the tag named in the command. There is no hook.

## Candidate and release document

| Environment | Candidate commit |
| --- | --- |
| `LIWAN_RELEASE_TAG_POLICY=highest` (staging) | the commit of the highest `release/19.0.X.Y.Z` tag (compared by version, not by text) |
| `LIWAN_RELEASE_TAG_POLICY=explicit` (production) | the commit of the one tag given with `--tag release/19.0.X.Y.Z`; it never picks the highest tag itself |

The tag policy comes from the shared environment. Only a protected staging-root configuration for the exact staging environment may sign first while using ordinary images. Staging and every customer pool run on x86_64 (owner decision 2026-12-17); the dedicated company and primary-CP host is ARM in the approved target (owner decision 2026-12-29).

The production job command is `release.py run --environment production --tag <tag>`. Without `--tag` an `explicit` environment refuses
with `RESULT: refused tag_required`; a tag that does not match `release/19.0.X.Y.Z` is refused as
`invalid_tag`, and one GitHub does not have as `tag_not_found`, all before any fetch or image pull. The given tag then
passes every check below unchanged, even when a higher tag exists. This closes "production takes the highest tag".
`--tag` is refused for a `highest` environment (`tag_not_allowed`) and for every command but `run` and `rebuild`. `rebuild` always needs
its tag, under either policy (see "Rebuild").

Staging's run is still confirmed by hand by the owner and the coordinator before the word «انشر على الإنتاج», because
the proof establishes that staging served the commit, not that it passed its checks. The gate around it is built end to
end. The environment that serves a commit signs `{tag, commit, releaseDocumentDigest, environment, at}` with Ed25519
(`deploy/release/proof.py`) and publishes `/_liwan/release-proof/<commit>.json` in `LIWAN_RELEASE_PROOF_DIR`; the stack's
edge serves exactly that name from the directory, read-only and with a five-minute public cache, marks every response from
that route with `X-Liwan-Release-Proof: 1`, and answers 404 for any
other name (`deploy/stack/Caddyfile`). The requirement follows the tag policy and never the environment name: an
environment with `LIWAN_RELEASE_TAG_POLICY=explicit` — production — always verifies, fetches the proof of the candidate
before it pulls the document image, and applies the candidate only when the signature and the signed tag, commit and
document digest match exactly. A proof that cannot be obtained (404, DNS, TLS, redirect, timeout, 5xx) is
`RESULT: refused staging_proof_missing`; one that does not establish the candidate is `RESULT: refused
staging_proof_invalid`; a missing or half-set pair on an `explicit` environment is `RESULT: refused invalid_config`, so
the gate is never silently off. An environment with `highest` may sign without verifying, and logs one line when it
applies a candidate without a proof. Nothing skips the gate, no environment name selects it, and a resumed run or a
`nothing to do` answer never asks for a proof. The signed `environment` is never compared: one environment's proof is not another's permission. Both
environments sign with their own key, so a dedicated customer environment can pin either. Setup is row A4.7a of
[environment-bringup.md](../../docs/operations/environment-bringup.md).

**Image sets and the upstream proof.** One release document lists every build of the commit. A build whose reference ends in
`-vendor` is a vendor build; the two this design names are `liwan-odoo-vendor` and `liwan-web-vendor`, the vendor builds of
Odoo and the web app, and they are not released yet ("First rollout of the image sets"). A pool runs one image set,
`LIWAN_RELEASE_POOL_IMAGE_SETS=<pool>:<customer|vendor>[,...]`; a pool the key does not name runs `customer`, which is every
host today. The compose stack runs `liwan-odoo:<commit>` and `liwan-web:<commit>` either way: the set only decides which
registry image `prepare` pulls and retags to those names. The `customer` set pulls every build whose reference does not end in `-vendor`; the
`vendor` set pulls the same list with `liwan-odoo` and `liwan-web` replaced by their vendor builds, and its record
`releases/<commit>.json` names those registry images. A document with no vendor build at all gives a vendor pool the customer
images under the same names. Managed `staging` and `production` refuse actual vendor builds with
`managed_vendor_images_forbidden`, before product image pulls or tags and before service or fence changes. The historical
ordinary-images-only fallback remains valid. Forward resumes and rebuild restore waits recheck older journals; a journal
without a recorded image set cannot infer a customer selection from changed config when vendor builds exist. Rollback
remains available, while a post-open private or unverified run stays incomplete for operator inspection and cannot sign. This requires
the protected host's installed driver to contain this gate: updating the incoming checkout alone does not update it.
With any vendor build the set is exactly the two it maps, never a partial one: otherwise the pool
refuses the document (`document_images_mismatch`), a vendor build with no twin to replace included. A customer pool never pulls, tags or
records a vendor image. The document must still list exactly every published build, vendor ones included
(`document_images_mismatch` otherwise), and the digest the proof signs covers all of them, so a changed vendor digest voids
the signed proof. The vendor images sit in the document's top-level `images` and `platforms` like the proxy and the egress image;
the release manifest inside it keeps its four image keys.

The Liwan host is the host whose pool runs the `vendor` set. After staging acceptance, it takes the release before customer production and signs it
like any signing environment (`LIWAN_RELEASE_PROOF_KEY_FILE`, `LIWAN_RELEASE_PROOF_DIR`). A production pool on the `customer` set must
hold the pair `LIWAN_RELEASE_UPSTREAM_PROOF_URL` and `LIWAN_RELEASE_UPSTREAM_PROOF_PUBLIC_KEY` for that host and fetches its
proof of the candidate beside the staging proof, before the document image is pulled; both proofs apply when both pairs are
configured, and each must sign exactly the candidate's tag, commit and document digest. Without the pair the pool is refused
`RESULT: refused upstream_proof_not_configured`, so customer production cannot take a commit the Liwan host has not served. The
vendor pool never waits for itself: it skips the gate, is refused `liwan_host_not_signing` unless it can sign, and is refused
`invalid_config` when it also names the upstream pair. The run record names the image set it was verified for
(`imageSet`); every phase before the upgrade (`verified` to `snapshotted`, and the wait of a `rebuild`) refuses `image_set_changed`
when the pool's config names another set by then, or when the record names none, so a resumed run never pulls images its
proofs did not cover; a resumed run of a verified candidate asks for no proof again. What that refusal leaves depends on the
phase, and the table of results lists each outcome.

The candidate is read with `git ls-remote https://github.com/tariiq222/liwan.git`. The command then fetches `main`
and the `release/*` tags into a bare repository in the state directory (`repo.git`) for ancestry checks and
`git archive`.

The release document is the image `ghcr.io/tariiq222/liwan-release:<full commit sha>`, built `FROM scratch` with
one file `/release.json`. The command pulls it, copies the file out with `docker create` and `docker cp`, and removes
the container and the image. It accepts the document only when its `commit`, its `release.liwanCommit` and every image
reference (`ghcr.io/tariiq222/liwan-<name>@sha256:...`; any other host or namespace is refused) match, and `release` passes `deploy/release/manifest.py`
validation. The digest the proof signs is `sha256` of the file's own bytes, exactly as published (`sha256sum` of that
file), so the CRLF or LF endings it was stored with are part of it; the file is decoded only to be parsed.
Each image is pulled by the digest of the host's architecture from the `platforms` map. A document
without that architecture is refused: a server given a document that has no image for its architecture refuses with
`RESULT: refused document_invalid` (`has no linux/<architecture> image`), and a pulled image whose own architecture is not the
host's is refused as `image_platform_mismatch`. Staging and production also refuse a tag whose commit is not part of GitHub `main` and refuse
a candidate that does not contain the served commit or whose release version is not above the served one.

## Credential

The job command loads the variables from the root-only file `/etc/liwan-release/github-read` (`set -a; . /etc/liwan-release/github-read; set +a; python3 -B ...`); that file is the single source, not the job's secret store. Each environment has its own file and production's token differs from staging's:

| Variable | Meaning |
| --- | --- |
| `LIWAN_GHCR_READ_USER` | required; the GitHub user of the registry token |
| `LIWAN_GHCR_READ_TOKEN` | required; a read-only token that can pull the private `ghcr.io/tariiq222` packages, nothing more |
| `LIWAN_GITHUB_READ_TOKEN` | optional; a read-only token for the source repository. The repository is public today, so when it is unset git runs with no credential. Set it the day the repository goes private |

The GitHub token reaches git through the environment of a credential helper (username `x-access-token`; the command
line holds only the variable name). The registry token reaches `docker login ghcr.io` on stdin, into a docker config
directory inside the private state directory. Neither is ever in an argument, a URL, a state file or the release document, and the job log replaces any occurrence with
`***`, as it does every value of the config file and the shared env file whose key contains PASSWORD, SECRET, TOKEN, KEY, PASS, DSN, URL or URI (surrounding quotes dropped; a URL value also hides its password). A missing `LIWAN_GHCR_READ_*` variable ends the run with `RESULT: refused missing_credential` before any command runs.

## What a run does

Each phase is written to `run.json` before it acts, so a killed run resumes from real state. The journal, the maintenance
marker and the worker permit are made to last before the run relies on them: a temporary file, an fsync, an atomic replace
and an fsync of the directory. A write that cannot be synced ends the run (`fence_persistence_failed` below) instead of
counting as a failed step. Before the served and unfinished records are read, `run` inspects the `liwan-shared-worker.service`
unit systemd has loaded and refuses `worker_unit_unfenced` unless it carries the permit condition and the mount requirement
("First rollout of the fence").

1. Resolve the candidate, fetch it, check it is not older, verify the candidate's staging proof when the environment
   requires one and, on a pool of the `customer` image set, its upstream proof, pull and check the release document.
2. Prepare: extract the commit to `/opt/liwan/releases/<commit>`, install the shared worker's node dependencies
   (`npm ci --ignore-scripts --include=dev --workspace apps/control-plane`; `tsx` is a dev dependency and the worker runs it;
   a release folder that already exists but lacks `node_modules/.package-lock.json`, npm's last write, gets the install too, and a
   failed install removes its `node_modules` so no later run takes it as complete; the reason is `worker_dependencies_failed`), pull every image by digest and tag it with its local
   name from `deploy/image_pins.py --print-builds` (the document must list exactly those). The third-party images
   (`deploy/image_pins.py --print-external`, the pins of `deploy/production-images.json`) are pulled by their pinned digest too,
   because every later compose step runs with `--pull never`; they are not recorded in `releases/<commit>.json`, so the prune
   never removes one. Each pull has a 10 minute timeout and up to 3 attempts 10 seconds apart; when the last attempt fails the
   run stops with `image_pull_failed` before anything is stopped. The run is also refused when the shared env file's
   `LIWAN_SHARED_ODOO_CONFIG` is unset, not absolute or not a regular file (`RESULT: refused invalid_shared_env`; Docker would create a directory at that path, and
   Odoo would die after the stop). The same refusal applies to `LIWAN_VENDOR_ADMIN_ENV_FILE`, the vendor console's env file (Compose would fail on it only after the
   stop); only the path is logged, never the content. Both compose projects of the candidate are also rendered with `config --quiet` (its own image
   tag in a temporary env file, nothing activated, nothing printed), so a required key the shared env file lacks (compose names the variable) is refused as
   `invalid_shared_env` before anything stops. The candidate's control project is then resolved with `config --format json` (into a 0600 file that is removed at
   once and never logged), and the values Compose passes to `control-api` are checked: with `PLATFORM_SERVICE_ISSUER` and `PLATFORM_SERVICE_KEY` set and `NODE_ENV`
   production (the control image's value unless another is passed), a `PLATFORM_API_ALLOWED_ADDRESSES` that the control API would refuse to start with is
   `RESULT: refused platform_allowlist_invalid` before any pull or stop (the rule mirrors `apps/control-plane/src/platform/config.ts`; the log names the control env
   file, the key and what is wrong, never an entry or a value). The release already being served runs the release command, so the first release carrying this
   check is not protected by it; check the list by hand for that one. The same two projects of the served release are rendered the same way with the
   release env a rollback would restore (the one recorded when the run started), and a failure is
   `RESULT: refused previous_env_unrenderable`: a rollback that cannot render its own stack halts after every database
   is already swapped back. The Odoo secret ring of the shared env file (`LIWAN_SECRET_KEYS` and `LIWAN_SECRET_KEY_ID`) is
   checked first of all by the rule of bring-up (`bringup.py`, `odoo_secret_ring_problem`): a ring Odoo would reject is
   `RESULT: refused secret_ring_invalid` before anything stops, and the log names the rule, never a key. The host's `LIWAN_SHARED_ODOO_CONFIG` is also run through the candidate's `deploy/shared/validate_odoo_config.py` (as the container's launcher will), and a rejection is `RESULT: refused odoo_config_invalid` before anything stops (only the path is logged). When `LIWAN_RESTORE_ODOO_CONFIG` is set, that file is validated the same way as the restore profile (`LIWAN_RESTORE_ROLE=1`, zero cron threads); unset, it is skipped. Then the disk check:
   the run is refused when the free space on `LIWAN_RELEASE_DISK_PATH` is below 1.5 times the size of one snapshot of
   every tenant database, the control-plane database and every filestore (the snapshots all exist at once). Once `prepare`
   has succeeded the worker permit is revoked: the shared worker starts no further job, finishes the one in flight and exits.
3. Quiesce: revoke the permit again and drain the shared worker. `systemctl stop liwan-shared-worker.service` must end with
   the unit at `ActiveState=inactive` and `Result=success`, no `liwan-effect@*.service`, `liwan-effect-network@*.service` or `liwan-tenant-backup-now@*.service` unit active, activating,
   deactivating, reloading or in maintenance, no `*-effect-*` container of the project and no
   `<LIWAN_CONTROL_STATE_DIR>/runtime-gate`, all within 310 seconds (the unit
   allows 300 for its stop). `worker_drain_timed_out` or `worker_drain_uncertain` refuses the release before anything else is
   stopped ("Refusals of the fence"). Then prove legacy founding admission (below). Then drop the 24-hour demos of the served release ("24-hour demos"; one query and nothing
   else on a host that has none). Then read the tenant list with `deploy/shared/backup-binding.mjs --list` and every bound database, retired tenants included, with `--databases`. With two or
   more tenants the canary is resolved from it ("The canary tenant"); a missing or unknown one is refused here.
4. Capture: first the database role check (below), then an encrypted `python3 -B -m deploy.backup capture` of every tenant and the control plane. The
   control database's roles are then converged (`deploy/control-plane/ensure-roles.sh`, "Control database roles" below) and the control copy is restored into a private scratch database with a fresh random name for this attempt and the candidate's own `control-migrate` is run on it (below,
   "Rehearsal of the control migration"): a migration that refuses that database, fails or waits too long stops the release here, before maintenance. The first act of the
   step, after the role check, is the backup hold ("The backup fence"): every tenant database and `liwan_control`, taken before the
   captures and kept until `opened` is written or a rollback ends. The release's own captures inherit it. A first deploy takes none.
5. Stopping: persist `<pool state>/maintenance/active` (while it exists the pool's Caddy answers every site with the
   maintenance 503; the release passes `LIWAN_MAINTENANCE_DIR=<pool state>/maintenance` to every compose invocation, so no
   other pool's edge shows it), then stop `proxy` first, which ends every WebSocket, SSE, upload and telephony connection
   with it, then `guard`, `web`, `ai`, `odoo`, `control-api` and `vendor-console`. The databases stay up. A proxy still
   running after its stop is `old_proxy_still_running`, and nothing of the candidate starts. Nothing listens on the published
   port from here until step 8 starts the candidate `proxy`. Compose binds `LIWAN_MAINTENANCE_DIR` when it creates a
   container, and the served proxy of this first fenced release predates the gate: it only rewrote upstream errors, and on a
   host that predates pools it also still mounts `/var/lib/liwan-release/maintenance` instead of the pool's directory. Either
   way the maintenance page does not appear for this
   run's marker until step 8 starts the candidate `proxy`, and visitors get the missing listener for that window instead.
   From the next release on the running proxy carries the gate and answers the 503 from the moment the marker is persisted.
6. Snapshot every database (`CREATE DATABASE ... TEMPLATE`) and hard-link every filestore.
7. Recheck legacy founding admission before activation; a failed check leaves the journal at `snapshotted`, so the next
   invocation repeats admission instead of automatically swapping databases. Then upgrade every tenant database with
   `-u base -i <upgradeModules>`: `-u base` is Odoo's own "every installed module", so
   stock and OCA modules are raised with the LiwanOS ones (a module left behind would make the cron schema gate
   skip the tenant), and `-i` installs the release modules the tenant lacks. Every installed module is reloaded per
   tenant, so this step, and with it the maintenance window, is longer than an upgrade of the release modules alone
   and grows with the tenant's installed set. Then `tools/upgrade_log_guard.py` on its log and
   `deploy/odoo/upgrade_smoke.py`. The upgrade of one tenant is `deploy/release/tenant_upgrade.py`, which
   `deploy.restore upgrade` shares for a restored copy
   ([OPERATIONS.md](../OPERATIONS.md#restore-one-workspace-on-a-shared-host-deployrestore)). With two or more
   tenants the canary goes first and the others wait for its probe ("The canary tenant"). Then converge
   the control roles again (idempotent; a first deploy has no control database before this) and migrate the
   control plane as the owner role (a populated database must sit on a version this build knows: one that is
   unknown, or newer than the build's newest migration, is refused and rolls the release back; only a host's first
   deploy passes `-e CONTROL_ALLOW_EMPTY_DATABASE=1`, because that host has no control database yet), then create
   the AI service's control tables (`compose run --rm ai python -m liwan_ai_service.store --initialize-control`,
   idempotent; skipped when `AI_DATABASE_URL` is empty in every place compose reads it: the process environment
   and release config, then the shared env file; the `ai` service validates them when it starts and refuses to
   start without them, and the per-tenant provisioning creates them only after the first start; failure reason
   `ai_control_initialization_failed`), then sync the commercial catalog
   (`compose --profile admin run --rm --pull never -T control-admin catalog-sync <version> <reason>`; the version is
   `release-` plus the tag with `/` replaced by `-`, or `commit-` plus the first 12 characters of the commit when
   there is no tag; a non-zero exit is `catalog_sync_failed` and rolls the release back; running it last ensures
   a failed AI control initialization never leaves a newly published catalog behind). A release whose catalog turns
   a base feature into a module is refused here while a subscription that has not ended carries options for that
   application that leave the module out; send those choices before the release starts. Subscriptions whose lines
   carry no options are granted the whole application and need nothing sent. A release whose catalog removes a feature
   from an application that a subscription that has not ended has a line of, or from `core` while any subscription
   has not ended, is refused here too (`catalog_feature_removed`, with the keys in the message), with or without
   options. So is one that removes a limit such a subscription's line sets (`catalog_limit_removed`), until the line
   no longer sets it. There is no override for these refusals: publish a new version that keeps the key in its application,
   or wait until the subscriptions the message counts have ended. The rules are in item 6 of the
   [billing-source contradictions](../../apps/control-plane/src/billing-source/README.md#contradictions).
8. Bring `db` up alone and run the database role check again (a first deploy included), so no application connects with a bad role. Then start `control-api` and `vendor-console` first (their project creates the networks the shared stack joins as external:
   the control ingress, the edge's own control network and the console's `admin_edge`, so a fresh host needs this
   order; the console waits for the API's health). The console's health gates the customer release: a console that fails
   its health check fails the start and rolls the release back, because it is the only service on `admin_edge`, which `proxy`
   joins as external, so the stack cannot start without it. Then start `odoo`, `web` and `ai`, wait for health, then start
   `guard` with `--no-deps`. `proxy` is not among them: no listener is published while the candidate services come up.
   `web` and `ai` always come from the same release and restart in this one window. Never update `web` alone ahead of `ai`:
   an older `ai` reports provider calls without `turn_id`, which `web` drops as malformed, so those calls go unbilled (each
   drop is logged as `skipped a malformed model_call event`). A manual or partial rollout updates `ai` before `web`, or both together. Then
   open: read the candidate's Compose model (never logged) and refuse `maintenance_binding_invalid` unless its `proxy`
   service has exactly one bind mount at `/srv/liwan-maintenance`, read-only, from this pool's maintenance directory;
   refuse `maintenance_gate_missing` unless the `proxy` also mounts exactly one read-only Caddyfile whose tenant site
   (`{$DOMAIN}`) imports `maintenance_gate` as the first statement of its ordered route; start
   only `proxy` with `--no-deps`; then ask the published Docker listener for `/favicon.ico` (`probe_ingress`: `curl --head`
   straight to `LIWAN_EDGE_BIND` and the edge port, with the Host and TLS name of `LIWAN_PROSPECT_HOST`, never through DNS or
   an outer edge, for 10 seconds) and require `503` with `Retry-After: 60`, `Cache-Control: no-store` and
   `Content-Type: text/plain; charset=utf-8`. Any other answer ends the probe at once (`maintenance_probe_failed`). Only
   then is the phase `opened` written and the maintenance marker removed. From `opened` on a failure never rolls back
   (customers may have written to the new release); the next run resumes.
9. Record `served.json` and build the tenant template of this release while the worker permit is still absent (see "Tenant
   template" below; a failed build is logged and never fails the release), then the golden template of the 24-hour demos in the
   same way ("24-hour demos"). Then, in phase `committed`, write the worker permit
   `/var/lib/liwan-release/worker-permit` for the candidate, start the shared worker and check it is active after a 5 second settle (the unit restarts a crashed
   worker only after `RestartSec=10`, shown as not active until then; `worker_not_ready` otherwise), then sign the release
   when `LIWAN_RELEASE_PROOF_KEY_FILE` is set: `proof/<commit>.json` in the state directory and, atomically and mode 0644,
   `<LIWAN_RELEASE_PROOF_DIR>/<commit>.json`; a failure there is `RESULT: incomplete <commit> release_proof_failed` and the
   next run re-runs that step. Then keep the snapshots for the grace period, or drop them when the period is 0 or the disk is
   short ("The snapshot grace period"), then prune: tenant templates, demo templates, stale one-off containers, images and
   release folders of every release except the served one and the previous one are removed, with their `runs/<commit>/`
   folders ("Image prune"). The previous release stays for as long as the kept snapshots do. A failure of the prune is logged and never changes the result: the release still ends
   `RESULT: committed <commit>`.

A failure from step 5 onward, and before `opened`, rolls back (after `opened` only `emergency-restore` goes back, inside the
grace period, "Emergency restore of a committed release"): the marker is written again, the permit is revoked and the worker is drained,
the database service is started if it was down, the 24-hour demos are dropped, every snapshot and filestore copy is swapped back, owners, grants and isolation are restored, and the previous release
starts in private. Only then is the phase `rolled_back` written, before its `proxy` starts; the proxy starts, the marker
goes, the previous listener must answer `200` at `/favicon.ico` (`probe_ingress` again), and only then is the permit written
for the previous commit with `"state": "rolled_back"` and the worker started. A run that resumes at `rolled_back` repeats
only this ending and never a swap: it revokes any permit an earlier attempt left, drains the worker, starts the previous
release in private and its `proxy`, requires the `200` again, and only then writes a new permit and starts the worker. A
failed check there keeps the marker on, stops the `proxy` and leaves the worker without a permit (`RESULT: halted <reason>`,
exit 5). When the previous stack cannot be rendered there, the run halts the same way, but no command can stop its `proxy`, which
stays as it was. When the marker was gone already (the previous release had opened and only the last steps were missing, as after
`incomplete <commit> worker_not_ready`), the halt is recorded and alerted and nothing else changes: the site, the permit and the
worker stay as they are. A failure before step 5 (phases `verified`,
`quiescing`, `captured`) changes nothing but the worker: the run is cancelled and `run.json` cleared, and when a release is
served the permit is written back for it and the worker restarted.
Every run that ends, committed, rolled back or cancelled, removes `runs/<commit>/backup` just before `run.json`. It is the work
folder of the run's captures and of the migration rehearsal, and a killed one leaves a plain dump of a database there. The rest
of `runs/<commit>/` stays. Everything else of the ending is done by then, and `run.json` says so (`ended`, with the answer the run
owes). When the folder cannot be removed (`capture_work_not_removed`) what the run left serving keeps serving and the run stays
unfinished; the next command that takes it up only removes the folder and `run.json` and gives that answer. It repeats nothing of the ending: no
drain, no service, no permit, no alert, no record, no prune.

That folder is readable by root only, so the deletion of a workspace cannot look into it. Before its first capture the run therefore
writes the **copies marker** `<LIWAN_CONTROL_STATE_DIR>/release-copies/<pool>.<commit>.json` (0644 in a 0755 directory, names only:
`{"databases": [...]}`, the databases of the tenants it captures) and removes it right after `runs/<commit>/backup`. A marker that
is still there means the folder may be too, and holds back the completion of a deletion of the workspaces it names
([tenant deletion effects](../../docs/operations/tenant-deletion-effects.md#the-copies-a-release-leaves)). A marker that cannot be
removed ends in `capture_work_not_removed` like the folder, and the log then names the marker. Do not remove a marker by hand while
its folder exists. A run captured by a tool older than the marker writes none.

A run that was killed, or whose `cp -al` failed, while it copied the files of a workspace leaves a partial `<filestore>.pre` that no
record names. After a kill its directories still belong to root, because `cp` gives a directory its owner last, so neither the Odoo
user nor a workspace deletion can remove it; a `cp -al` that exits with an error has already given them their owner. A run that
resumes replaces either kind. A run that is rolled back removes either kind before the worker starts, and again before the run ends,
then also under the name a workspace deletion gave it meanwhile (`<filestore>.pre.deleting-<request id>`): if it still cannot be
removed, the site serves and the run stays unfinished with `capture_work_not_removed`, and the log names the copy. A recorded copy,
which a rollback or `emergency-restore` needs, is not touched.

The first deploy has no previous release, so it skips the backup, the
stop and the snapshots, and a failure leaves the environment stopped in maintenance and halted. Every failure sends an alert
through `deploy/alerts.py`; when it is not delivered the log line carries the reason alerts gave (for example that no channel
is configured).

A resumed run in `opened` or later proves the candidate before it goes on: one request for `200` at `/favicon.ico` on the
published listener, and if the listener is down it starts only `proxy` with `--no-deps` and probes again (up to 10 seconds).
While the marker still exists it first fences the worker, stops it and drains its effects. When that drain cannot be proven it
waits up to 90 seconds for the worker unit, the effect units and the effect containers to end, logs by name what is left, and
continues the committed release anyway: customers are waiting for it. Then it brings the private services and the `proxy` up
through the `opening` gate and removes the marker. Only after the `200` does it continue: at `opened` and `committed` the next step grants the permit
and starts the worker, and at `cleanup` it re-grants the committed permit, which an earlier ingress failure may have
revoked. A run that cannot prove the `200` ends `RESULT: incomplete <commit> candidate_ingress_not_ready`: both fences
are held (the marker is written again, the permit revoked and the worker stopped), `run.json` stays at its phase and
nothing rolls back; the next run proves it again.

After the upgrade, one check is the accountant's, not the release's. From `liwan_hr_finance` version 19.0.1.1.0 the
salary payment settles only the marked net-salary lines. A payroll run that was posted but not paid before that version
carries no mark: its payment is refused, and it needs a controlled accounting review before anything is paid. The owning
note is `odoo-addons/liwan_hr_finance/migrations/19.0.1.1.0/README.md`.

## The canary tenant

A host with two or more tenants upgrades one of them first and touches no other until the candidate has proven itself on it.
The config file `/etc/liwan-release/<environment>.env` (not the shared env file) names it:

```
LIWAN_RELEASE_CANARY_TENANT=<tenantId>
```

The value is the `tenantId` of the tenant registry, not its database name. Choose a tenant that can best afford a bad
release (an internal one), and one that is enabled and has a host in the registry: the sign-in probe asks for that host. With fewer than two
tenants there is no canary step, the key may stay unset (a stale value is ignored) and a run is as it was before.

The order inside `upgrade` (phase `upgrading`, proxy down and marker set from the first line to the last):

1. `quiesce` resolves the canary from the tenant list and stores it in `run.json` (`canary`). With two or more tenants an
   unset key is `RESULT: refused canary_required`, an id the registry does not hold is `RESULT: refused canary_unknown` and a
   tenant the registry has suspended is `RESULT: refused canary_disabled` (its sign-in page could never pass the probe).
   Both are refusals before the snapshot, so the served release keeps serving. Like every refusal after `verified` they
   record the candidate in `failed.json`: fix the config, run `rollback` once, then start the job again.
2. After the release env and the checkout are activated, every other tenant database is closed
   (`ALTER DATABASE ... ALLOW_CONNECTIONS false` and its sessions terminated, under the backup hold). It stays as the
   snapshot left it until it is reopened or swapped back.
3. The canary tenant is upgraded (log guard and smoke, as every tenant), then the control roles, the control migration, the AI
   control tables and the catalog sync.
4. The candidate starts privately (`db`, the control services, `odoo`, `web`, `ai`, `guard`; never `proxy`) and the probe runs.
5. When it passes, inside the same phase, the services stop, each remaining tenant is
   reopened and upgraded in order, and the run goes on with `starting` as before.

The probe has three parts, run in this order. Each part passes only when its command exits 0 and prints its marker on a line
of its own; a non-zero exit, a timeout or a silent success is a failure. The scripts print markers and the names of what failed,
never a value, and the release logs only those lines.

| Part | What is read | Fails when |
| --- | --- | --- |
| Sign-in page | `docker compose exec -T web node -e <script> <tenantId>` (30 second guard): inside `web` the script finds the canary's host and revision in the tenant registry, then asks Nitro itself, on `127.0.0.1:3000`, for `/login` with that host, the proxy token and the revision | the tenant is not enabled in the registry, no answer within 20 seconds, a status other than `200`, a content type other than `text/html` |
| Authenticated API read | `deploy/odoo/canary_probe.py` piped into `odoo shell` on the canary database (like the upgrade smoke; the file comes from the candidate's checkout, 300 second guard): the answer of `GET /api/v1/me` (`dump_me`, the route's own serializer) for the first active internal user, read as that user | the tenant has no active internal user, the answer is not that user, any exception |
| Cron heartbeat | the same script queues `liwan_core.ir_cron_liwan_login_code_purge` with `ir.cron._trigger()`, commits, and reads `ir_cron.lastcall` every 2 seconds for at most 90 seconds; the running cron worker moves it only after it finished the job | the job is missing or inactive, `lastcall` does not move within 90 seconds, any exception |

Where a failure leaves the host:

| Failure point | Reason | Host left in |
| --- | --- | --- |
| key, ring, allowlist, previous env check | `canary_required`, `canary_unknown`, `canary_disabled`, `secret_ring_invalid`, `platform_allowlist_invalid`, `previous_env_unrenderable` (`refused`, 2) | the old release serving |
| canary upgrade, log guard or smoke, control migration, AI control tables, catalog sync | `upgrade_failed`, `upgrade_log_rejected`, `upgrade_smoke_failed`, `control_migrate_failed`, `ai_control_initialization_failed`, `catalog_sync_failed` (a module the stored subscriptions have not listed included, step 7) | rolled back; the other tenants were never upgraded |
| private start of the candidate | `health_check_failed` | rolled back; the other tenants were never upgraded |
| probe | `canary_probe_failed` | rolled back; the other tenants were never upgraded |
| remaining tenants, after the probe passed | the failing step's reason | rolled back, every database swapped back |
| a crash anywhere in `upgrading` | none: the resume rolls back | rolled back, as for any run in `upgrading` |

The rollback is the ordinary one ("What a run does"): it swaps every database and filestore back and reopens each database,
the closed ones included, so no tenant stays closed. `canary_probe_failed` ends as `RESULT: rolled back canary_probe_failed`,
exit 4, with a `deploy_failed` alert.

## The snapshot grace period

A release that proves bad after customers wrote to it cannot be rolled back by `rollback` (it refuses a run that reached
`opened`). To leave a way back for the first hours, the commit step keeps the pre-upgrade snapshots instead of dropping them.

```
LIWAN_RELEASE_SNAPSHOT_GRACE_HOURS=24
```

| Value | Meaning |
| --- | --- |
| unset or empty | 24 hours |
| `0` | the snapshots are dropped at the commit, as before the grace period existed; no record is written and `emergency-restore` has nothing to restore |
| a whole number, 1 to 720 | that many hours after the release opened (the `at` of `served.json`) |
| anything else | `RESULT: refused invalid_snapshot_grace` in `prepare`, before anything stops; nothing is recorded, so fix the key and run the job again |

What is kept: every `liwan_pre_*` snapshot database of the run (each tenant and `liwan_control`), every `<filestore>.pre` copy, and
the previous release's checkout, images and env. `cleanup` writes `<pool state>/grace.json` (atomic) with the commit and ref
that was applied, the `previous` record, `previousReleaseEnv`, `tenants`, `snapshots` (database oid and filestore inode),
`access` (owner and grants), `copiesToken` (the mark of the places that hold the copies, "A copy that is not settled"), `committedAt` and `expiresAt`. The snapshots are kept only when the free space on
`LIWAN_RELEASE_DISK_PATH`, with them kept, still covers the disk requirement of the next release (the check of `prepare`:
1.5 times the snapshots plus the capture of the largest database); otherwise they are dropped at the commit and the log says
`the snapshots are dropped at the commit: <free> bytes are free with them kept, the next release needs <required>`. The
choice is journaled once in `run.json` (`keepSnapshots`), so a resumed cleanup repeats it. The prune keeps the previous
release's checkout, images and records for as long as `grace.json` exists.

When they are dropped:

| Event | What happens |
| --- | --- |
| the grace period ended, and the next `run` starts (a run with nothing to do included) | the snapshots and the record are dropped before anything else of the run, unless a run is unfinished |
| the next release is prepared | whatever is kept is dropped before the disk check, because that release takes its own snapshots under the same names; a refusal after that point does not bring the snapshots back |
| `release.py prune-snapshots --environment <env> [--pool <id>]` | the snapshots are dropped when the period has ended; inside it the command says `nothing to do: the snapshots of <commit> are kept until <time>` and drops nothing. It refuses `run_unfinished` while a run is unfinished |
| an emergency restore | the snapshots become the live databases and the record is deleted |

Dropping touches only the snapshot databases and filestore copies, never a live database, so a tenant deleted inside the period
does not block it: the deletion already removed that tenant's own copies, by name. A copy that is not dropped and not shown to be gone moves to a list of
its own ("A copy that is not settled"), and the record goes. Inside the period (a new release is prepared) the first copy that is there and cannot be dropped ends the
run before anything stops and the record stays, so that an emergency restore stays possible while nothing was dropped; and a database service that cannot be asked ends it with nothing changed.
The record is deleted after the snapshots are dropped, so a crash between the two leaves a record whose snapshots are gone:
`emergency-restore` refuses it (`grace_snapshots_missing`) and the next drop clears it. `status` lists the record of every pool under
`grace` (`commit`, `previous`, `snapshots`, `committedAt`, `expiresAt`), or `null`, or `{"invalid": "<why>"}` for a damaged one. A pool
whose state records nothing at all shows `{"unknown": "<pool state> records no release"}`: no release ran there yet, or the disk of the state
is not mounted, so nothing says whether snapshots are kept.

### The hourly prune

`liwan-snapshot-prune@<environment>.timer` starts `liwan-snapshot-prune@<environment>.service` at minute 40 of every hour, which runs
`release.py prune-snapshots --environment <environment>` as root. Without it an ended period removes nothing until somebody runs the
release command again, and until then the copies hold every workspace as it was before the upgrade, one deleted since included. With it
a copy goes within an hour of the end of its period while the host is up; a start missed while it was off runs at the next boot.

**Installation.** `bringup.py --environment <environment> --apply` installs the two template units from `deploy/control-plane/` and enables
the timer (row A6.8 of the bring-up guide, item `snapshot-prune-timer`). A release does not. A host that already runs needs it once, after
a release that contains these files is served. The units read the release config of their instance and need no env file. The
only credentials the prune uses are the `LIWAN_ALERT_*` channels of that config, for the alert of "A copy that is not settled".

| Outcome of the unit | Exit | `RESULT:` line |
| --- | --- | --- |
| the period ended and every copy is dropped | 0 | `pruned the snapshots of <commit>` |
| no release is recorded: none ever ran, or the pool state is not there (its disk is not mounted); nothing was looked for | 0 | `nothing to do: <pool state> records no release` |
| the last copies that were not settled are gone now, and nothing else is kept | 0 | `pruned the unsettled copies of earlier releases` |
| nothing is kept, or the period still runs | 0 | `nothing to do: no snapshots are kept`, `nothing to do: the snapshots of <commit> are kept until <time>` |
| a release, a rebuild or another prune holds the lock | 0 | `nothing to do: another run holds the lock` |
| a run is unfinished; the unit shows failed every hour until it ends | 2 | `refused run_unfinished` |
| the unfinished `run.json` was written by the previous driver ("Refusals of the fence") | 3 | `halted run_journal_unsupported` |
| no release config, or one the command refuses | 2 | `refused missing_config`, for example |
| `grace.json` or `unsettled-copies.json` is damaged; nothing is dropped ("A damaged grace record") | 2 | `refused grace_record_invalid`, `refused unsettled_copies_invalid` |
| a copy is not settled ("A copy that is not settled"); every other copy is dropped, and the next hour looks at it again | 4 | `failed snapshot_grace_drop_failed` |

**An unfinished run fails the unit on purpose.** The copies stay past their period and the work folder of the run may hold an
unencrypted dump, so somebody has to end the run. The line before the result (`journalctl -u 'liwan-snapshot-prune@*'`) names the commit
and the phase of the run, whether the kept snapshots are past their period and when it ended or ends, and the state of the run: interrupted,
halted (fix the cause first), done except for the removal of its work folder, or a rebuild that waits for the operator's restores. It ends
with the complete commands that work in that state: `run`, or `rebuild` for a rebuild, unless the run halted, and `rollback` unless the release
had opened.

**The lock.** The prune takes the lock of the release command, normally for seconds, and up to 90 seconds longer while an alert waits for a mail
relay or Telegram that does not answer; `TimeoutStartSec=900` ends one that hangs. A `run`
that starts in that window answers `nothing to do: another run holds the lock` and exits 0, so the job is green and **nothing was
released**: read the result line and trigger the job again. `rollback` and a second `prune-snapshots` answer the same. `rebuild`, `settle-copy` and
`emergency-restore` are refused `lock_held` (exit 2) and change nothing: start them again. In the other direction, a prune that meets a
running release does nothing.

**The clock.** `expiresAt` is compared with the host's wall clock, and nothing corrects for a clock that jumps. A clock that
jumps forward past `expiresAt` ends the period early: the next prune drops the copies for good, and `emergency-restore` is no longer
possible. One that jumps back keeps them longer by the size of the jump.

### A copy that is not settled

**How a copy is known.** Each copy has a number in the record: the oid of a snapshot database, the inode number of a `<filestore>.pre` folder. Each place
that holds copies has a mark: the run chooses one random token, saves it as `copiesToken` in `run.json` and `grace.json`, and writes it at the end of `quiesce`, before any
copy is made and before anything but the worker stops. In `filestore/` the mark is an empty file `.liwan-copies-<token>`; in the tenant and the control cluster it is
a row of `public.liwan_release_copies` in the database `postgres`, with the system identifier of the cluster beside it: a cluster made anew and filled from a dump carries the
row and does not show the token. A run that cannot write it ends there (`copies_token_not_written`).

- **Dropped:** the copy has its number and its place shows the token. (A record of releases 22 to 27 has no token; there the number is enough.) A folder that a workspace deletion renamed to `<filestore>.pre.deleting-<request id>` is found by its number too.
- **Gone:** nothing has the name in a place that shows the token, and for a database nothing unknown has its number: only the live database of the workspace, or one that is known to be something else (below).
- **Not settled:** everything else. "Not found" is not "gone": a disk that is not mounted, a link that leads elsewhere or a database service on an empty volume shows nothing either.

A rollback and `emergency-restore` compare the number alone, so a deleted mark never stops them.

**What happens to one.** It moves from `grace.json` to `<pool state>/unsettled-copies.json`, and every `run` and every hourly prune looks at it again: a disk that comes back settles itself.
It refuses no release, and a `run` with nothing to do stays green; the hourly unit fails with `snapshot_grace_drop_failed` until the list is empty. The log and `status` (`unsettled`) print its id and
the complete `settle-copy` command. An entry never touches what `grace.json` or `run.json` names: when a newer copy has the name, or was given the freed
number, the entry waits until that one is dropped, and by itself it fails nothing.
One case ends a release, before anything stops: something that cannot be removed at a name the release needs. That is a copy that is there and cannot be dropped, or anything
but a folder (a link, a file) at a `<filestore>.pre`, recorded or not. Something else at such a name, a folder or a database, is left alone by `prepare` and replaced by the snapshot of that release.

**Who is told.** The owner, once, when a copy enters the list: a `check_failed` alert of the check `kept_copies` at the end of the `run` or prune that listed it, one for all the copies that entered in that command. It
names the environment, the pool, how many copies and their ids (the first 20). An entry gets the field `announced` once a channel delivered the alert, and is not told again. A failed delivery is logged and
changes neither the list nor the result of the command. What a killed command or a failed delivery left untold is told by the next `run` or prune, so a command killed between the delivery and the
field repeats one alert. While the field cannot be written (a full disk, for example) or an alert is ended by its ceiling of 90 seconds after one channel delivered, every `run` and every hourly prune sends the
alert again: the log says why, and the repetition ends with its cause. An alert that one of two channels delivered counts as told; the log names the other channel.

**Who acts.** Always the operator of the host: the log of the unit, the log of the release and `status` say what to do.

| Case | What to do |
| --- | --- |
| The disk is not mounted, a link is broken, the wrong database service runs | Put it right: mount the disk, repair the link, make `filestore` a real folder again. When the data folder was moved, link the old path to the new one (`ln -s <new folder> <old folder>`). The next hour settles it. When only the unit fails and the same command by hand works, the volume lies under `/home`, `/root` or `/run/user`, which the unit cannot see (`ProtectHome`): move it elsewhere |
| 1. The disk or the cluster was lost, replaced or made anew | Dispose of the old one (wipe a retired volume: its copies and every live workspace are still on it), then `settle-copy` |
| 2. The record is from releases 22 to 27, which wrote no token, and the copy is gone: its workspace was deleted in that one period, or an old drop was interrupted | List the copies by hand (step 2 of "A damaged grace record"), then `settle-copy`. Once per host |
| 3. Something else has the name, for example after `rsync` or `cp -a` of the data | The log prints the command that removes it, unless a record names it. Run it when nothing needs the thing, or leave it to the next snapshot. The entry then clears itself where the token is shown; elsewhere `settle-copy`. The same for a copy that has its number in a place without the token, or a snapshot database that was renamed by hand: remove it, then `settle-copy` |
| 4. The copy is there and cannot be dropped (permission, disk error, a database that refuses) | Fix the cause; the next hour drops it. `settle-copy` is refused while it is there |

```sh
python3 -B /opt/liwan/current/deploy/release/release.py settle-copy --environment <env> --pool <id> --copy <id of the copy> --note '<what was done with the copy>'
```

**`settle-copy`** says that this one copy was disposed of by hand. It removes nothing and no timer runs it. It writes
`<pool state>/settled-copies/<id>.<UTC time>.json` first (the entry, the time, the user, the note and what a last look found; the release never removes it), then takes the entry off the list and ends as
`RESULT: settled <id>`, exit 0. A command that was killed in between is repeated. It cannot check a disk that is not there: the note is your word for it.

| Refusal of `settle-copy` (exit 2, nothing changed) | When |
| --- | --- |
| `copy_not_listed` | the list has no such id; a copy that `grace.json` still names is not in it |
| `copy_still_there` | its number is still found and no other record names that thing. For a database under any name but that of the live database of its workspace, unless the database that has the number is known to be something else |
| `copy_name_taken` | something else has the name and no record names it: find out what it is, then remove or rename it |
| `copy_not_checked` | the database service does not answer, or the folder gives another error than "not there" (a link in its place is one) |
| `copy_required`, `note_required`, `copy_not_allowed` | `--copy` is missing; `--note` is missing, empty or longer than 200 characters; one of them was given to another command |
| `run_unfinished`, `lock_held` | a run has to end first; another command holds the lock |
| `unsettled_copies_invalid`, `grace_record_invalid` | the list or the grace record is damaged: "A damaged grace record" |

**A database with the number of a copy and another name.** The oid of a database is given once in a cluster, but a cluster made anew gives the same oids again, so
the database that has it can be a workspace of today. Some are known to be something else: the control database, a workspace the tenant registry lists and has not retired, a copy that `grace.json` or `run.json` names with that number, and a database the product makes
for itself (`postgres`, `liwan_ai`, the templates, the demos, the copies of `deploy.restore`, the rehearsals of the control migration). Such a one is ignored, the entry is judged by its place, and `settle-copy` accepts it. Any other one
may be the copy, renamed by hand, back to the name of its deleted workspace for example, also where no token is shown, as with a record of releases 22 to 27: the log says `a database
with the recorded number has another name`, and `settle-copy` is refused `copy_still_there`. `SELECT datname FROM pg_database WHERE oid = <identity of the entry>` in the container the log names shows its name. Remove it only when it is the copy.
When the registry is missing or cannot be read the refusal stays: repair the registry first.

**What the mark does not show.** A volume backup made between the mark and the copies, put back later, has the token and no copy, and reads "gone": the copies are on the volume that was taken out of use. Wipe it like any retired volume.
The same holds for a `filestore/` copied file by file to another disk without its `.pre` folders, for example with `rsync --exclude='*.pre'` inside the grace period: the token file goes along, so the copies read "gone",
and the real ones stay on the old disk. Wipe that disk too.
Mount a separate disk at the data folder or at Docker's data root, not at the `filestore` folder itself: that layout is not supported.

**A link inside the pool state.** `<pool state>/runs` must be a real folder: behind a link to a disk that is not mounted the work folder of a run looks removed. The next release is refused `release_state_untrusted` until it is one; a missing folder is fine.

**A database service that dies while it copies.** When PostgreSQL itself is killed during a snapshot (a power loss, or the container runs
out of memory), it can leave a folder `base/<number>` in its data directory that belongs to no database. It holds the files of a workspace that
were copied so far. PostgreSQL never removes it, and no command of the release sees it. After such a crash compare the numbers under `base/`
with `SELECT oid FROM pg_database` of the same service: a number that is missing there, while no `CREATE DATABASE` runs, is such a folder. Remove it
as root only while the service is stopped and after a backup of the volume.

### A damaged grace record

`refused grace_record_invalid` means that `<pool state>/grace.json` is not JSON, or that one of its fields is missing or is not what the
release wrote; the log names the file and the fields. The release writes the file whole, so somebody or something changed it. Until it is
repaired or removed nothing is dropped or restored and no newer release is applied; `status` still shows the rest of the pool.
`refused unsettled_copies_invalid` says the same of `<pool state>/unsettled-copies.json`, except that `rollback` and `emergency-restore` do not read that file, and in `cleanup` the run ends as `incomplete`.

**Repair it** when the damage is known: put the lost value back. `expiresAt` is `committedAt` plus the configured hours, both with a time
zone, such as `2026-12-13T10:00:00+00:00`.

**When it cannot be repaired**, first make sure that the disks are mounted and the database services are the right ones, because the
lists below cannot tell a copy that is gone from one they do not see. Then drop the copies by hand and then remove the file. `emergency-restore` is not possible any more after that, so be
sure that the served release stays. As root:

1. `status` must show `run` as `null`: the copies of an unfinished run are what its rollback needs.
2. List the copies: the snapshot databases of the tenants, that of the control database, and the filestore folders. `LIWAN_RELEASE_PROJECT` and
   `LIWAN_RELEASE_ODOO_DATA_DIR` are keys of the release config.

   ```sh
   docker exec <LIWAN_RELEASE_PROJECT>-db-1 psql -U postgres -d postgres -Atc "SELECT datname FROM pg_database WHERE datname ~ '^liwan_pre_[0-9a-f]{16}$'"
   docker exec liwan-control-control-db-1 psql -U liwan_control -d postgres -Atc "SELECT datname FROM pg_database WHERE datname ~ '^liwan_pre_[0-9a-f]{16}$'"
   ls -d <LIWAN_RELEASE_ODOO_DATA_DIR>/filestore/*.pre
   ```

3. Drop every database the first two commands listed, each in the container that listed it: the same `docker exec ... psql ... -d postgres` with
   `-c "DROP DATABASE \"<name>\" WITH (FORCE)"`. Remove every listed folder with `rm -rf -- '<folder>'`.
4. Repeat step 2; it lists nothing. Then `rm <pool state>/grace.json`. The next `prune-snapshots` answers `nothing to do: no snapshots are kept`.

**The damaged file is `unsettled-copies.json`.** The same steps, with one exception while the period of `grace.json` runs: its copies are what `emergency-restore` needs, so leave them. They are `<database>.pre`
for each tenant under `snapshots` of `grace.json`, and the databases this prints, from `/opt/liwan/current`:

```sh
python3 -B -c "import json, sys; from deploy.release.databases import snapshot_name; print(*map(snapshot_name, json.load(open(sys.argv[1]))['snapshots']), sep='\n')" <pool state>/grace.json
```

Drop the others and remove `unsettled-copies.json`, not `grace.json`.

## Emergency restore of a committed release

```sh
python3 -B /opt/liwan/current/deploy/release/release.py emergency-restore --environment production --release <commit|tag>
```

**When to use it.** A release is committed and served, customers have written to it, and it is wrong in a way no forward fix
can wait for (data corrupted by the upgrade, a tenant that cannot sign in after the migration). It is the last resort, not a
rollback: it throws away the work of every customer since the commit. Fix forward when you can. `rollback` is still the command
for a run that did not reach `opened`.

**What is lost.** Everything written since `committedAt` of `grace.json`: every tenant's database and filestore, and the
control database (subscriptions, payments recorded, tenants and invitations created since). The command logs this before it
touches anything: `WARNING: restoring <previous> discards everything written since <committedAt>: the data of every tenant and
the control database (subscriptions, tenants created since). It cannot be undone.` Export or copy what must survive before you run
it. The live databases are dropped by the swap and the release being left keeps no copy.

**It cannot be started by accident.** `--release` is required (`release_required` without it) and must be the commit or the
tag of the release whose snapshots are kept, which is the release being left, not the one restored.

**Refusals.** Each is a `RESULT: refused <reason>` (exit 2). None stops a service of the site or swaps or writes a tenant's data.
The tenants of the snapshots are compared with the tenant registry twice: before the shared worker is touched, and again once the
backup hold is taken and the worker has stopped, because a workspace deletion can finish during those two waits (up to 600 and 310
seconds). The second comparison refuses the whole restore for the same reasons as the first. That refusal, a worker that does not
drain and a failed database role check come after the shared worker was stopped: the command then gives it its permit back and starts
it again. Every other refusal comes before the worker is touched. Any other failure before the rollback starts gives the permit back
too. When the worker does not start again, the command ends with that error (`RESULT: failed worker_not_ready`, for example) and the log line
`the emergency restore stopped before the rollback started: <reason>` holds the refusal and the tenant ids.

**The worker did not come back.** The committed release keeps serving, `run.json` does not exist, and the jobs of the shared worker
wait. What to do depends on `ls -l /var/lib/liwan-release/worker-permit`:

- **The permit is there** (the worker did not start or did not stay up): read `journalctl -u liwan-shared-worker`, fix the cause, then
  `systemctl start liwan-shared-worker` and check `systemctl is-active liwan-shared-worker`.
- **The permit is missing** (writing it back failed, `RESULT: failed fence_persistence_failed` with the path in the log, or the
  command was killed after it had revoked the permit): `systemctl start` starts nothing, because the unit requires the file, and still
  exits 0. Never write the file by hand. `run` for the served release and `rollback` both answer `nothing to do` and write no permit,
  and `emergency-restore` is refused at its first comparison, before it touches the worker, when a tenant was deleted or created
  since. Fix the disk first when the write failed. The way back is a release with a newer tag: its run writes the permit when it
  commits, and also when it is rolled back, or cancelled after `prepare` had finished. One that is refused earlier writes none. Preparing it drops the kept snapshots.
  Running `emergency-restore` again also writes one, but only by restoring, with the loss described above, or by being refused after
  the worker was stopped: use it only when you still want the restore.

| Reason | Cause |
| --- | --- |
| `release_required` | no `--release` (`release_not_allowed`: the flag was given to another command) |
| `no_grace_record` | the pool has no `grace.json`: the period is 0, the disk was short, it was dropped, or no release was applied since. When the log says that the pool state records no release, nothing is known about kept snapshots: mount the disk of the state and run the command again |
| `grace_release_mismatch` | `--release` is neither the commit nor the tag of the record |
| `grace_expired` | `expiresAt` has passed |
| `grace_record_invalid` | `grace.json` is damaged; see "A damaged grace record" |
| `run_unfinished` | `run.json` exists; finish it with `run` or `rollback` first |
| `halt_record_present` | `halted.json` exists; fix the cause and run `rollback` first |
| `tenant_created_since` | the registry holds a tenant the snapshots lack; its database would be swapped away while its registry entry stayed. Found by either comparison; the log names the tenant ids |
| `tenant_deleted_since` | the snapshots hold a tenant the registry no longer lists (deleted since the commit); the swap would bring it back, crons included, while the control database returned to before its deletion. Found by either comparison, so also for a deletion that finished while the command waited; the log names the tenant ids |
| `tenant_registry_unavailable`, `invalid_tenant_registry` | the registry file is not there although the snapshots hold a tenant (its disk is not mounted), the registry could not be read (the log says so when its listing did not answer within 10 seconds), or holds an invalid entry, at either comparison: nothing proves that no tenant was deleted since. Fix the registry, then run the command again |
| `backup_in_progress`, `worker_drain_timed_out`, `worker_drain_uncertain` | a capture, or a `deploy.restore` `prepare`, `upgrade` or `discard`, still ran after 600 seconds, or the shared worker did not drain: both waits are made before the restore starts, so the site keeps serving, the worker gets its permit back and nothing is changed. Wait for the backup, the restore command or the worker, then run the command again |
| `lock_held` | another run holds the host or the pool lock; unlike the other commands, which answer `nothing to do`, the restore is refused (exit 2) so that it never looks done |
| `grace_snapshots_missing` | a snapshot database or filestore copy the record names is not there as it was recorded, or could not be checked; the log says which |
| `bound_databases_unreadable` | the record was written before it held the registry's bound database list (the previous tool version), and the registry cannot be read to supply it: fix the registry (`tenant_registry_unavailable`), then run the command again |

**What it does.** It builds a run from the record, takes the backup hold and drains the worker (the two waits that can refuse),
compares the tenants with the registry again,
drops the 24-hour demos (no registry entry binds them, so a live one would fail the database role check that follows; they stay
dropped if that check refuses, and one that cannot be dropped ends the command as `RESULT: failed demo_drop_failed`, exit 4, with
the site serving and the permit given back), and then takes the rollback path, so everything `rollback` does applies: the
backup hold is taken, the maintenance marker is set, the worker is fenced and drained, the services stop, every database and
filestore is swapped back and its owner, grants and isolation are restored, the previous release's env, checkout, Odoo config and
shared compose file are put back, and the previous release starts in private and then behind its proxy. Once the data and the
files are back, `served.json` is rewritten to the previous release and `grace.json` is deleted. The ending writes
`failed.json` for the release it left (`emergency_restore`), so the next `run` answers `nothing to do: <commit> failed before
(emergency_restore)` (exit 3) instead of applying it again, sends a `deploy_failed` alert (it fires on success too: the restore is a rollback of a committed release, and the operator
should be told) and ends
`RESULT: rolled back emergency_restore` (exit 4, like any rollback). The job stays red until a newer candidate exists or `rollback`
clears `failed.json`.

**If it fails half-way** the command halts like any rollback: `RESULT: halted <reason>` (exit 5), maintenance on, no permit,
`halted.json` and `run.json` (phase `rolling_back`, `emergency: true`) kept. Fix the cause and run `rollback`: it finishes the
restore, swaps nothing twice and does the same ending. Until then `run` answers `halted`.

**The roles release.** Rolling back across the release that introduced the control database roles is one-way ("Control database
roles"): the previous build connects as the superuser. If the release being left is that one or later and the previous release is
older, put the superuser URL back in the control env file and `/etc/liwan/shared-worker.env` before you run the command, or its
private start of the previous release fails and halts. The same holds for the Odoo secret ring ("Odoo secret keyring cutover"):
keep `LIWAN_INBOX_SECRET_KEY` while a restore is possible.

**After it.** Tell the tenants what was lost and from when. Check `status` (`served` is the previous release, `grace` is `null`),
look at the alert, find why the release was bad, and fix it before the next candidate: nothing else prevents the same release from
being tagged again. A new release takes new snapshots as usual.

## Odoo secret keyring cutover

1. Verify the served release is `release/19.0.1.0.19`. If it is older, stop: first upgrade to that pre-keyring
   baseline with `LIWAN_INBOX_SECRET_KEY`. Do not jump across the frozen Inbox and Payments migrations below that
   tag with the new code or ring configuration.
2. Set `LIWAN_SECRET_KEYS` to `k1:<original master key>` and `LIWAN_SECRET_KEY_ID=k1` in the shared env file.
   The release checks the ring's shape in `prepare`, before anything stops, and refuses `secret_ring_invalid`; compose's
   quiet preflight refuses missing inputs. Never print key values. Keep `LIWAN_INBOX_SECRET_KEY` unchanged until commit and verification. Rollback uses the
   same shared env file, and only the old image needs that assignment to open its restored database.
3. Before downtime, verify the SQL logging prerequisite for the candidate's re-seal and upgrade smoke. Fresh
   PostgreSQL 16 volumes grant it at bootstrap. On an existing volume, follow the [rotation prerequisite](../OPERATIONS.md#rotate-odoo-stored-secret-keys)
   if the privilege is missing. Run the following over the same connection path as Odoo for each target database, as
   the real login role `odoo` (not a superuser using `SET ROLE`). Use the normal protected password source, not a
   password on the command line. Replace `tenant_pg_host`, `tenant_pg_port`, and `db` with the target connection values:

   ```sh
   psql -X -w -v ON_ERROR_STOP=1 -h "$tenant_pg_host" -p "$tenant_pg_port" -U odoo -d "$db" <<'SQL'
   SET log_transaction_sample_rate = 0;
   BEGIN;
   SET LOCAL log_min_error_statement = 'panic';
   SET LOCAL log_min_duration_statement = -1;
   SET LOCAL log_statement_sample_rate = 0;
   SELECT session_user = 'odoo' AND current_user = 'odoo'
      AND current_setting('log_statement') NOT IN ('mod', 'all')
      AND current_setting('log_min_error_statement') = 'panic'
      AND current_setting('log_min_duration_statement') = '-1'
      AND current_setting('log_statement_sample_rate')::numeric = 0
      AND current_setting('log_transaction_sample_rate')::numeric = 0 AS logging_protected \gset
   \if :logging_protected
   \echo Odoo statement logging preflight OK
   \else
   DO $$ BEGIN RAISE EXCEPTION 'Odoo statement logging preflight failed'; END; $$;
   \endif
   ROLLBACK;
   SQL
   ```

   Require `Odoo statement logging preflight OK` and a zero exit before downtime. The preflight disables transaction
   sampling before `BEGIN`, verifies that it stayed at zero and checks the three transaction-local settings. It refuses
   an effective `log_statement` of `mod` or `all` and does not change ordinary Odoo logging.
4. **Before starting the release driver**, hold automatic release triggers, drain writes, and stop shared Odoo and
   all old writers, including cron, OAuth refresh, one-off Odoo jobs, and external workers. Prevent them from
   restarting or reconnecting independently. Drain any pooler sessions. From the `postgres` maintenance database,
   run this as the cluster administrator for every target tenant database and record **zero rows**:

   ```sql
   SELECT pid, usename, application_name, state
   FROM pg_stat_activity
   WHERE datname = '<target tenant database>' AND pid <> pg_backend_pid();
   ```

5. Start `release.py run --environment <env>` only after that proof. Keep the old writers fenced for the whole run.
   Before service startup, allow only release-owned connections: backup readers, snapshot administration from
   `postgres`, and the candidate upgrade, smoke and canary probe sessions. Leave service start to the driver, including a restored
   old image on rollback.
   The driver does not enforce the source-tag or session gate. It runs snapshot and upgrade without pausing, and
   snapshot reopens each database with `ALLOW_CONNECTIONS true`; neither step replaces the writer fence.

## The fence during a release

Two fences keep a candidate from taking a write, or the shared worker a charge, before the release is durable: the pool's
maintenance marker in front of every request, and the worker permit in front of the worker. What is seen, in order:

| While | What the edge answers |
| --- | --- |
| the marker exists and a `proxy` that carries the gate is running | On every tenant, restore and relay host, on the payment webhook host and on the vendor console host: the Arabic text `نحدّث النظام الآن، عُد بعد دقائق.` with `503`, `Retry-After: 60` and `Cache-Control: no-store`, before any upstream is contacted (no guard, web, Odoo, control API or relay is reached and no rate-limit budget is spent). A restore host outside `LIWAN_RESTORE_ALLOW` and a console address outside `LIWAN_ADMIN_ALLOW` still get their `404` first. The signed release proof route answers the same `503`, so a run that fetches its proof in this window is refused `staging_proof_missing` and can be started again. |
| the old `proxy` is stopped and the candidate one not yet started (the snapshot, the upgrade and the private start) | Nothing: the published port has no listener. A client that reaches the host directly sees a failed connection; one behind an outer edge (the Openship edge on staging) sees that edge's error answer, a `502`. |
| the candidate `proxy` runs in `opening`, until `opened` is written | The same `503` with its headers, which `probe_ingress` requires before `opened`. |
| the marker is gone | The new release. Open WebSocket and SSE connections were cut by the proxy stop and must reconnect, and an upload in flight must be sent again. |

From the second release that carries the gate onward, the `503` starts when the marker is persisted, just before the old
`proxy` is stopped. In the first release on a host the served proxy predates the gate and does not show it for those
moments ("First rollout of the fence"). On the tenant site an upstream connection error outside the window keeps its own
status (`502`, `504`) with an empty body, so a real outage is told apart from the maintenance answer by its headers. The
`handle_errors` block that answers it also removes Caddy's `http.log.error` line for that failure: a real outage leaves
only the access log's `502` entry, so do not conclude that the proxy logged nothing.

The shared worker has no permit from the end of step 2 until step 9 writes it, and none again from the start of a rollback
until the previous release is verified. Renewals, dunning, notices, refunds, invitation mail, provisioning and the other
lifecycle effects wait for it and then run in order; nothing is lost. A charge or a job admitted when the permit was
revoked is finished, not aborted; the worker then exits cleanly. `systemctl is-active liwan-shared-worker` prints `inactive`
for that whole time, and the service health view shows `shared_worker` and `commercial_scheduler` stale after their
thresholds, with the `service_down` and `service_recovered` messages that brings.

A reboot. While no permit is on disk systemd does not start the unit at all, so a reboot before `committed`, or in a
rollback before its ending, leaves the worker fenced. One residual window exists: a rollback that already wrote its permit
(phase `rolled_back`) and was cut off before the run was cleared leaves that permit on disk, and a reboot then starts the
worker on it. The re-fence begins only when the release resume runs: it revokes that permit, drains the worker and verifies
the previous ingress again before it writes a new one. Until then the worker runs on the restored data, the same state as a
normal reboot after a completed rollback, because the swap is never repeated.

What the probes prove: `probe_ingress` reaches the Docker-published listener directly, with the Host and TLS name of the
prospect host, so it proves the candidate proxy's gate and, on a rollback, that the previous edge, guard and web answer
`/favicon.ico` with `200`. It does not go through DNS or the outer edge and proves nothing about a tenant host, a database
or a business route. The public path stays with `edge_check.py` ("Edge check"): run it after a release has reopened, because
in the window it fails on the `503` or on the missing listener.

## The backup fence

The 30 minute `liwan-tenant-backup.timer` and a release both act on the same databases, and a release closes, copies and swaps
them. They meet through one directory, `/run/liwan-backup-locks` (`LIWAN_BACKUP_LOCK_DIR` overrides it for a caller that is not
root; it is created `0700`, never under `/tmp`, and a directory that is not owned by the caller or is group- or world-writable is
refused). `liwan-tenant-backup.service` provides it (`RuntimeDirectory=liwan-backup-locks`, `RuntimeDirectoryPreserve=yes`), and the
release creates it when it is absent. For each database there is a `<db>.hold` file: a capture takes it shared and non-blocking, then
its own `<db>.lock`; a release takes it exclusive. `flock` dies with the process, so a killed release or capture never leaves a
hold behind.

The release's own captures (step 4) run after it holds the databases, so they skip the shared step. They cannot be told to skip it:
the release passes the open `<db>.hold` file to the child (`LIWAN_BACKUP_RELEASE_HOLD_FD`), and the child goes on only if a
non-blocking exclusive `flock` on that descriptor succeeds and the descriptor is the current hold file. That succeeds on the release's own
open file, which the child shares, and on nothing else: a caller that sets the variable or opens the file itself meets the hold like any
capture, and one that finds nobody holding it simply takes the hold itself. The child still takes the exclusive `<db>.lock`.

- **A capture that meets the hold** writes nothing (no staging, no upload, no manifest), prints `backup_pipeline: held by a release: <db>`
  on stderr and exits `75`. The timer run counts it as skipped: no `backup_failed` alert and no effect on its exit code. The next
  run captures; the freshness check still reports a tenant that stays without a new artifact past the one hour RPO. A held daily
  capture is owed, for tenants and for the control plane alike: the tenant run leaves a marker (`<work root>/daily-held/<tenant>`), the control-plane
  script one in its state directory (`daily-owed`), and the next run that is not held takes the daily.
- **A release that meets a running capture** (at the start of `captured`, after the role check and before its own captures) takes all
  the databases or none: it retries each second for `BACKUP_HOLD_WAIT_SECONDS` (600, `deploy/backup/lock.py`; unmeasured: a
  staging drill is to time a real dump), then drops what it took and refuses `backup_in_progress`. Nothing is stopped, the worker is started again and the
  candidate is recorded in `failed.json`, as for `worker_drain_timed_out`.
- **Terminating sessions** (the snapshot's and the rollback swap's `pg_terminate_backend`) runs only on a database the process holds, checked
  just before each statement; a hold file that was deleted or replaced stops the run as `backup_hold_lost` before any session is touched.
- **Resume.** A new process holds nothing: `snapshotted` takes the hold again before it closes a database, and a rollback takes it again before it
  stops a service. A capture, or a `deploy.restore` `prepare`, `upgrade` or `discard`, still running after the bound halts the run as `backup_in_progress` with the marker on; it never kills the dump.
- **Release of the hold:** when the journal records `opened` (nothing of the run touches a database after that), and on every other exit
  (committed, refused, rolled back, halted) in `finish`, before the alert about unsettled copies and the result line. An exception that skips
  `finish` meets the `finally` of `run_pools` (command `run`) or of `main` (every other command).

- **What protects `liwan_control`.** The same hold covers the control database only when the control-plane backup runs as root on the release
  host with the default lock directory (no `LIWAN_BACKUP_LOCK_DIR`): it then meets the hold, exits `75` and
  `python3 -B -m deploy.backup.schedule control` skips that run without an alert. A control-plane backup scheduled from another host or as another user locks in
  a directory the release cannot see and is not covered by the hold.

The unit must be installed again by hand on a host that already runs the timer (`systemctl daemon-reload`), and the first release that
delivers this fence runs without it, because the job runs the served checkout's driver.

## Tenant template

A new tenant database is a copy of a prepared template, not a fresh install: `CREATE DATABASE <tenant> TEMPLATE <template>`
takes about a second where installing every release addon takes minutes. `deploy/release/tenant_template.py` is the one
implementation. The provision effect (`tools/shared_saas_lifecycle/odoo_effect.py`) calls it for every new tenant, and the
release runs the candidate's copy of the same file:

```sh
python3 -B <checkout>/deploy/release/tenant_template.py build --project <project> --compose-file <LIWAN_SHARED_COMPOSE_FILE> \
    --env-file <shared env file> --classification-dir <LIWAN_CONTROL_STATE_DIR>/classifications --modules <release modules>
python3 -B <checkout>/deploy/release/tenant_template.py prune --project <project> --compose-file <LIWAN_SHARED_COMPOSE_FILE> \
    --env-file <shared env file> --keep-tag <commit> [--keep-tag <commit> ...]
```

| Subject | Rule |
| --- | --- |
| Name | `liwan_template_<image key>_<modules key>`: 16 hex characters of the SHA-256 of the Odoo image id (`docker image inspect` of the rendered `odoo` service, so of the release commit's image) and of the sorted module list. Another image or another module set is another name. The same image and module set reuse the template that exists: nothing else is part of the name. |
| Config-only changes | A value the install copies from the environment into the database stays in the template and in every later copy until the template is rebuilt. Example: the platform mail sender, which `liwan_notify`'s `post_init_hook` writes to `mail.default.from_filter`. After changing such a value without a new release, drop the template (commands below); tenants created before the drop keep the old value and are corrected like any existing tenant. |
| Modules | The release's install closure, `tools/catalog_check.py --release-modules` of the candidate. The effect computes the same closure from the policy's modules, so both reach the same name. |
| Build | Under `<name>_build`: empty database closed to PUBLIC, the fixed bootstrap, `odoo -i <modules> --without-demo=all`, then an Odoo shell that reads every module back as `installed` and runs the seal guard. Only then is it sealed and renamed, with its filestore: the final name exists only complete. A leftover `_build` is dropped by the next build. An install or read-back that fails or runs past its timeout has its container (`<project>-template-build`, or the effect's `<project>-effect-<attempt>-install`) killed and removed by name. |
| Seal guard | A build is refused (`template_identity_unlisted`, with the names) when the installed database holds a random value no tenant step replaces: a stored Char field whose default returns a new value on each call and that has a value, outside `IDENTITY_RECORD_TOKENS`; or a system parameter whose key matches `secret\|token\|key\|uuid`, outside `IDENTITY_PARAMETERS` and `NON_SECRET_PARAMETERS`. The addon then stops creating the value at install, or its field or key is added to the fitting list in `deploy/release/tenant_template.py` with the pinned test (`SealGuardTests`). |
| Sealed | `ALLOW_CONNECTIONS false`, no `CONNECT` for PUBLIC or `odoo`. Odoo cannot list it, serve it or run its cron, and no session can block a copy. It holds the stock company, the stock `admin` login and no tenant data. |
| When | In the `opened` phase, after customers are served again and before the worker permit is written: no extra maintenance time, and no provision runs beside the build. It adds the install time (minutes) to the time before the worker is back; the release waits 50 minutes at most, longer than the script's own timeouts add up to. While `<project>-template-build` runs, an effect that takes the runtime gate is refused as busy (`runtime_writer_present`) before it starts anything and the worker retries it a bounded number of times; the release itself builds only while no permit exists, so this meets a build started by hand. |
| Failure | Never fails or rolls back the release. The log says `tenant template: not built; the first provision builds it`, and the effect then builds it by the same script before it copies it. There is no other way to create a tenant database. |
| Rollback | A rolled-back candidate never reached `opened`, so it has no template; the previous release's template is still there. Templates are not tenants: they are not in the registry, the snapshot, the upgrade or the backup. |
| Prune | `prune` keeps the templates of the commits the prune keeps (served, previous, any pool's) and drops the rest with their filestores, before the images go. A failure is logged and the next release prunes again. |
| Copy | `CREATE DATABASE ... TEMPLATE ... STRATEGY FILE_COPY` and the isolation statements in one script in database `postgres`, then the filestore is copied (not linked). The tables, their owner, `pg_trgm` and the grant on schema `public` come with the copy. |
| Identity | The first tenant step runs `ir.config_parameter.init(force=True)`, Odoo's own recipe for a duplicated database: a new `database.secret`, `database.uuid` and `database.create_date`. Record tokens Odoo creates during the install (`discuss.channel.uuid`) are regenerated from their field default. The step commits only when every value differs from the template's, and provisioning stops otherwise. |

To rebuild the templates by hand, drop them and let the next provision or the next release build again. `prune` without
`--keep-tag` keeps nothing: it drops every template database, sealed or half built, and every template filestore.

```sh
python3 -B /opt/liwan/current/deploy/release/tenant_template.py prune --project <LIWAN_RELEASE_PROJECT> \
    --compose-file <LIWAN_SHARED_COMPOSE_FILE> --env-file <LIWAN_SHARED_ENV_FILE>
```

Run it as the account that runs the release, while no provision is running (a provision that is building a template loses
its build and fails). One template alone: `DROP DATABASE "liwan_template_<keys>" WITH (FORCE)` as `postgres` in database
`postgres`, then remove `<odoo data>/filestore/liwan_template_<keys>`.

The release that is served runs the command, so the first release that carries this file is applied by a command that does
not know it: its template is built by the first provision instead.

## 24-hour demos

The approved target is a complete standalone public service beside the Liwan website at OVH in isolated services:
signup, verification, per-trial temporary DB/files, 24-hour expiry and cleanup. Hosting remains movable; a separately limited
domestic destination, including production, requires future explicit approval and fail-closed limits. No implicit fallback
enters customer workloads. Provider/service and cost approval, privacy/transfer assessment, resource limits, purge and log
safeguards precede deployment. See the [Saudi CRM rules](../../docs/operations/environment-bringup.md#demo-sales-delivery) for registration and explicit quote requests.
Conversion creates a brand-new clean paid Saudi workspace and transfers no demo content.

Ordinary `run --environment staging` now refuses `staging_trials_present` before fencing the worker or stopping anything
when read-only inventory finds an active/undropped session, pending `demo_requests.intake_state`, pending `demo.intake` or
`demo.quote` outbox delivery, a live demo database or a published registry target. The inventory reads aggregate counts and
database names only, never visitor/receipt content. A missing or unreadable schema, missing/malformed registry, pending
registry publication or failed/malformed query refuses `staging_trials_unknown`; an absent registry is not empty evidence.
It reads the served checkout's control database, using a bounded read-only transaction, after configuration, rendering and
runtime-role validation but before product image pulls, before the first worker fence, after worker/effects drain and immediately
before maintenance. A verified resume repeats validation first; a maintenance resume takes its required backup hold before
inventory statements, and a same-release no-op does not check trial inventory. Healthy post-open commit/cleanup resumes do not repeat admission checks or interrupt an already permitted
worker's new trials. An interrupted ingress or older admission journal is checked before any recovery fence/restart. A refusal during
pre-snapshot quiescence returns the previous worker's permit. An interrupted later phase stays recorded for recovery and
does not turn a trial refusal into destructive rollback. Only pre-opening bootstrap on a first deployment skips inventory:
trial admission has not occurred and the control schema may not exist yet. That exemption ends at `opened`; an unfinished first-ever `committed`/`cleanup`
run can already have admitted trials through its permitted worker, so interrupting recovery enforces the same inventory guard.

Forward `upgrading` and `starting` remain protected, including a canary start. Only actual `rolling_back`/`rolled_back`
execution and explicit emergency/rebuild recovery use the destructive recovery exception. Automatic failure/resume checks
trials before entering rollback; ordinary repeated `run` cannot silently delete a trial left by a refused forward step.
A failed post-open ingress probe checks trial inventory before proxy recovery or entering maintenance/fencing/stopping the
worker. A trial refusal leaves the existing permit, marker and journal intact, including on repeated invocations.

Staging forward delivery never calls demo drain, registry reset, database drop or demo-file removal, even when a late trial
appears. Empty inventory still permits separately authorized simulated maintenance. **This is not admission closure or an
online release implementation:** polling cannot exclude a public registration arriving after a check. The release controller
must close/coordinate admissions for the complete maintenance window before operational use; these local checks alone
prove no uninterrupted release. Do not deploy through this guard while that exclusion is unproven.

The destructive behavior below remains the **co-located non-staging maintenance and explicit emergency/rollback recovery
implementation**, not standalone packaging or a hosting selector. Recovery keeps its existing destructive guarantees;
this guard grants no new authorization for it.
Staging is on-demand isolated acceptance only, and can simulate the service with synthetic data. Existing protected staging
trials and sessions on any old destination finish in place until actual expiry and cleanup are confirmed. Close admissions
there before a destination switch, keep one destination for new admissions and verify the old drain before deletion. Do not
use these release paths or idle-stop snapshots to interrupt active trials or clone/auto-migrate their databases.

A demo is a disposable database `liwan_demo_<12 hex>`, cloned from a golden template by the control plane's worker
([design](../../docs/superpowers/specs/2026-12-21-disposable-24h-demo-design.md)). It is no tenant: the tenant registry does not
bind it, and it is never captured, snapshotted or upgraded. While one is alive the runtime role holds `CONNECT` on it, which the
database role check refuses (`unbound_database_granted`), so those destructive paths drop every demo once the worker is drained and before
that check: in step 3, when it starts a database, in a rollback and in `emergency-restore`.

| Subject | Rule |
| --- | --- |
| What goes | Exactly the databases `liwan_demo_<12 hex>` and `liwan_demo_template_<16 hex>_<16 hex>_build` (a golden template whose build died), with their filestores and their files under `<LIWAN_CONTROL_STATE_DIR>/classifications`. Never a sealed `liwan_demo_template_*` and never another name. |
| Order | `control-admin demo-drain --reason "release <commit>" --operator release`, run with the image that migrated the live control schema; then `<LIWAN_CONTROL_STATE_DIR>/demo-registry/registry.json` is replaced by the empty snapshot and a leftover `registry.json.pending` removed, in that order; then the databases; then the files. |
| What may fail | A failed `demo-drain` is logged: the control plane ends a session whose database is gone. So is a registry that could not be reset or a file that could not be removed; the next release does it. A database that cannot be listed or dropped is `demo_drop_failed`. |
| No demos | One query. The control plane is not called and nothing changes. |
| Golden template | `deploy/release/demo_template.py`, built from the tenant template with sample data (`deploy/demo/seed_demo.py`) right after it, by the same rules: before the worker permit, bounded, and never failing the release (`demo template: not built; the first demo builds it`). It is pruned with the tenant templates, before the images. |
| Build lock | One golden template is built at a time, across the release and the worker's effect: both hold `<LIWAN_CONTROL_STATE_DIR>/demo-template.lock`, which only `init-host.sh` creates (`liwan-effect:liwan-worker`, 0640). A build refuses `template_lock_unavailable` when that file is missing, is not a regular file or is open to other accounts. |

**One step on a host initialised before the lock file existed.** Run `init-host.sh` again, as root, once the release that carries it
is served. It is idempotent and creates only what is missing. Until then every release logs `demo template: not built` and a demo
cannot build its template. Do it before demos are turned on:

```sh
/opt/liwan/current/deploy/control-plane/init-host.sh <shared env file> <LIWAN_RELEASE_PROJECT>
stat -c '%a %U:%G %n' <LIWAN_CONTROL_STATE_DIR>/demo-template.lock   # 640 liwan-effect:liwan-worker
```

## Image prune

`deploy/release/image_prune.py` removes what no kept release needs. The prune keeps every commit a pool serves or is
upgrading, and the previous one. The release command runs it after `committed`, after the tenant and demo templates (a template is
named from its image); an operator runs the same function by hand, and a failure of any docker command is logged and never
raises. When no kept release is known on the host (nothing served, no unfinished run, no release folder), the prune refuses
before any docker command, removes nothing and reports a failure; the manual command then exits 4.

| Subject | Rule |
| --- | --- |
| What may go | Only the release's own builds: the local references and `ghcr.io/tariiq222/liwan-*` names that `deploy/image_pins.py --print-builds` prints for the served checkout. A third-party image (`--print-external`, Openship, anything else) is outside that set and is never named in a command. |
| Which references | `<build>:<40 hex commit>` of a commit that is not kept, and the untagged `<build>@sha256:...` pull. Another tag of a build (`latest`, a branch) is left and logged; so is a commit-shaped tag of a name that left `image_pins` (it stays on disk). |
| What protects an image | Any container of `docker ps -a` that uses it, in any state, and every image a kept commit's tag names. An older tag that shares the image of a kept commit stays, together with the record of its release, until that kept commit is no longer kept; then it is a candidate again on the next run. |
| How | `docker image rm <reference>` one reference at a time, never `--force`, never `docker image prune`, `docker system prune` or a volume command. |
| Stale containers | `docker rm <name>` (no `--force`) of a container whose status is `created`, that carries the release project's compose project label and `com.docker.compose.oneoff=True`, is named `<LIWAN_RELEASE_PROJECT>-effect-<8 hex>-...` and is older than two hours. Such a container never started and pinned the image of the release that made it. They go before the images. |
| Release record | `releases/<commit>.json` is deleted only when none of its images is left; one that stays (pinned by a container, a refused removal, or shared with a kept release) keeps its record, so the next release retries it. |
| Release folder | A folder that cannot be removed is logged (`release folder <commit> was not removed`) and left for the next release; it never ends the release as incomplete. |
| Known limit | A build name removed from `deploy/image_pins.py` is no longer in the set the prune may delete. Its old images and the release records that name them stay on the host until someone removes them by hand. |

By hand, as the account that runs the release, with `--dry-run` first: it prints exactly what a real run removes and removes
nothing.

```sh
python3 -B /opt/liwan/current/deploy/release/image_prune.py --environment <name> --dry-run
python3 -B /opt/liwan/current/deploy/release/image_prune.py --environment <name>
```

The command keeps every commit a pool serves (`served.json`), every unfinished run (`run.json` and its previous) and every
commit that has a folder under `/opt/liwan/releases`, so it removes less than the release does. A real run refuses while a
release holds the host lock (`RESULT: refused release_running`); a dry run does not. It does not drop tenant templates; the
next release does. Exit 0 when every step worked, 4 when a docker command failed, 2 when it was refused.


## Result and exit code

The last log line of every run starts with `RESULT:`.

| Last line | Exit | Meaning |
| --- | --- | --- |
| `RESULT: committed <commit>` | 0 | the commit is served |
| `RESULT: nothing to do ...` | 0 | already serving it, no release tag yet, or another run holds the lock |
| `RESULT: nothing to do: <commit> failed before (...)` | 3 | that candidate failed after the stop or in the worker drain; the job stays red until a new candidate or `rollback` |
| `RESULT: refused <reason>` | 2 | nothing changed (credential, document, older candidate, architecture, disk, secret ring, platform allowlist, previous release env, canary config, worker unit, worker drain, state directory) |
| `RESULT: refused staging_proof_missing` | 2 | no proof of the candidate could be fetched; nothing changed |
| `RESULT: refused staging_proof_invalid` | 2 | a proof arrived but does not sign this tag, commit and document; nothing changed |
| `RESULT: refused pool_platform_refused` | 2 | the pool's image set does not allow this host's platform (the `customer` set allows `linux/amd64` only); nothing changed |
| `RESULT: refused image_platform_mismatch` | 2 | a pulled image is not of this host's platform, or cannot be inspected for it; nothing was stopped and the run ends |
| `RESULT: refused upstream_proof_not_configured` | 2 | a pool of the `customer` image set has no `LIWAN_RELEASE_UPSTREAM_PROOF_URL` and `LIWAN_RELEASE_UPSTREAM_PROOF_PUBLIC_KEY`; nothing changed |
| `RESULT: refused upstream_proof_missing` | 2 | the Liwan host's proof of the candidate could not be fetched (not served yet, 404, DNS, TLS, redirect, timeout, 5xx); nothing changed |
| `RESULT: refused upstream_proof_invalid` | 2 | the Liwan host's proof arrived but does not sign this tag, commit and document digest (a changed vendor digest is one); nothing changed |
| `RESULT: refused liwan_host_not_signing` | 2 | a pool of the `vendor` image set lacks `LIWAN_RELEASE_PROOF_KEY_FILE` or `LIWAN_RELEASE_PROOF_DIR`; nothing changed |
| `staging_root_changed` | phase dependent | The protected role no longer matches the verified run. Restore the exact verified config before retrying. Before the stop the run refuses. With snapshots the normal rollback applies. After opening, forward work remains incomplete. A rebuild waiting on restores refuses a changed role before touching them. Never edit the journal to force a match. |
| `RESULT: refused image_set_changed` | 2 | the pool's image set changed (or the run record names none) since the candidate was verified, in `verified`, `quiescing` or `captured`; nothing was stopped. In `verified` the run ends and the next one verifies the candidate for the new set. In `quiescing` and `captured` it also leaves a failed record, so the next run says `nothing to do: <commit> failed before (image_set_changed)` until `rollback` clears it. In the wait of a `rebuild` nothing is recorded and the run stays: set the pool back and repeat the call, or `rollback` |
| `RESULT: rolled back image_set_changed` | 4 | the same change found at `stopping` or `snapshotted` of a run that has a served release: the previous release is served again and a failed record is left (clear it with `rollback`) |
| `RESULT: halted image_set_changed` | 4 | the same change found at `stopping` or `snapshotted` of a first deploy (no previous release): the halt record is written; run `rollback` to clear it |
| `RESULT: halted <reason>` | 3, 4 or 5 | stopped; see Halted |
| `RESULT: waiting <commit> restore` | 3 | the first call of `rebuild` prepared the host and waits for the operator's restores; no halt record is written |
| `RESULT: rolled back <reason>` | 4 | the previous release is served again (`canary_probe_failed`: the canary tenant failed its probe and no other tenant was upgraded; `emergency_restore`: the kept snapshots were restored after a commit) |
| `RESULT: pruned the snapshots of <commit>` | 0 | `prune-snapshots` dropped the kept snapshots of an ended grace period; `nothing to do: ...` when none are kept or the period is still running |
| `RESULT: pruned the unsettled copies of earlier releases` | 0 | `prune-snapshots` found that the last copies of `unsettled-copies.json` are gone, and nothing else is kept |
| `RESULT: settled <id>` | 0 | `settle-copy` recorded that a copy was disposed of by hand and took it off the list |
| `RESULT: incomplete <commit> <reason>` | 4 | `opened` or later, and a last step failed (for example `worker_not_ready`, `release_proof_failed`, `capture_work_not_removed`), or a resumed run that could not prove the candidate serves (`candidate_ingress_not_ready`): the next run resumes it. Also a resumed run from `stopping`, `snapshotted` or `opening` that could not prove the worker drained: the site then stays in maintenance with no permit until the next run gets past the drain |

The command never waits for input. One lock, `/var/lib/liwan-release/lock`, covers the whole host because the worker and its
permit are host-wide: a second start of any environment or pool while one runs exits 0 at once; `status` takes no lock and
always answers. An unexpected error ends with
`RESULT: failed unexpected_error <type>` (exit 4) and leaves `run.json` so the next run resumes. A journal, marker or permit
write that could not be synced ends the same way with `RESULT: failed fence_persistence_failed` and the log line
`could not sync <path>; retry from the on-disk journal`.

## Refusals of the fence

Each reason is the last word of the `RESULT:` line. "Refused" means nothing was stopped or snapshotted but the worker, which
is started again.

| Reason | Result | Where the run stops | Recovery |
| --- | --- | --- | --- |
| `worker_unit_unfenced` | `refused`, 2 | Before anything is read, pulled or stopped, in `run` and in `rollback` with an unfinished run. The permit and the worker are left as they are. | The unit systemd has loaded lacks `ConditionPathExists=/var/lib/liwan-release/worker-permit` or `RequiresMountsFor=/var/lib/liwan-release`, needs `systemctl daemon-reload`, or is not loaded; the log line says which. Review the installed unit and its drop-ins, install the repository's unit and reload ("First rollout of the fence"). The bring-up item `shared-worker-unit` reports the same problem. |
| `release_state_untrusted` | `refused`, 2 | Before anything. | `/var/lib/liwan-release` must be a directory owned by the account that runs the job and not writable by group or other. Fix its owner and mode and start again. |
| `online_release_unavailable` | `refused`, 2 | An unfinished online journal would advance through the maintenance-only driver. Its journal, marker, worker permit and services are left as found. | Inspect the recorded phase and runtime; use the existing authorized rollback recovery when needed. Post-open, rollback and emergency-restore recovery remain available. Fresh valid online manifests are already `document_invalid`; use only the isolated lab command to rehearse online web switching. |
| `run_journal_unsupported` | `halted`, 3 | Before anything is pulled or stopped, in `run` and in `rollback`: the unfinished `run.json` was written by the previous driver and holds snapshot entries without the identities this driver swaps back by. A halt record is written and a `deploy_failed` alert sent (once per commit); the journal is left as it is. | Operator recovery. The supported path is the driver that wrote the journal, the served checkout's own: as root, `python3 -B /opt/liwan/releases/<commit>/deploy/release/release.py rollback --environment <env>`, where `<commit>` is the `commit` of the pool's `served.json` (its release folder under `/opt/liwan/releases/`, "Bootstrap"); a run of the previous driver that already reached `opened` is refused by its `rollback` and resumed by its `run` instead. This command can neither resume nor swap that journal, and its `rollback` answers the same refusal before it clears any record, so the halt stays until the old driver has finished the run. The `status` check of "First rollout of the fence" step 1 is the guard that finds such a run before the new driver does. |
| `worker_drain_timed_out` | `refused`, 2 | In `quiesce`, or on a resume in `captured`, before the backup, the stop and the snapshots. The candidate is recorded in `failed.json`. | The worker did not exit within 310 seconds, usually because a backup, restore or provision was still running. Read `journalctl -u liwan-shared-worker` and wait for it to end, then run `rollback` (nothing is unfinished, so it only clears the record) and start the job again. |
| `worker_drain_uncertain` | `refused`, 2 | The same place. The candidate is recorded in `failed.json`. | The unit is not `inactive` with `Result=success`, an effect is still running, or `<LIWAN_CONTROL_STATE_DIR>/runtime-gate` exists. Only the gate's owner clears it: find out why (`journalctl -u 'liwan-effect@*' -u 'liwan-effect-network@*' -u 'liwan-tenant-backup-now@*'`, and the interrupted-backup paragraph of the bring-up guide), let the effect finish or clear the gate, then run `rollback` and start the job again. |
| `founding_upgrade_unproven`, `founding_upgrade_unresolved` | `refused`, 2, before the stop; `incomplete`, 4, after it | Quiesce, immediately before activation, resumed pre-open phases, or an older post-open journal without founding admission. No candidate activation starts on a failed final check; that journal stays `snapshotted`. | Physical work is unknown, or a legacy founding attempt lacks matching delivery/tracking or untouched proof. Follow "Legacy founding admission"; resolve the original evidence and retry. No override exists. |
| `incomplete <commit> worker_drain_timed_out` or `... worker_drain_uncertain` | `incomplete`, 4 | A resumed run in `stopping`, `snapshotted` or `opening`. The marker stays, no permit is written and `run.json` stays at that phase. The same drain failure at a resumed rollback ending is `halted <reason>`, 5, with the marker on and the `proxy` stopped | Same cause as the two rows above. `status` names the phase; the next run repeats the drain and resumes from there, and `rollback` does so for a halted ending. |
| `backup_in_progress` | `refused`, 2 | The start of `captured`, before its own captures and before the stop. The candidate is recorded in `failed.json`; the worker is started again. | A capture of a tenant or of `liwan_control`, or a `deploy.restore` `prepare`, `upgrade` or `discard` of any tenant, was still running after 600 seconds. Find it (`systemctl status liwan-tenant-backup 'liwan-tenant-backup-now@*'`, or the control-plane backup's scheduler; for a restore command, `python3 -B -m deploy.restore status --runtime-config <config dir>/shared-runtime.json` shows a copy that is `preparing`, `upgrading` or `removing`, also when its run was killed and holds nothing), let it end, then run `rollback` (it only clears the record) and start the job again. On a resumed run in `snapshotted` or a rollback the result is `halted backup_in_progress`, 5, with the marker on and nothing run against a database; the same recovery, then `rollback`. |
| `backup_hold_lost` | `rolled back`, 4 (`halted`, 5, in a rollback) | Just before a statement that terminates the sessions of a database, in the snapshot or the rollback swap. | The `<db>.hold` file in the lock directory was deleted or replaced while the release held it, so a capture could be running; no session was terminated. Find who removed it (an operator clearing the directory), then run `rollback` if the run halted. |
| `backup_lock_dir_unusable` | `refused`, 2 | The start of `captured`, before the stop. | The lock directory could not be created or used: `LIWAN_BACKUP_LOCK_DIR` is not an absolute path, or the directory (default `/run/liwan-backup-locks`) is not owned by the account that runs the job, is writable by group or other, or cannot be created. The log line says which. |
| `release_copies_unusable` | `refused`, 2 | The start of `captured`, before its first capture and before the stop. The candidate is recorded in `failed.json`; the worker is started again. | The copies marker could not be written: `<LIWAN_CONTROL_STATE_DIR>/release-copies` is a link, not a directory, owned by another account or writable by group or other, or the write failed. The log says which. The state directory is writable by the worker's group, so find out what made an entry that is not root's before removing it as root; then run `rollback` (it only clears the record) and start the job again. |
| `demo_drop_failed` | `rolled back`, 4 (`halted`, 5, in a rollback; `failed`, 4, in `emergency-restore`) | `quiesce`, before the backup and the stop, with the candidate recorded in `failed.json`; or a database start; or the rollback, before any database is swapped. | A 24-hour demo database could not be listed or dropped, and the role check that follows would refuse it. The log names the database. Read the error of the `psql` command above it (a stopped database service, a replication slot or a prepared transaction on that database), fix it, then run `rollback` and start the job again. |
| `old_proxy_still_running` | `rolled back`, 4 (`halted`, 5 when the proxy also refuses to stop in the rollback) | The stop, the snapshot or the start. No service of the candidate is started. | `docker compose ... ps proxy` with the served release's files: find why the container ignored `stop`. Then `rollback` if the run halted. |
| `maintenance_binding_invalid` | `rolled back`, 4 | `opening`, before the candidate `proxy` starts. | The candidate's `proxy` does not bind exactly `<pool state>/maintenance` read-only at `/srv/liwan-maintenance`: a stack definition or env problem of the candidate. Fix it and release again. |
| `maintenance_gate_missing` | `rolled back`, 4 | `opening`, before the candidate `proxy` starts. | The candidate's `proxy` does not mount exactly one read-only Caddyfile, that file cannot be read, or its tenant site (`{$DOMAIN}`) does not import `maintenance_gate` as the first statement of its ordered route: a stack definition of the candidate moved or dropped the gate. Restore it and release again. The check is exact: a comment line or any other statement between `route {` and `import maintenance_gate` in `deploy/stack/Caddyfile` is refused as well, so keep that import the first statement of the tenant site's route (blank lines and indentation are allowed). |
| `maintenance_probe_failed` | `rolled back`, 4 | `opening`. | The candidate listener did not answer the `503` with its three headers within 10 seconds. Read the proxy's log; check that the candidate's Caddyfile carries the gate and that the marker is in the directory the proxy mounts. |
| `edge_probe_config_invalid` | `rolled back`, 4 (`halted`, 5, in a rollback) | `opening`, or the end of a rollback. | `LIWAN_PROSPECT_HOST` must be a host of `DOMAIN` or lie under a wildcard site there, and `LIWAN_EDGE_BIND`, `LIWAN_EDGE_HTTP_PORT` and `LIWAN_EDGE_HTTPS_PORT` must be valid in the shared env file. |
| `previous_ingress_not_ready` | `halted`, 5 | The rollback, after `rolled_back` is written, on its first ending or on a resumed one: the marker is written again, the previous `proxy` is stopped and the worker is left without a permit. | The previous listener did not answer `200` at `/favicon.ico`. Read the previous release's proxy, guard and web logs, fix the cause, then run `rollback`: it repeats only this ending and never a second swap. |
| `fence_persistence_failed` | `failed`, 4 | Wherever a journal, marker or permit write is made. | The log names the path that could not be synced. A marker that could not be removed is written back, a permit that could not be written is removed again, and a failed journal write at `committed` closes the ingress again, so no fence is left open by an unsynced write; `run.json` stays. Fix the disk or filesystem and start the job again: it resumes from the journal on disk. An `emergency-restore` that failed this way before its rollback started has no `run.json` to resume and may have left the worker without a permit: see "The worker did not come back" in "Emergency restore of a committed release". |
| `candidate_ingress_not_ready` | `incomplete <commit> candidate_ingress_not_ready`, 4 | A run resumed at `opened`, `committed` or `cleanup` could not prove that the candidate serves; it also covers a failed gate, binding or `503` check on such a resume while the marker was put back. Both fences are held: the marker is written again, the permit revoked and the worker stopped; `run.json` stays at that phase and nothing rolls back. | Read why the candidate listener did not answer `200` at `/favicon.ico` (the logs of its `proxy`, `guard` and `web`) and fix it. The next run proves the ingress again before it grants a permit or starts the worker. |
| `worker_not_ready` | `incomplete <commit> worker_not_ready`, 4 | `committed`, or the end of a rollback. | The worker is not active 5 seconds after `systemctl start`. Read `journalctl -u liwan-shared-worker`: `shared_worker_release_fenced` means the permit is missing or not readable by `liwan-worker`. The next run starts the worker again. |
| `capture_work_not_removed` | `incomplete <commit> capture_work_not_removed`, 4, after a commit; `failed`, 4, at the end of a rollback, an emergency restore, a cancelled run or a failed first deploy or rebuild | The end of a run, after everything else of it is done: whatever the run left serving keeps serving. No marker is written and nothing is stopped; `run.json` stays, and until the run is ended `emergency-restore` is refused (`run_unfinished` while snapshots are kept and their period runs, otherwise `no_grace_record` or `grace_expired`), `prune-snapshots` answers `run_unfinished`, expired snapshots stay and no newer release is applied. | `<pool state>/runs/<commit>/backup` could not be removed and may hold an unencrypted copy of a database. The log gives its full path, the reason and the complete commands that end the run. Fix the cause (a read-only or failing filesystem, a mount or an immutable file in the folder), then as root `rm -rf -- '<path>'`. Then end the run with the command the log prints, which is the tool that wrote the journal: as root, `set -a; . /etc/liwan-release/github-read; set +a; python3 -B /opt/liwan/releases/<commit>/deploy/release/release.py run --environment <env>`, with `--tag <the tag of that run>` when `LIWAN_RELEASE_TAG_POLICY` is `explicit`, or, unless the run committed, `python3 -B /opt/liwan/releases/<commit>/deploy/release/release.py rollback --environment <env> --pool <id>`. Do not use `/opt/liwan/current` or the release job for it: after an emergency restore `current` is the older release, whose tool may not know a recorded ending and would repeat it. A rebuild is ended by `rebuild --environment <env> --tag <its tag>` of the same tool instead of `run`; a failed first deploy or rebuild left a halt record, so only `rollback` ends it. A `rollback` that ends a run clears no record: a second one clears `halted.json` and `failed.json` as usual. This only ends the run and prints the result it owes, with its exit code (`rolled back <reason>` is 4 again); nothing of it is undone or repeated. |
| `secret_ring_invalid` | `refused`, 2 | `prepare`, first of all, before anything stops. | `LIWAN_SECRET_KEYS` or `LIWAN_SECRET_KEY_ID` of the shared env file breaks the rule bring-up checks (`id:secret` pairs with unique ids matching `[a-z0-9_-]{1,32}`, URL-safe base64 secrets of at least 32 bytes, the current id in the list). The log names the rule, never a key. Fix the file and start the job again. |
| `platform_allowlist_invalid` | `refused`, 2 | `prepare`, after the candidate is rendered, before any pull or stop. | `PLATFORM_API_ALLOWED_ADDRESSES`, as Compose passes it to `control-api`, would stop the control API from starting while `PLATFORM_SERVICE_ISSUER` and `PLATFORM_SERVICE_KEY` are set and `NODE_ENV` is production: it lists no address, holds an entry that is not an IPv4 or IPv6 address or CIDR range, or holds a `/0` range or an IPv6 range that holds all of `::ffff:0:0/96`. The check mirrors the control API's rule and reads Compose's values, so a comment that Compose keeps in a value (after a tab, or after a bare `NAME=`) counts. The log names the control env file and which of these, never an entry. Set the list in that file to the addresses the calls arrive from (the socket address: behind a proxy it is the proxy's) and start the job again. |
| `previous_env_unrenderable` | `refused`, 2 | `prepare`, before the candidate is rendered, when a release is served. | The compose files of the served release do not render with the shared env file and the release env a rollback restores, so a rollback would halt after the swap. The real runner logs the compose error that names the variable. Fix the shared env file (the old release still needs what it names) and start the job again. |
| `canary_required` | `refused`, 2 | `quiesce`, with two or more tenants. The candidate is recorded in `failed.json`. | `LIWAN_RELEASE_CANARY_TENANT` is unset in the release config ("The canary tenant"). Set it, run `rollback` (nothing is unfinished, so it only clears the record) and start the job again. |
| `canary_disabled` | `refused`, 2 | The same place, the same record. | The tenant the key names is suspended in the registry (a trial that ended, say). Name an enabled tenant, then `rollback` and start again. |
| `canary_unknown` | `refused`, 2 | The same place, the same record. | The key names an id the tenant registry does not hold (the database name is not an id). Correct it, then `rollback` and start again. |
| `invalid_snapshot_grace` | `refused`, 2 | `prepare`, first of all, in phase `verified`: nothing is recorded in `failed.json`. | `LIWAN_RELEASE_SNAPSHOT_GRACE_HOURS` is not a whole number from 0 to 720. Fix the release config and start the job again. |
| `tenant_registry_unavailable` | `rolled back`, 4 | `run`, in `verified` or `quiescing`; in `cleanup` it is `incomplete <commit> tenant_registry_unavailable`, 4. (`emergency-restore` and the second call of `rebuild`, from pinned approvals too: `refused`, 2, in their own sections.) | `backup-binding.mjs` of the candidate's checkout, which lists the tenants or the bound databases of the registry, failed or did not answer within 10 seconds; the log says which. In `verified` nothing was stopped and the next run tries the candidate again. In `quiescing` the worker had been stopped and gets its permit back, and the candidate is recorded in `failed.json`: fix the registry, run `rollback` (it only clears the record) and start the job again. In `cleanup` the release is committed and serves, with its worker; the disk check that decides whether the snapshots are kept needs the list. Fix the registry; the next `run` finishes the cleanup and ends `committed`, and until then `prune-snapshots` and `emergency-restore` answer `run_unfinished` or `no_grace_record`. |
| `bound_databases_unreadable` | `refused`, 2 | `run` and `rollback`, only with an unfinished `run.json` written before it held the registry's bound database list (the previous tool version). | The registry could not be read to supply the list; the log gives the cause, a listing that did not answer within 10 seconds included. At `captured` the run ends: the worker gets its permit back and the candidate is recorded in `failed.json`. From `stopping` to `opening`, and in an interrupted or halted rollback, nothing is changed, a halt record included: the site stays in maintenance and the worker without a permit, as the interrupted run left them, because its databases may be half swapped. Fix the registry and run the same command again. The same cause after `opened` ends as `incomplete <commit> candidate_ingress_not_ready`, and in a first deploy or a rebuild as `halted bound_databases_unreadable`. |
| `snapshot_grace_drop_failed` | `failed`, 4 (`rolled back` when it ends a run in `prepare`) | `prune-snapshots`, when a copy of an earlier release is not settled; or `prepare`, before anything stops. | The log names each copy with its cause and what to do: "A copy that is not settled". In `prepare`: a copy that is there could not be removed (inside its period, or at a name this release needs), something that is no folder has the name of a `<filestore>.pre` this release needs, or the database service could not be asked. Fix the cause and start the job again. |
| `state_file_unreadable` | `failed`, 4 (`incomplete`, 4, in `cleanup`) | Any command that reads a file of the pool state (`run.json`, `grace.json`, `served.json`, ...). | The file is a dangling link or cannot be read, so what it records is unknown; it is never taken for a missing one, and nothing is dropped. The log names the file and the error. Mount the disk or repair the path, then start the same command again. |
| `unsettled_copies_invalid` | `refused`, 2 (`incomplete`, 4, in `cleanup`) | Reading the list of unsettled copies: in `run`, `prune-snapshots` and `settle-copy`. | `<pool state>/unsettled-copies.json` is damaged. Nothing was dropped, moved or added, and no token was cleaned up. Repair it, or drop the copies by hand: "A damaged grace record". |
| `copies_token_not_written` | `rolled back`, 4 | The end of `quiesce`, with nothing stopped but the worker, which starts again. The candidate is recorded in `failed.json`. | The mark of the places that will hold the copies could not be written ("A copy that is not settled"); the log gives the cause: the database service, or a `filestore` folder that is missing, full, read-only or a link. Fix it, run `rollback` and start the job again. |
| `copy_not_listed`, `copy_still_there`, `copy_name_taken`, `copy_not_checked`, `copy_required`, `note_required`, `copy_not_allowed` | `refused`, 2 | `settle-copy`; nothing is changed. | "A copy that is not settled". |
| `grace_record_invalid` | `refused`, 2 | Reading the record of the kept snapshots: at the start of `run`, in `prepare` of a resumed run (which ends it), in `prune-snapshots` and in `emergency-restore`. | `<pool state>/grace.json` is damaged. Nothing was dropped, restored or stopped. Repair it, or drop the copies by hand: "A damaged grace record". Beside an unfinished run the prune answers `run_unfinished`, which has to end first. |
| `check_script_timed_out` | `refused`, 2, in `prepare`, in the second call of `rebuild` and in a run resumed at `quiescing` or `captured`; `rolled back`, 4, after the stop; `halted`, 5, in a rollback, its resumed ending included; `incomplete`, 4, in `cleanup` | Wherever a script of a checkout is run that only reads a few files or renders them: the image pins, the Odoo config validator, the upgrade log check, the stack renderer. | The script did not end within 60 seconds and was killed; the log names it. The host is overloaded or its disk hangs. A run resumed at `quiescing` or `captured` ends: the candidate is recorded in `failed.json` and the worker is started again. Fix the host, then go on as after any other result of that kind (`rollback` clears a halt or a failed record). The list of modules for the templates has the same ceiling, but costs only the templates. |
| `no_grace_record`, `grace_release_mismatch`, `grace_expired`, `run_unfinished`, `halt_record_present`, `tenant_created_since`, `tenant_deleted_since`, `tenant_registry_unavailable`, `invalid_tenant_registry`, `grace_snapshots_missing`, `backup_in_progress`, `worker_drain_timed_out`, `worker_drain_uncertain`, `lock_held`, `release_required`, `bound_databases_unreadable` | `refused`, 2 | `emergency-restore`, with every service of the site running; some come after the shared worker was stopped, which is then started again. | Each cause and its remedy are in "Emergency restore of a committed release". |
| `canary_probe_failed` | `rolled back`, 4 | `upgrading`, after the canary was upgraded and the candidate started privately; no other tenant has been upgraded. | The sign-in page, the API read or the cron heartbeat of the canary failed ("The canary tenant"). The job log holds the `CANARY_SIGN_IN_*` or `CANARY_PROBE_*` line that names the part; read the candidate's `web` and `odoo` logs, fix it and release again. |

## Commands without a ceiling

A command that hangs keeps the run waiting, with the worker or the site stopped once the stop has begun. What only reads or probes has a ceiling:
the registry listings (10 seconds), the check scripts and the renderer (60 seconds), an alert (90 seconds; it then counts as not delivered), the drain, the probes and each image pull of `prepare`. These have none, and
an operator who finds a run standing still looks at the last command of the log:

| Command | Why it has no ceiling |
| --- | --- |
| captures, the rehearsal restore, `cp -al`, the snapshot and swap SQL, `-u`, the control migration, the restores of a rebuild, dropping filestore folders and templates | the duration grows with the customers' data, and ending one half way costs a rollback or leaves a half made copy; no measured upper limit exists |
| `docker compose up`, `stop`, `run` and `exec`, `ensure-roles.sh`, `catalog-sync`, the role assertion | the docker daemon does the work, and ending the client does not end it: the run would go on without knowing what still happens. The health checks and stop periods of the stack end the ordinary cases; a daemon that hangs does not come back by a ceiling here |
| `docker compose config` and `ps`, `docker ps`, `create`, `cp`, `rm`, `tag`, `login` and `image inspect` | short, but answered by the same client and daemon; they can hang only with it |
| `systemctl start`, `is-active`, and the `show` and `list-units` of a rebuild from pinned approvals | the unit's own start timeout ends the wait of a start; the others only ask systemd, and hang only with it |
| `git`, the pull of the release document, `tar` and `npm ci` | before the stop: everything still runs, and the job can be ended by hand and started again |
| `openssl` | local signing of one small file |

## State: one directory per pool

`LIWAN_RELEASE_POOL_ROOT` (default `/var/lib/liwan-release/<environment>/pools`) holds one directory per pool,
`<pool root>/<id>/`, with that pool's `state/` beside its own `current` link. `/opt/liwan/current` stays the host-wide path
the job command runs from and follows the owner pool's checkout. `/var/lib/liwan-release/lock` is one lock for the whole
host, because the worker and its permit are host-wide: two runs of any environments or pools never overlap, and each pool also
takes `<pool state>/lock`. `/var/lib/liwan-release` must be a directory owned by the account that runs the job and not
writable by group or other (`release_state_untrusted`, which also refuses a link in place of `<pool state>/runs`); the release makes it mode `0711`, so `liwan-worker` can traverse to
the permit without listing the state.

| File in `<pool state>/` | Meaning |
| --- | --- |
| `lock` | one run at a time of that pool |
| `served.json` | the release that pool currently serves |
| `release.env` | `LIWAN_IMAGE_TAG` and `ODOO_COMMIT` of that release, read by Compose |
| `run.json` | the unfinished run and its phase; every write is synced before the run acts on it |
| `failed.json` | the candidate that failed after the stop or in the worker drain; the same commit is answered `nothing to do` (exit 3) until the candidate changes or `rollback` clears it |
| `grace.json` | the pre-upgrade snapshots kept after the last commit and how to restore them, until their grace period ends ("The snapshot grace period"); read by `status`, `prune-snapshots`, `emergency-restore` and the prune |
| `unsettled-copies.json` | the copies of earlier releases that were neither dropped nor shown to be gone ("A copy that is not settled"), each with the time the owner was told; there only while it holds one |
| `settled-copies/<id>.<UTC time>.json` | what `settle-copy` recorded; never removed by the release |
| `halted.json` | set when a rollback failed, the first deploy failed or an unsupported run journal was found; no run proceeds while it exists |
| `maintenance/active` | this pool's maintenance marker (mode 0644 in a 0755 directory), mounted read-only by its own render at `/srv/liwan-maintenance`: while it exists the pool's edge answers every site with the maintenance 503 ("The fence during a release") |
| `proof/<commit>.json` | the signed proof of a served release, written at the commit step and kept for good |
| `releases/<commit>.json` | the images pulled for a release, read by the prune (which keeps the union of every pool's served and previous commit); the prune deletes it only once none of its images is left on the host |
| `repo.git` | bare repository of the fetched `main` and release tags |
| `docker-config/` | the private docker login |
| `runs/<commit>/` | upgrade logs, the operator's restore records of a rebuild (`restore/`) and, only while the run is unfinished, the work folder of its captures (`backup/`) |

Two paths belong to the whole host, beside the pool root:

| Host path | Meaning |
| --- | --- |
| `/var/lib/liwan-release/lock` | the lock of the release command: one run at a time for the whole host |
| `/var/lib/liwan-release/worker-permit` | the shared worker's permit (mode 0644, root), written by the release command only: one JSON object `{"commit": <40 hex>, "state": "committed" | "rolled_back", "at": <UTC time>}`. The unit starts only while the file exists, and the worker checks it before any database setup, once a second while it runs and at every dispatch |

A host that predates pools is migrated once, at the start of the first run of the new command (`run`, or `rollback` to finish
an interrupted run first): its `<environment>/served.json`, `release.env`, records and caches move into the one pool's
`state/`, its `/opt/liwan/current` seeds that pool's `current`, and every move is logged by name. A second pool in the config,
a pool state file that would be overwritten, or an unfinished legacy run blocks the migration with
`RESULT: refused legacy_state_ambiguous`, before anything stops. `status` writes nothing, so until that first run it reports
the unmigrated host as one that records no release; run `run` (or `rollback` when a run is unfinished) before relying on it.

## The stack and the Odoo config

The shared stack is one definition, `deploy/stack/compose.yml`. Each release renders its own: the command runs
`python3 -B -m deploy.stack.render bundle --env-file <shared env> [--env-file <release.env>] --out <dir>` inside that release's
checkout (`PYTHONPATH` set to it; `<dir>` is `<state>/stack/<commit>/`, mode 0700, cleared before each render) and reads only the
`stack.json` manifest it writes (`{"contract": 1, "compose", "envFiles", "odooConf", "projectDirectory"}`, with `compose.yml`,
`sizing.env` and a 0600 `odoo.conf` beside it). No release's template is read by another release's code, so a candidate may change
the stack, the toggles or the Odoo config template and the served release is still stopped, and rolled back to, on its own render.
Every compose command is `docker compose --project-directory <checkout>/deploy -p <project> -f <bundle compose file>` with the env
files in this order, the last one winning: the bundle's `sizing.env`, the shared env file, `release.env`. A renderer that refuses
the shared env file (a toggle its own template uses that is missing or not exactly `true`/`false`, a missing secret key; stderr names keys, never values) is
`invalid_shared_env`; a checkout without `deploy/stack/render.py` is `previous_not_stack` (the served release) or
`candidate_not_stack`, and a manifest of another contract is `stack_contract_mismatch`, each refused in `prepare` before anything
stops. A served release that predates the stack definition is moved over once by hand: see "Pre-stack cutover (one time)" below.
A renderer requires exactly the toggles its own template uses and ignores any other `LIWAN_STACK_*` key (it names them once on stderr as `ignored: <names>`), so a toggle only a newer release uses may sit in the shared env file while the served release is still in charge; a misspelled known toggle still fails because the real one is then missing. Services are started by name, so a profile service such as `tenant-storage` never comes up with `up`.

`LIWAN_RELEASE_TAG_POLICY` in the shared env file is `highest` (the highest `release/19.0.X.Y.Z` tag; `--tag` is refused with
`tag_not_allowed`) or `explicit` (only the tag `--tag` gives; none is refused with `tag_required`); a missing or other value is
refused with `invalid_tag_policy`. An environment is any name (lowercase letters, digits, hyphens) with a config file in
`/etc/liwan-release/`.

`prepare` also takes the candidate's rendered `odoo.conf`, writes it to `<LIWAN_SHARED_ODOO_CONFIG>.next` with the live file's owner,
group and mode exactly, and validates it with the candidate's `deploy/shared/validate_odoo_config.py` (`odoo_config_invalid`); the
restore profile's `LIWAN_RESTORE_ODOO_CONFIG` is validated as before. The live file must exist: a missing one is `RESULT: refused
odoo_config_missing`, because a file the command made as root would not be readable by the container (the operator creates it as row
A4.7 says). A live file that does not carry the render marker (a hand-written one) must match the render option by option, secrets
included (compared in constant time) or the run stops with `RESULT: refused odoo_config_drift`, naming the differing option names
only, never a value. `activate` renames `.next` over the live file after the stop; a resumed run finds nothing left to rename. A
rollback runs the same install for the previous release (`install_odoo_config`: its own renderer, the same checks, the same owner
and mode) before it starts it, so there is one mechanism and no `.prev` copy: the previous release always rendered its own config
(a pre-stack one is refused before the run starts), and a hand-written file was adopted only because it said what the render says,
so the re-render is equivalent. `prepare` also refuses with `classification_dir_missing` when
`<LIWAN_CONTROL_STATE_DIR>/classifications` (bind-mounted read-only into Odoo, never created by Docker) is not a directory.

## Pre-stack cutover (one time)

A host whose served release predates the stack definition (it has `deploy/docker-compose*.yml` and no `deploy/stack/render.py`) is
refused with `previous_not_stack`: the release command could neither stop it nor roll back to it. Move it over by hand, once, as
root, with the owner's explicit go. This is one ordered list that follows the A4.4a procedure of
[environment-bringup.md](../../docs/operations/environment-bringup.md) (row A4.4b points here); staging has a `db` volume
whose bootstrap user is still `odoo`, so A4.4a is part of it. `<c>` is the served (pre-stack) commit, `<n>` the candidate commit,
`<project>` the compose project, `<state>` the owner pool's state directory, `/var/lib/liwan-release/<env>/pools/<pool>/state` (README "State: one directory per pool"); a host that has not run a pool-aware release yet still keeps it directly in `/var/lib/liwan-release/<env>`, and the first `run` moves it (A3.3 of the bring-up guide).

1. Delete the test tenants through the real deletion path and confirm none is left (A4.4a step 1): `node /opt/liwan/current/deploy/shared/backup-binding.mjs --list "$LIWAN_TENANT_REGISTRY_DIR/registry.json"` prints `[]` and `ls <odoo data dir>/filestore` lists no tenant folder. Stop here if either is not so.
2. Stop the worker first, so nothing provisions or charges meanwhile: `systemctl stop liwan-shared-worker.service`; `systemctl is-active liwan-shared-worker.service` prints `inactive`.
3. Keep what the manual rollback needs: `pg_dump` of every database you want to keep, and of the control database, which the first deploy migrates in its upgrade phase and reopens on the candidate's images in its start phase (the control project is `liwan-control`, outside the shared stack): as root, `PGPASSFILE=/etc/liwan-release/pgpass <LIWAN_RELEASE_PG_DUMP> -h 127.0.0.1 -p 15432 -U liwan_control -d liwan_control -f /root/liwan_control.pre-stack.dump`; `cp -p <LIWAN_SHARED_ODOO_CONFIG> <LIWAN_SHARED_ODOO_CONFIG>.pre-stack`; `cp -p <LIWAN_SHARED_COMPOSE_FILE> <LIWAN_SHARED_COMPOSE_FILE>.pre-stack` (the `composeFile` of `shared-runtime.json`; the first new activation overwrites it); `cp -p <state>/release.env <state>/release.env.pre-stack`.
4. Move the pre-stack release folder out of `releases/`: `mv /opt/liwan/releases/<c> /opt/liwan/pre-stack-<c>`.
5. Stop the old stack with its own five files and delete the two database volumes, exactly as A4.4a step 3, never `down -v`: `cd /opt/liwan/pre-stack-<c>/deploy && docker compose -p <project> -f docker-compose.yml -f docker-compose.shared.yml -f docker-compose.shared-commercial.yml -f docker-compose.production.yml -f docker-compose.host-link.yml --env-file <shared.env> --env-file <state>/release.env --profile restore down`, then `docker volume rm <project>_db_data` and, when it exists, `docker volume rm <project>_restore_db_data`. Check: `docker volume ls -q | grep -c -E '^<project>_(db_data|restore_db_data)$'` prints `0`.
6. `DB_ADMIN_PASSWORD` and the pgpass line, exactly as A4.4a step 4: put `DB_ADMIN_PASSWORD` (`openssl rand -hex 32`, different from `DB_PASSWORD`, never printed) in the shared env file and change the pgpass line for port 15433 to `postgres`. Check: `grep -c '^DB_ADMIN_PASSWORD=.' <shared.env>` prints `1`.
7. Move the release state aside, not deleting it: `mkdir <state>/pre-cutover && mv <state>/served.json <state>/release.env <state>/pre-cutover/` and `failed.json`, `halted.json`, `run.json` when present (`release.env` is already saved as `release.env.pre-stack` by step 3).
8. Put the candidate in place without building it by hand: `prepare` installs the worker dependencies and normalizes modes itself, so create no dependency marker. As the release user: `git clone --no-checkout https://github.com/tariiq222/liwan.git /tmp/liwan-src && mkdir -p /opt/liwan/releases/<n> && git -C /tmp/liwan-src archive --format=tar <n> | tar -x -C /opt/liwan/releases/<n> && rm -rf /tmp/liwan-src`, then `chmod 0755 /opt/liwan/releases && ln -sfn /opt/liwan/releases/<n> /opt/liwan/current`. Check: `python3 -B /opt/liwan/current/deploy/release/release.py status --environment <env>` prints `"served": null`.
9. Add the new keys to the shared env file: `LIWAN_RELEASE_TAG_POLICY`, `LIWAN_STACK_COMMERCIAL_EDGE`, `LIWAN_STACK_DB_HOST_LINK`, `LIWAN_ODOO_ADMIN_PASSWD`, `LIWAN_TENANT_STORAGE_FILES_DIR` and the `OCI_*` tenant-storage keys (empty), and fill the required values of A4.16 to A4.23 in [environment-bringup.md](../../docs/operations/environment-bringup.md) (`LIWAN_SECRET_KEYS` and `LIWAN_SECRET_KEY_ID`, the `ODOO_MAIL_*` set, the Authentica pair, `LIWAN_RESTORE_REGISTRY_DIR` and `AI_TOKEN_KEY`; the check `shared-required-values` reports any still missing or placeholder); create `<LIWAN_CONTROL_STATE_DIR>/classifications` when it is missing; then check the host with `python3 -B /opt/liwan/current/deploy/release/bringup.py --environment <env>` (every line `ok <item>` except `MISSING tenant-storage-files` and any `MISSING shared-required-values` still waiting for its values) and create that item as root with `python3 -B /opt/liwan/current/deploy/release/bringup.py --environment <env> --apply` (`created tenant-storage-files`: the directory and the naming key; the OCI signing key stays yours); `--apply` takes no item argument, so it also creates every other missing item it can create, and the check is re-run after it.
10. Install the Odoo config with the single recipe of row A4.7 (render the bundle from `/opt/liwan/current`, `install -o root -g 999 -m 0440`, validate on the host and in the container). The file from the pre-stack release stays as `.pre-stack`; the release adopts the new one and keeps its owner and mode.
11. Run the release job: `python3 -B /opt/liwan/current/deploy/release/release.py run --environment <env>`. With no `served.json` it is the first deploy; the `db` init scripts create `postgres` and `odoo` on the empty volume. Check: `RESULT: committed <n>`, then `systemctl is-active liwan-shared-worker` prints `active` (the `committed` step writes the permit and starts the worker; a start by hand is skipped while no permit exists, and it still exits 0).

Manual rollback (the first deploy failed or you stop before step 11 has committed): `systemctl stop liwan-shared-worker.service`. When `<state>/release.env` does not exist (`ls <state>/release.env`), the run stopped before `activate` wrote it, so nothing of the new stack started and the control database was not migrated: skip the next sentence and go to the state restore. Otherwise stop what the new stack started (`docker compose --project-directory /opt/liwan/current/deploy -p <project> -f <state>/stack/<n>/compose.yml --env-file <state>/stack/<n>/sizing.env --env-file <shared.env> --env-file <state>/release.env down`, without `-v`), then pause the control project, whose database the run migrated and whose services it may have reopened on the candidate's images: `docker compose -p liwan-control -f /opt/liwan/current/deploy/control-plane/compose.production.yml -f /opt/liwan/current/deploy/control-plane/compose.host-link.yml --env-file <shared.env> --env-file <state>/release.env stop control-api vendor-console`, and restore the control dump of step 3, because the old control API does not run on a schema migrated past it: `PGPASSFILE=/etc/liwan-release/pgpass psql -h 127.0.0.1 -p 15432 -U liwan_control -d postgres -v ON_ERROR_STOP=1 -c 'DROP DATABASE liwan_control' -c 'CREATE DATABASE liwan_control'`, then `PGPASSFILE=/etc/liwan-release/pgpass psql -h 127.0.0.1 -p 15432 -U liwan_control -d liwan_control -v ON_ERROR_STOP=1 -f /root/liwan_control.pre-stack.dump`. Restore the state: `rm -f <state>/run.json <state>/halted.json <state>/failed.json <state>/maintenance/active`, `mv <state>/pre-cutover/served.json <state>/`, `cp -p <state>/release.env.pre-stack <state>/release.env`; restore the files: `cp -p <LIWAN_SHARED_ODOO_CONFIG>.pre-stack <LIWAN_SHARED_ODOO_CONFIG>` and `cp -p <LIWAN_SHARED_COMPOSE_FILE>.pre-stack <LIWAN_SHARED_COMPOSE_FILE>` (the old `composeFile` of `shared-runtime.json`); put the folder back, `mv /opt/liwan/pre-stack-<c> /opt/liwan/releases/<c>` and `ln -sfn /opt/liwan/releases/<c> /opt/liwan/current`; start the old stack with its five files and `up -d --wait` (same files and env files as step 5); the old stack starts on empty volumes (step 5 deleted them), so when the upgrade phase ran or you need the data, restore the dumps of step 3 into it before the worker starts; start the control project again with the old release's own control files, `docker compose -p liwan-control -f /opt/liwan/releases/<c>/deploy/control-plane/compose.production.yml -f /opt/liwan/releases/<c>/deploy/control-plane/compose.host-link.yml --env-file <shared.env> --env-file <state>/release.env up -d --wait --no-build --pull never control-api vendor-console` (the restored `release.env` puts the old `LIWAN_IMAGE_TAG` back, so this starts the old images and pulls nothing); then `systemctl start liwan-shared-worker.service`, which on a unit that carries the fence does nothing while `/var/lib/liwan-release/worker-permit` does not exist and still exits 0: check `systemctl is-active liwan-shared-worker` and `ls -l /var/lib/liwan-release/worker-permit` instead of the exit code. Only the release command writes a permit, and its own rollback ending does so only after it has verified the previous ingress (`200` at `/favicon.ico`), so after this manual rollback the worker comes back with the next release run. After the first deploy has committed, the normal rollback applies instead.

## Legacy founding admission

The founding execution/refund boundary cannot adopt an old physical attempt merely because systemd stopped or the new
runtime gate is absent. The release therefore makes a read-only admission check after the worker drains, and again immediately
before activation. Its commands share a 30-second deadline; a failed command, missing field or unknown response is a refusal.
It does not kill an exec, terminate a database session, clear a gate or modify an attempt.

The check reads only durable attempt identities from the control database, without customer founding values or credentials.
An original active onboarding passes when its verified receipt and binding agree, including a tenant subsequently suspended
or retired through ordinary lifecycle. An exact execution record identifies a generation protected by the new closure
boundary. Otherwise only a reserved onboarding with no job, or a queued original job with fence zero, no attempt, no journal
and no receipt, can pass: its target database **and** filestore must be absent. A started, interrupted, inconsistent or
unresolved old generation remains a hold even when every process has disappeared. A pre-founding control schema and a
pristine first deploy require no attempt reconciliation; a rebuild must inspect the restored control database.

The shared database read refuses administrative client sessions on those founding targets or statements naming those exact
targets on `postgres`. It allows ordinary Odoo runtime connections and does not inspect unrelated database names. Docker
lists every container, including stopped or paused ones, only in `LIWAN_RELEASE_PROJECT` and `liwan-control`, then validates
each returned identity and project label. Every container must explicitly report `ExecIDs` as null or empty. A nonempty,
missing or malformed value is unknown physical work and blocks admission, regardless of the container's name. Other Docker
projects are neither inspected nor stopped.

A resumed `captured`, `stopping`, `snapshotted` or `opening` run repeats admission. Passing writes
`foundingAdmissionVersion` in the journal; this records that the release crossed this boundary, and never replaces a fresh
pre-upgrade check. An older journal already at `opened`, `committed` or `cleanup` without that version first enters
maintenance, fences and drains the worker, and proves admission before reopening or writing a permit. Current admitted
post-open runs keep their ordinary recovery behavior. Rollback does not require founding admission.

`founding_upgrade_unproven` means physical quiescence or its readback is unknown; inspect the two projects' container execs,
the worker/effect unit journals and the relevant database sessions. `founding_upgrade_unresolved` means a durable legacy
attempt or a supposedly untouched target needs reconciliation. Use that original attempt's job, journal, receipt and exact
registry identity to establish delivery or resolve the uncertain physical work through the owning recovery procedure before
retrying. Do not erase its row, lower a fence, remove a runtime gate or insert a fabricated execution/receipt to pass admission.
If the original history cannot be resolved, leave the upgrade held. Before the stop, the existing cancellation path restores
the previous release's worker permit; after the stop, the journal and maintenance fence stay in place. Operator rollback
remains available under its normal contract; there is no admission bypass or override.

## First rollout of the fence (one time)

For a host that already serves a release and has run a pool-aware release (its state is under
`/var/lib/liwan-release/<environment>/pools/<pool>/state/`, beside the pool's own `current` link). A fresh host needs none of
it: when it bootstraps from a `main` commit that carries the fence ("Bootstrap"), the checkout it runs and the unit bring-up
installs from it (A6.1 of the bring-up guide) already carry it. A host that still keeps its state directly under
`/var/lib/liwan-release/<environment>/` has no order here: its first pool-aware run seeds the pool's `current` from
`/opt/liwan/current`, so a link repointed first would make the run take the candidate for the served release. That host needs
the owner's decision before the fence reaches it.

The fence is a prerequisite, not a bootstrap exception. The release command that is served predates it: it writes no worker
permit, never inspects the unit and starts the candidate `proxy` together with the applications, so it cannot apply the first
candidate that carries the fence. Run by that driver, a fenced candidate ends `RESULT: incomplete <commit>
worker_not_ready`: it serves, but no worker starts, because the worker code fails closed without a permit and the fenced
unit skips the start; and on the old unit a reboot in a phase that could still roll back starts the worker again without a
permit. Do these in order, as root, with the owner's go:

1. Make the job run the new driver, with no unfinished run behind it (`release.py status --environment <env>` shows
   `"run": null`); if there is one, finish it with the served driver's `run` or `rollback` first, because a `run.json` of
   the previous driver that already holds snapshot records halts the new driver as `run_journal_unsupported` (the exact
   command is in that row of "Refusals of the fence"). Clone the
   candidate commit into `/opt/liwan/releases/<commit>` and repoint the link, as
   "Bootstrap" says (`ln -sfn /opt/liwan/releases/<commit> /opt/liwan/current`). Nothing served moves: the run reads the
   served release through the pool's own `current` link, and `prepare` installs the worker's dependencies into the checkout
   it finds. Check: `readlink /opt/liwan/current` names the new folder and `grep -c 'def require_worker_fence'
   /opt/liwan/current/deploy/release/release.py` prints `1`.
2. Install the fenced unit and reload systemd. Replace `/etc/systemd/system/liwan-shared-worker.service` with the
   candidate's `deploy/control-plane/liwan-shared-worker.service`, keeping the host's path adjustments (A6.1), review any
   drop-in, then run `systemctl daemon-reload`. `bringup.py --apply` writes only a missing unit and never reloads an
   installed one, so an installed unit that predates the fence is replaced by hand. Check:
   `python3 -B /opt/liwan/current/deploy/release/bringup.py --environment <env>` prints `ok shared-worker-unit`; until it
   does, `run` and `rollback` answer `RESULT: refused worker_unit_unfenced` and change nothing. Do not start the worker by
   hand: without a permit the start is skipped.
3. Run the job. In this one release the served proxy predates the gate, so the `503` page appears only when `opening` starts
   the candidate `proxy`; before that, visitors get the missing listener described under "The fence during a release".
   Check: the result line is `RESULT: committed <commit>`, `cat /var/lib/liwan-release/worker-permit` names that commit
   with `"state": "committed"`, and `systemctl is-active liwan-shared-worker` prints `active`. From the next release on the
   served proxy answers the `503` from the moment the marker is persisted.

If step 1 was skipped, the candidate serves without a worker: do step 2, repoint the link and run the job again; the new
driver resumes the run at `committed`, writes the permit and starts the worker. If step 2 was skipped, the job refuses
`worker_unit_unfenced` before anything changes: do step 2 and run it again.

## First rollout of the image sets (one time)

A host applies a candidate using its **served** release command. A new flag in a candidate does not change the
driver that installs it. The approved order for the managed service is staging first. The existing proof gates
still apply to every production operation. There is no production authorization in the staging path.

1. **Staging.** Only the isolated x86 test host named `staging` may opt into `LIWAN_RELEASE_STAGING_ROOT=1` in
   its protected release configuration. Use `customer` images, the `highest` tag policy and the staging signing
   key and proof directory. Configure neither incoming proof pair. Never use this role for real customers,
   the company or a demo host. Omission leaves the previous gate policy in force.
2. **Company.** With separate owner authorization, use the dedicated ARM host and `vendor` images. Under the
   approved sequence configure the `explicit` policy with the staging proof pair, the company's own signing pair
   and no self-referencing upstream pair. Verify the exact release before customers can take it.
3. **Saudi customer production and German OVH production.** Follow the
   [coordinated production release](../../docs/agents/integration-rules.md#coordinated-production-release-owner-decision-2026-12-31)
   after explicit approval and staging acceptance. The Saudi host uses `explicit` and `customer` images.
   Require both staging and company proofs for the same tag, commit and release document. Do not remove
   either gate or reuse a signing key as its own verification key. The separate OVH operator receives
   only public-site and customer runtime artifacts for its isolated demo. Switch new admissions in the
   same production window as the Saudi customer switch. Preserve active trials until expiry and cleanup.
   The existing single-host command does not coordinate the two destinations by itself.

### Local coordination of the two production targets

[`production_batch.py`](production_batch.py) is an operator-side library for the
[production window](../../docs/agents/integration-rules.md#coordinated-production-release-owner-decision-2026-12-31).
It has no live command, OpenShip integration or authority to release. Do not use the demo slot journal
as its journal. Use a separate private directory for one operation, shared by every operator of that
operation. Keep the deployment lock for the whole window. The library cannot fence another coordinator
using a different directory. Host executors must also enforce durable deduplication and fencing across restarts.

1. Bind the explicit release identity and the digests of the approved customer runtime images for each
   destination, website commit and build digest, and demo contract to one operation ID. Verify the exact
   document bytes, independent staging and company signatures, private staging acceptance and a separate
   protected production approval. No private signing material or raw evidence belongs in either command.
2. `prepare` is a bounded preflight. Both adapters must attest to their current inventory, health and
   last safe point without changing public routing or live data. Germany must verify the website, demo
   template and slot capacity. The Saudi executor must independently check its release gates.
3. `activate` is an explicit second step. It requires fresh readiness on both sides and rechecks the
   approval. It records intent before dispatch. The two hosts switch concurrently, without a guarantee
   of a simultaneous response. A timeout does not cancel a host operation.
4. `reconcile` reads both served identities before deciding the outcome. A mixed or unknown result
   requires a hold on **new German trials only**. Check the closure receipt. Preserve existing trials
   and Saudi customer traffic. Never automatically replay a migration, reopen admissions or restore
   backups. A closed demo still needs an authorized reopen and new verification before completion.

The injected adapters in [the tests](test_production_batch.py) exercise this contract with synthetic
destinations. Before any live use, prove host identity, protected evidence production, cross-operation
locking, recovery and independent external health checks on the actual deployment path.

### Transition from an earlier driver

- Inventory the **served** code, the actual image set, receipt and signing configurations, release journal and active
  sessions before creating a tag. A historical staging host may say `vendor` because releases with no vendor builds
  fell back to ordinary images. Once a release includes vendor twins, that setting would install private code on
  every workspace on the host. Refuse that combination before the hook can run.
- If the installed driver does not support the staging role, deliver the role-aware driver first in a release with
  **no vendor twins**, using the existing verified gates. Do not change a live pool's config mid-run. If its existing
  gates cannot accept a customer-only intermediate release, stop for a reviewed bootstrap and rollback plan.
- After the intermediate release commits, with no open run or recovery, verify both the driver and the signature.
  Prepare the protected staging configuration as one operation with the customer image set and the staging role
  together. Confirm effective configuration, permissions and signing capability before considering the image builds.
  Keep a protected copy of the preceding configuration, never credentials in source. A rollback to an older driver
  must also restore the configuration that driver understands, before any new operation.
- Register private `liwan-odoo-vendor` and `liwan-web-vendor` builds only after the staging transition is proved.
  Check both architectures, private package permissions and exact platform digests. An image built for the company
  does not authorize enabling the center on a shared host. Preserve the old console through its role and operating-day gates.

## arm64 vendor host (owner decision 2026-12-22)

The implementation allows the Liwan vendor pool to run `linux/arm64` or `linux/amd64`; the approved 2026-12-29 placement selects the dedicated Jeddah ARM host for company and primary CP services, with separate DB/services/credentials. Every customer pool stays `linux/amd64`. This image-platform support does not implement the cross-host executor split.

- A pool on a host platform its image set does not allow is refused before anything is fetched, as `pool_platform_refused`:
  the `customer` set allows `linux/amd64` only, the `vendor` set (the Liwan host) allows `linux/amd64` and `linux/arm64`.
  A customer pool on an Arm machine never falls back to another architecture. `run` does not refuse an unfinished run this
  way: it resumes it. Up to `snapshotted` a changed set ends or rolls it back as `image_set_changed`; a run interrupted during
  `upgrading` or `starting` rolls back as `interrupted`; one at `opening` or later is committed without a pull, and the next
  `run` is refused.
- A pull by digest succeeds for an image of any architecture, so after each pull the command inspects the image and refuses one
  whose architecture differs from the host's as `image_platform_mismatch`.
- The release document is uniform: every published reference records both `linux/amd64` and `linux/arm64`. A host on the old
  command still reads it (it takes the amd64 digest, and `images` names the amd64 digest), and an Arm host can bootstrap from
  the same document. `deploy/ci/publish.sh release` writes the document only after it computed the expected map itself (every
  published image on both platforms) and found every `<commit>` and `<commit>-arm64` tag in the registry, each digest's
  os/architecture equal to the platform it is recorded under, and the two digests of one image different. A document that
  already exists and is valid for the commit is final and is not rewritten, so a commit published before this change keeps
  its amd64-only document.
- CI cost: the arm64 leg runs only on release tags, as a second job in parallel with the amd64 one, natively on the
  GitHub-hosted `ubuntu-24.04-arm` runner (the repository is public, so hosted arm runners are free). Past runs of the arm64
  leg took 21 to 28 minutes. QEMU emulation was rejected: it is 4 to 10 times slower and would build the arm64 binaries
  under emulation.

What the company proof establishes for customer production: the commit, the exact document bytes (the proof signs
their `sha256`), the module upgrade and the data migration on real Liwan data, and the arm64 builds, because the host runs
them. It does not prove the amd64 binaries that customers pull. Those are first run by the publish job's checks (`image.sh`
smoke tests and scan on the amd64 runner) and by staging, which is an amd64 customer-set pool. On an Arm Liwan host the proof
chain therefore tests the code and the data path, not the amd64 images themselves.

After separate approval, configure the company ARM host as a vendor pool as in step 3 of
[First rollout of the image sets](#first-rollout-of-the-image-sets-one-time): `LIWAN_RELEASE_POOL_IMAGE_SETS=<its pool id>:vendor`,
the staging proof pair, `explicit` tag policy, its own signing pair `LIWAN_RELEASE_PROOF_KEY_FILE` and `LIWAN_RELEASE_PROOF_DIR`, and no upstream pair. The images arrive by
digest from the document, and the host takes the `linux/arm64` one.

## Config

`/etc/liwan-release/<environment>.env`, mode `0600`, owned by the running user. Required keys: `LIWAN_RELEASE_PROJECT`,
`LIWAN_SHARED_ENV_FILE`, `LIWAN_RELEASE_PG_DUMP`, `LIWAN_RELEASE_PG_HOST`,
`LIWAN_RELEASE_CONTROL_PG_HOST`, `LIWAN_RELEASE_ODOO_DATA_DIR`,
`LIWAN_RELEASE_DISK_PATH` (a path on the filesystem that holds the database volume and the filestores),
`LIWAN_BACKUP_KEYRING_DIR` and `LIWAN_BACKUP_KEY_ID`. A store is also required, in one of two forms: `LIWAN_RELEASE_BACKUP_STORE_ROOT`, or the five
`LIWAN_BACKUP_S3_*` keys (the capture key, which cannot delete; the release never prunes the bucket, the prune key belongs to `liwan-tenant-backup.service`). Once a tenant exists on the host, the absolute `LIWAN_TENANT_REGISTRY_PATH`
(`<LIWAN_TENANT_REGISTRY_DIR>/registry.json`, where `LIWAN_TENANT_REGISTRY_DIR` is the shared env file's key of that name) is
required too: the tenant capture reads the database and filestore binding from it. Other keys in the file reach the backup
pipeline through its environment.

The bring-up item `backup-destination` checks the canonical Riyadh OCI endpoint, region and bucket name for hosted
backup configuration. Local drill stores do not provide hosted storage evidence. Verify bucket placement, access and a
successful isolated restore independently as described in [A4.4d](../../docs/operations/environment-bringup.md#a44d-backup-bucket-policy).

`LIWAN_RELEASE_CANARY_TENANT` is the one optional key that becomes required: with two or more tenants it names the
`tenantId` that is upgraded and probed first ("The canary tenant"); below that it may stay unset.
`LIWAN_RELEASE_SNAPSHOT_GRACE_HOURS` is optional (default 24, `0` drops the snapshots at the commit): how long the pre-upgrade
snapshots stay restorable after a commit ("The snapshot grace period").

The proof keys are three in this file — `LIWAN_RELEASE_REQUIRE_PROOF_URL`, `LIWAN_RELEASE_PROOF_PUBLIC_KEY` and
`LIWAN_RELEASE_PROOF_KEY_FILE` — because they configure the release command and no stack service. `LIWAN_RELEASE_PROOF_DIR`
is the fourth and the only one the shared env file also carries (`deploy/environments/*.env.example` lists it alone): the
proxy mounts that directory, so the two files must name the same path.
The two verifying keys — `LIWAN_RELEASE_REQUIRE_PROOF_URL` (the HTTPS proof base URL ending in `/_liwan/release-proof/`)
and `LIWAN_RELEASE_PROOF_PUBLIC_KEY` (one or more pinned public key files, comma separated for the rotation window, each a
readable, non-symlink regular file owned by root under trusted non-writable parent directories that group and others
cannot write, `0644` root by convention, and never this environment's own signing key) — are
required on an environment with
`LIWAN_RELEASE_TAG_POLICY=explicit` and are a pair wherever they are set. A URL that is not HTTPS, one of the pair alone,
a pinned key that is this environment's own key — the same key, whatever encoding its file uses, which the release derives
from `LIWAN_RELEASE_PROOF_KEY_FILE` itself rather than from the `.pub` beside it —
or the pair missing on an `explicit` environment, is `RESULT: refused invalid_config`: no image is pulled and nothing
stops. An environment with `highest` may leave both unset: it then verifies nothing and logs one line on every release
saying so.
The signing side is `LIWAN_RELEASE_PROOF_KEY_FILE` (the Ed25519 private key, a readable, non-symlink regular file, mode
`0600`, owned by root under trusted parent directories) with
`LIWAN_RELEASE_PROOF_DIR` (the directory the edge serves); bring-up generates the key and its matching `.pub` beside it
once and never replaces them (row A4.7a). The directory is also the proxy's read-only mount, so the shared env file must
name the same path: the release writes `<LIWAN_RELEASE_PROOF_DIR>/<commit>.json` and the edge serves only that directory.
In `prepare`, before anything stops, a missing or invalid signing key is `RESULT: refused proof_key_invalid`, a missing
directory is `RESULT: refused proof_dir_missing`, and an unset `LIWAN_RELEASE_PROOF_KEY_FILE` logs one line noting that
this environment signs nothing so no other environment can pin its releases; a signature that fails at the last step is
`RESULT: incomplete <commit> release_proof_failed`. The fetch enforces one overall deadline (10 seconds) across connect,
TLS, headers and body reads (`staging_proof_missing` when exceeded): it runs in a worker thread the command stops waiting
for at that deadline, so a server that drips its headers cannot hold the run and its lock. The body cap is 8192 bytes
(`staging_proof_invalid`). The tests of the signer, the transport and every accepted outcome are in
`deploy/release/test_proof.py`.

The image set and upstream proof belong in the protected release file. `LIWAN_RELEASE_POOL_IMAGE_SETS` is a comma list of
`<pool>:<customer|vendor>`: a pool it does not name runs `customer`, and an unknown set, a pool the environment does not
declare, a duplicate or a malformed entry is `RESULT: refused invalid_pools` before anything stops. `LIWAN_RELEASE_UPSTREAM_PROOF_URL`
and `LIWAN_RELEASE_UPSTREAM_PROOF_PUBLIC_KEY` are a pair with the same format and checks as the staging pair (an HTTPS base URL
ending in `/_liwan/release-proof/`, pinned public key files, never this environment's own signing key), naming where the Liwan host
publishes its proof and the key that signs it. Except for the explicit staging root, a pool on the `customer` set needs the pair; a pool on the `vendor` set must not
have it and needs the signing pair `LIWAN_RELEASE_PROOF_KEY_FILE` and `LIWAN_RELEASE_PROOF_DIR` instead.

Set `LIWAN_RELEASE_STAGING_ROOT=1` only in the protected `staging.env` of a role-aware driver. Leave it absent
everywhere else. Follow the [verified order and transition](#first-rollout-of-the-image-sets-one-time).
The verified run stores `stagingRoot` as a boolean. Runs without the field predate this role and are treated as non-root.
Never switch roles during an unfinished journal. The role must be absent outside this one staging configuration.
Wrong environment, policy, image set or architecture, incomplete signing credentials and incoming proof settings are
configuration errors. Rollback remains a separate recovery action under its existing rules.

The first deploy of a host skips the backup, so a host can pass its first release and fail its second on any of the items
below. Each one ends the run with `RESULT: rolled back backup_failed`; the job log carries the symptom line.

| Item | Rule | Symptom in the job log |
| --- | --- | --- |
| `LIWAN_BACKUP_KEYRING_DIR` and `LIWAN_BACKUP_KEY_ID` | an absolute path to a directory of mode `0700` that holds one file per key id (`[a-z0-9_-]{1,32}`), each of mode `0600` or `0400` with one line of 16 to 1022 bytes (for example the output of `openssl rand -hex 32`), and the id of the file new captures use. Keep a copy of every key off the host; rotation and retirement are in [OPERATIONS.md](../OPERATIONS.md). The rule is owned by [control-plane-backup-restore.md](../../docs/operations/control-plane-backup-restore.md) | `backup_pipeline: LIWAN_BACKUP_KEYRING_DIR must name the backup keyring directory` (a missing id, a wrong mode, a missing key file or a wrong length is refused with its own message) |
| `LIWAN_TENANT_REGISTRY_PATH` | the absolute path of the tenant registry file, `<LIWAN_TENANT_REGISTRY_DIR>/registry.json`. Required once a tenant exists; without it, or with a relative path, the tenant capture cannot name the database and filestore | `backup_pipeline: LIWAN_TENANT_REGISTRY_PATH must be an absolute tenant registry path` |
| store | `LIWAN_RELEASE_BACKUP_STORE_ROOT`: a directory path, created if absent; the release passes it as `--store-root` and the encrypted copy stays on the host's filesystem. Without it the pipeline uses a bucket and reads `LIWAN_BACKUP_S3_ENDPOINT`, `LIWAN_BACKUP_S3_REGION`, `LIWAN_BACKUP_S3_BUCKET`, `LIWAN_BACKUP_S3_ACCESS_KEY` and `LIWAN_BACKUP_S3_SECRET_KEY` from this file. The store root is optional only when all five S3 keys are present | `backup_pipeline: LIWAN_BACKUP_S3_ENDPOINT is required` (the first missing S3 key is named) |
| `LIWAN_RELEASE_PG_DUMP` | the real binary, for example `/usr/lib/postgresql/16/bin/pg_dump`, not `/usr/bin/pg_dump`. On Debian and Ubuntu the latter is a symlink to `/usr/share/postgresql-common/pg_wrapper`; the release resolves the symlink and so runs the wrapper under its own name, which exits 1. Check with `readlink -f` that the configured path is its own target | the captures run `pg_dump` themselves, through `python3 -B -m deploy.backup capture`: a wrong path exits 2, and the job log holds only `backup_pipeline: pg_dump is not an existing file`; a `pg_dump` that fails reports only `backup_pipeline: pg_dump failed with exit code 1`. A capture runs `pg_dump` with captured output and discards it, so neither `pg_dump failed; no success manifest written` nor `pg_dump`'s own stderr reaches the job log |

A tenant using external attachments needs an operator-provided `LIWAN_TENANT_BACKUP_STORAGE_CONFIG` as described in
[the storage runbook](../OPERATIONS.md#registry-bound-external-attachments). An unsupported storage reference stops the
release with `object_storage_unsupported`. Correct the binding, permissions or storage configuration before retrying.

After a failed run the same commit is answered `nothing to do: <commit> failed before (...)` until `release.py rollback` clears
`failed.json` (see Result and exit code and State); then run the job again.

Alert channels are read from the same file. One complete channel is `LIWAN_ALERT_SMTP_HOST`, `LIWAN_ALERT_SMTP_FROM` and
`LIWAN_ALERT_SMTP_TO` (optional `LIWAN_ALERT_SMTP_PORT`, `_USER`, `_PASSWORD`, `_STARTTLS`), or `LIWAN_ALERT_TELEGRAM_BOT_TOKEN`
with `LIWAN_ALERT_TELEGRAM_CHAT_ID`. With none, `deploy/alerts.py` exits 2 and the alert is lost; the release logs the reason.

The path comes from `LIWAN_SHARED_COMPOSE_FILE` in the shared env file (the same key `init-host.sh` reads for the `composeFile` of the
worker's `shared-runtime.json`); it is not a release config key. Before anything stops (the `verified` phase), the run refuses with
`RESULT: refused invalid_shared_env` when the key is missing or not an absolute path, when its directory does not exist or is not
writable, or when the shared env file is owned by root and unreadable by group and others (the effect account, which reads the
rendered copy through the `docker` group, could never read it). At each activation, after `release.env` is written and before any service or the worker starts, the run renders the
shared stack (the one stack definition `deploy/stack/compose.yml` of the candidate, every profile) to that path with `docker compose config --format json`, through
a temporary file and an atomic replace. The file holds the shared env file's secrets, so it takes that file's owner, group and
mode. A rollback renders it again for the restored release, so the worker and the running stack always describe the same release.
A failed render fails the run (`shared_compose_render_failed`) and the usual rollback applies. In the rollback the file is
rendered for the previous release after the snapshots are swapped back and before any of its services starts, so a failed
render there halts the run (exit 5, `RESULT: halted shared_compose_render_failed`) with the marker in place, no proxy and no
permit.

Database access for the backup: the tenant `db` is published on `127.0.0.1` by the stack's `LIWAN_STACK_DB_HOST_LINK=true`
block (`deploy/stack/compose.yml`), and the control-plane database by `deploy/control-plane/compose.host-link.yml`. The ports are
read from the shared env file, not the release config: `LIWAN_DB_HOST_PORT` (default `15433`) and `LIWAN_CONTROL_DB_HOST_PORT`
(default `15432`), the same keys the stack interpolates. Set

```
LIWAN_RELEASE_PG_HOST=127.0.0.1
LIWAN_RELEASE_CONTROL_PG_HOST=127.0.0.1
PGPASSFILE=/etc/liwan-release/pgpass
```

`pg_dump` runs with `--no-password`, so the passwords come from the `PGPASSFILE` key: a root-owned file of mode `0600`
with one line per database user (`host:port:*:user:password`: the `postgres` admin role on port 15433 and `liwan_control`
on port 15432). The pgpass file necessarily repeats the two ports, so change them there too. The key reaches the backup
pipeline like every other key of the config.

## Rehearsal of the control migration

The migration of the control database normally runs inside the maintenance window, after the stop and the snapshots, so a
night would be spent on a database the new build turns out to refuse. Before anything stops, the release therefore restores
the control copy it just captured into a uniquely named scratch database with
`deploy/control-plane/restore_control_plane.py restore` (the disaster-drill tool and its verification, so there is one restore
path), and runs `control-migrate` of the candidate's own image on that copy. `upgrade` then runs the same migration on the
served database, which the rehearsal has already proven.

- The capture receipt pins the exact control artifact across retries. An occupied rehearsal target stops the run.
  The restore, migration and cleanup use the same unique name. Cleanup checks the database identity returned by the restore and parks the name inside a transaction before dropping the verified scratch target. If the attempt stops before confirming the
  target, investigate the retained scratch database and restrict access before resuming. A new attempt will not
  remove an unidentified copy.
- The scratch database is created for `liwan_control_owner` and restored in that role's session (`--owner-role`), so the copy is the owner's as a
  served database is. The candidate's control database URL is derived inside the container from `CONTROL_MIGRATION_DATABASE_URL` (the owner's); the password never
  reaches a command line, and a URL that cannot be pointed at another database refuses instead of migrating the served one.
- A restore or migration that exits non-zero ends the run with `RESULT: rolled back control_migration_rehearsal_failed`, in
  the `captured` phase: the served release never moved, nothing entered maintenance and the production database was not
  touched. `rollback` clears the record and the next run tries again.
- The log names the version the migration found and the one it left, for the rehearsal and again for the served database:
  `[control-plane] schema_migrations 83 -> 84`. A database with no applied migration reads `empty`, and one whose version
  this build does not know is refused rather than migrated.
- The rehearsal needs `psql` and `pg_restore` of the same version, in the directory of the configured
  `LIWAN_RELEASE_PG_DUMP` (the release passes them as `--psql` and `--pg-restore`, so no `pg_wrapper` symlink is run under
  its own name), plus the keyring and store of the capture: it reads the encrypted artifact this run wrote.
- The disk check of `prepare` counts the snapshots, not the restored copy: a control database large enough to exhaust the
  free space during pg_restore fails as `control_migration_rehearsal_failed` rather than filling the volume.

## Control database roles

The control plane's services connect as `liwan_control_app`, which owns nothing and cannot change the schema; `control-migrate` connects as
`liwan_control_owner`, which owns the database; `liwan_control` stays the bootstrap superuser of the container, for tooling only
(runbook: `docs/operations/control-plane-deployment.md`, "Database roles"). Before the rehearsal and again before the production
migration the release brings `control-db` up and runs the candidate's `deploy/control-plane/ensure-roles.sh` as that superuser inside the
container: it creates or aligns the roles, hands the database and everything in `public` to the owner and asserts it, and changes no data.
The passwords are read from `control-db-owner-password` and `control-db-app-password` in `LIWAN_CONTROL_PRIVATE_DIR` (written by `init-host.sh`)
and reach `psql` on standard input only. A failure ends the run with `control_roles_failed` before maintenance (when it fails at the
capture) or rolls the release back (inside the window). `prepare` refuses a shared env file without an absolute `LIWAN_CONTROL_PRIVATE_DIR`
or a `LIWAN_CONTROL_MIGRATE_ENV_FILE` that names a regular file (`invalid_shared_env`).

Rolling back across the release that introduced the roles is one-way: the snapshot is taken after the ownership moved and before the grants,
and the previous build connects as the superuser, so the operator puts the superuser URL back in the control env file and
`/etc/liwan/shared-worker.env` by hand before it starts. An `emergency-restore` across that release is the same one-way step
and needs the same edit before it runs ("Emergency restore of a committed release").

## Database roles

The tenant database has two roles. `postgres` is the superuser the `db` image bootstraps with (password `DB_ADMIN_PASSWORD`); only tooling
uses it: every `psql` the release runs (snapshot, drop, rename, ACLs), the `pg_dump` of the capture and the pgpass line for port 15433.
`odoo` is a plain login role (no superuser, createdb, createrole, replication or bypassrls, no memberships, owns no tenant database); Odoo,
the `-u` upgrade run, the smoke run and pgbouncer connect as it, and the release grants it `CONNECT` on every tenant database. Its `CREATE`
on the `public` schema lives inside each tenant database and is carried by the snapshot copy, so a rollback needs no schema grant.

Session rule: no tenant-controlled code ever runs in a superuser session. Every `psql` of the release connects to the `postgres` database
only and never opens a session inside a tenant database. Whatever reads or writes tenant tables logs in as `odoo`. The one admin session
inside a tenant database is the `pg_dump` of the capture. The tenant template is not a tenant database: its build runs the fixed bootstrap
(`tenant_bootstrap_sql`) as `postgres` in the still empty `_build` database, and a copy needs no admin session inside the new tenant database at all. The release checks this with a single SQL assertion run as `postgres` (`runtime_role_assertion_sql`), in the prepare
step when a release is already served, before the first image pull and the first admin size query (`RESULT: refused runtime_role_rejected`, nothing stopped
and the served release untouched; the candidate is recorded in `failed.json`, so the schedule alerts once per candidate and `rollback` clears it), again at the capture step with the tenant
databases of the stopped worker (the same refusal, recorded the same way, with the worker's permit returned), and in the start step before any application starts (the run rolls back). A volume that still has a privileged `odoo` or no
`postgres` role fails both checks. The refusal is recorded (`failed.json`) only when the output names the role problem (a rule of `RUNTIME_ROLE_RULES`, or
`role "postgres" does not exist` / a failed authentication of `postgres`); any other failure of that SQL (a `db` container that is restarting, a timeout) is the
ordinary `runtime_role_check_failed`, rolled back or retried by the next run, and never persisted.

The assertion also guards the cron of every tenant (owner decision 2026-12-14). Odoo serves, and runs cron on, every database the runtime role can connect to, and one
database whose schema lags the code stops the cron of all tenants. So the role must own no database at all (`database_owner_rejected`), and every non-template database
other than `postgres` that accepts connections and on which it holds an explicit `CONNECT` entry must be bound by the tenant registry (`unbound_database_granted`).
The registry's bound list comes from `backup-binding.mjs --databases` of the candidate's checkout and counts retired tenants (their database stays until the drop). The
refusal names the databases (`unbound_database_granted: cap_tpl`); the fix is to drop the stray database. It is never granted away and never bound to make the release pass. The two refusal points differ:
the prepare step asserts every rule except the binding one (`RULES_AT_ANY_TIME`), because the worker still runs and a tenant being provisioned holds `CONNECT` before the registry binds it;
the binding rule is asserted at the capture step, after the worker was drained, so a refusal there has stopped nothing but the worker, which gets its permit back. Both record the candidate in `failed.json`, so `rollback` comes first. The list
is read once at the inventory step and kept in the run record, so the capture, start and rollback checks use the same list; a record written before that field existed reads the registry once where it needs the list and is refused as
`bound_databases_unreadable` when the registry cannot be read. The rule
uses the same predicate as `odoo-addons/liwan_shared_dbselect`, and `deploy/release/test_tenant_postgres.py` proves it on a throwaway cluster.

The release does not convert such a volume: the cutover of an existing host is an operator step (bring-up guide, A4.4a) and MUST be done BEFORE the first release that carries
this change. That first release is driven by the release command that is already served (the job runs `/opt/liwan/current/deploy/release/release.py`), which has no
assertion, so `runtime_role_rejected` protects only releases that already run the new code. What protects an operator who forgot is different: the `db` health check in
both compose files requires the `postgres` role to log in (`psql -U postgres -d postgres`), so on an old volume (bootstrap role `odoo`) `db` never turns healthy,
`up --wait` fails and even the older command rolls back; and `ensure_secrets.sh` does not generate `DB_ADMIN_PASSWORD`, so a host without it is refused at the render check.

## Bootstrap (first run on a fresh host)

`/opt/liwan/current` is always a symlink into `/opt/liwan/releases/<commit>`. `run` and `rollback` refuse with
`RESULT: refused current_not_symlink` when the path exists and is a real directory, with `RESULT: refused current_dangling` when it is a symlink to a folder that does not exist, and with `RESULT: refused current_missing` when the pool state records a served release but `<pool>/current` is not there at all (the migration seeds that link from `/opt/liwan/current`; with neither there, link it by hand to what the pool serves), before anything changes. Clone the
bootstrap commit into `/opt/liwan/releases/<commit>`, then `ln -s /opt/liwan/releases/<commit> /opt/liwan/current`.
The Openship job command path stays `/opt/liwan/current/deploy/release/release.py`; later runs move the symlink.

Install the `liwan-shared-worker.service` unit of this checkout before the first run and do not start it: the unit carries
`ConditionPathExists=/var/lib/liwan-release/worker-permit`, so it starts only once the `committed` step has written that
permit and started the worker. `run` refuses `worker_unit_unfenced` when the unit systemd has loaded is another one.
The control-plane migration needs no manual start of `control-db`: `docker compose run` starts the dependency and waits
until it is healthy.

## Rebuild

`rebuild` brings a host that was lost and rebuilt back to serving when its restored control plane already lists tenants.
`run` cannot: a host with no served release is a first deploy, and a first deploy refuses a registry that lists tenants
(`bootstrap_with_tenants`). The command is not drilled on a host yet; its steps are covered only by the fake-command tests in
`deploy/release/test_rebuild.py`, and the time it needs for `-u` and the probes on about 40 tenants is not measured.

```sh
python3 -B /opt/liwan/current/deploy/release/release.py rebuild --environment <env> --tag release/19.0.X.Y.Z
```

### Rebuild from pinned approvals

For an empty replacement host, use the same `rebuild` command with an approved recovery plan. Prepare and verify keys,
passwords, provider configuration and the matching release as in [the host runbook](../../docs/operations/host-rebuild.md)
before starting. Do not activate timers or the worker while a rebuild waits. The plan never grants access to a live host.

The timer of the hourly prune is the one the bring-up enables by itself. When it runs while a rebuild waits it is harmless: it is refused
`run_unfinished`, drops nothing, reads no tenant and leaves the journal as it is, and the unit shows failed every hour until the rebuild
ends. A `rebuild` call that starts in the seconds it holds the lock is refused `lock_held`; run it again.
`systemctl disable --now liwan-snapshot-prune@<env>.timer` silences it meanwhile, and `bringup.py --apply` enables it again.

Prepare the exact references using the matching installation's trusted backup read environment and keyring.
Use `python3 -B -m deploy.backup pin --control-plane --kind hourly` and, per tenant,
`python3 -B -m deploy.backup pin --tenant <id> --kind daily`. Choose the kind and optional
`--captured-at YYYY-MM-DDTHHMMSSZ` from the incident window. Without a registry on a fresh machine, supply the
independently known original database with `--source-db` and leave `LIWAN_TENANT_REGISTRY_PATH` unset for this
preparation step. Where a registry is configured its binding must agree. A pin authenticates the outer manifest and
records the expected scope. The restore checks the database inside the archive and revalidates the binding. Resolve
ties by kind. A manual candidate cannot be used here.

Use one private, regular, absolute, unlinked plan file (0600, owned by the executing operator). Its top-level fields are
`version` (integer 1), `environment`, `tag` (exact release tag) and `targets`. Each target contains exactly `artifact_ref`
(the complete object returned by `pin`, with `source`, `scope`, `kind`, `captured_at` and `manifest_sha256`) and
`approved_until` (UTC, `YYYY-MM-DDTHH:MM:SSZ`). Include control and every non-retired tenant exactly once.
No credentials, shell commands, arbitrary endpoints or target directories belong in the plan. The deployment sets
`LIWAN_RELEASE_RECOVERY_CONTROL_ENV_FILE` and `LIWAN_RELEASE_RECOVERY_TENANT_ENV_FILE` if the private backup
environment files differ from `/etc/liwan/control-backup.env` and `/etc/liwan/tenant-backup.env`. Supply a private
`PGPASSFILE` in release configuration for the bootstrap connection. For external storage see
[the attachment requirements](../OPERATIONS.md#registry-bound-external-attachments).

Run the following calls separately on the replacement host. Stop and read the reason after every call. A waiting
checkpoint exits 3. Do not chain these commands or acknowledge a check before performing it.

1. After verifying the off-host keys, run `release.py rebuild --environment <env> --tag <tag> --restore-plan <path> --confirm-recovery-keys`.
   The first call prepares the databases and saves the plan to the existing release journal.
2. Run `release.py rebuild --environment <env> --tag <tag>`. This restores the pinned control database into the
   expected empty bootstrap target. Inspect the receipt and reconcile payments, subscription and entitlement changes
   while workers remain stopped. Stop on any ambiguous payment or data-loss decision.
3. Only after reconciliation, append `--confirm-financial-reconciliation` to the command in step 2. The registry is
   republished, checked against the planned set, then each tenant is restored and verified. Check each loss window
   and any remaining manual configuration before authorizing service startup.
4. At the service checkpoint append `--start-restored-services` to the command in step 2. The existing version checks,
   upgrade and readiness probes still apply. Finish the timers, routing, DNS and external checks in the host runbook.

To resume after a completed checkpoint use the same environment and tag. The journal retains exact references and
target identities. Never replace the approved file with newer snapshots. A started mutation with no confirmed record,
changed target, incomplete remote upload or expired unused authorization requires operator inspection. No automatic retry
may overwrite an occupied database or filestore. These commands do not perform DNS cutover, financial reconciliation
or recovery of external keys.

### Operator-managed rebuild

Without a plan the same command line runs twice, with the operator's restores between the calls. The operator names the release with `--tag`
under any tag policy, because the highest tag is not necessarily the one the lost host served. The newest `release-...`
catalog version in the restored control database and staging's job history name it. The staging proof is checked exactly as
for `run`, before the document image is pulled, and nothing skips it.

**First call.** Refused (exit 2, nothing changed) when `served.json` exists (`rebuild_host_serves`), a halt record exists
(`halt_record_present`) or an ordinary run is unfinished (`run_unfinished`). Otherwise it runs `prepare` unchanged, writes
`release.env`, the shared compose file and the `current` link (`activate`), starts only `db` and `control-db`, and makes
the control roles. It records the run as mode `rebuild`, phase `restoring`, and ends with `RESULT: waiting <commit> restore`
(exit 3, no halt record). No application starts and no worker permit is written. A first call that was killed resumes
from its journal when the same command is run again, and a rebuild that was abandoned with `rollback` starts over from this call
(with tenants restored already, as in "Starting over" below).

**Between the calls** the operator restores the control plane into `liwan_control`, recovers the registry, and restores
each tenant with `restore-original`. `<pool state>` is `/var/lib/liwan-release/<env>/pools/default/state`.

- Create the record directory first: `mkdir -p <pool state>/runs/<commit>/restore`. `restore-original` needs the parent of
  its `--record` path to exist and writes each tenant's record to `<pool state>/runs/<commit>/restore/<tenantId>.json`.
- The control plane restore (`restore_control_plane.py restore --target-db liwan_control --replace-empty`) takes
  `--scratch-root <pool state>/runs/<commit>/restore/control`, a path that must not exist yet. Its record is then
  `<pool state>/runs/<commit>/restore/control/control-plane-restore.json`, which the second call reads.

**Second call.** With the run at `restoring`, the same command checks everything before it changes anything. Each refusal is
exit 2, leaves the journal as it was and issues only reads and the version check:

| Reason | What is wrong |
| --- | --- |
| `rebuild_tag_mismatch` | `--tag` is not the tag of the unfinished rebuild |
| `rebuild_no_tenants` | the registry lists no tenant |
| `restore_record_unreadable` | a record is not a JSON object |
| `tenant_restore_record_missing` | a non-retired tenant has no record |
| `tenant_restore_unverified` | the record lacks `restore_verified: true`, or its `tenant` or `database` is not the registry's, or `bucket_references` is not a number |
| `tenant_restore_bucket_references` | the restored external references lack a verified storage binding or a matching count of verified objects |
| `tenant_database_missing`, `tenant_filestore_missing` | the database is not in `pg_database`, or its filestore folder is missing |
| `control_restore_missing`, `control_restore_unverified` | no control plane record, or it lacks `restore_verified: true` and `target_db` `liwan_control` (an empty `liwan_control` exists on every new host, so only the record tells it from a restored one) |
| `canary_required`, `canary_unknown`, `canary_disabled` | the canary config of two or more tenants, as in "The canary tenant" |
| `tenant_database_closed` | a tenant database does not accept connections (`datallowconn` is false); the message gives the `ALTER DATABASE ... ALLOW_CONNECTIONS true` that opens it |
| `runtime_role_rejected` | the role check of `run` (a plain login runtime role that owns no database, holds no `CREATE` on a bound one besides its owner, and has no explicit `CONNECT` on a database the registry does not bind) fails on a restored database; it runs here, before any Odoo shell opens one |
| `restored_version_refused` | `deploy/odoo/restored_version_check.py`, piped into an Odoo shell on each tenant database, did not exit 0 and print `RESTORED_VERSION_OK` alone on a line, or printed a `RESTORED_VERSION_REFUSED` line: a tenant has an installed module (every installed module with a manifest in this checkout) newer than this checkout, or one the checkout lacks. Rebuild with the release the host was running |
| `rebuild_gate_failed` | a read it needs (the database list) failed |
| `tenant_registry_unavailable`, `invalid_tenant_registry` | the tenants or the bound databases of the registry could not be listed (the log says so when the listing did not answer within 10 seconds), or an entry is invalid |
| `runtime_role_check_failed` | the role check could not be made, for another reason than the role (a `db` container that is restarting) |

When all pass, the run continues with the ordinary steps and nothing of its own: the canary, `upgrade` (`-u base` and `-i`, the log
guard and the smoke check of every tenant, then the control migration, which never sets `CONTROL_ALLOW_EMPTY_DATABASE`),
`start`, the sign-in and API and cron probes of every enabled tenant, `open`, the commit with `served.json` and the worker
permit, the proof and the cleanup. Neither `served.json` nor the permit is written before the probes pass.

A failure before the open halts like a first deploy: the stack stops, then the databases the canary had closed are opened again
(after the stop, so no cron of the candidate picks one up on the old schema), the halt record is written, and nothing is served.
If opening one fails, the halt is `tenant_reopen_failed` (exit 5) with the stack still stopped, and `rollback` repeats it. Then start over as below (the restored databases,
filestores and records stay). A tenant whose upgrade was half applied is dropped and restored again by
hand first. A rebuild killed before the upgrade resumes with the same command and takes the backup hold again; one killed at or
after `opened` resumes the same way and ends `committed`.

**A failure after the checks and before the stop** (phases `quiescing` and `captured`: the registry stopped answering, for example) ends the
rebuild without a halt: `rolled back <reason>` (or `refused <reason>`) with the candidate in `failed.json` and no worker started. The restored
databases, filestores and records stay. Fix the cause and start over as below.

**Starting over with the restored databases in place.** The first call checks the database role before it knows any tenant, so every
restored database the `odoo` role can connect to is a stray one to it: it refuses `runtime_role_rejected` with
`unbound_database_granted: <names>`. The databases are therefore closed to connections for the first call and opened again for the second. No
application runs in between, and nothing in them changes.

1. `docker start <LIWAN_RELEASE_PROJECT>-db-1` when the database is down: a rollback of a rebuild needs it. Then `rollback`, repeated until it answers
   `nothing to do: the halt record is cleared and no run is unfinished`. A rebuild that was killed after its stop needs it twice: the first one
   ends the run as `halted operator_rollback`, the second clears that halt.
2. Close every database the registry binds, as root:

   ```sh
   for db in $(node /opt/liwan/current/deploy/shared/backup-binding.mjs --databases <LIWAN_TENANT_REGISTRY_DIR>/registry.json); do
     docker exec <LIWAN_RELEASE_PROJECT>-db-1 psql -U postgres -d postgres -c "ALTER DATABASE \"$db\" ALLOW_CONNECTIONS false"
   done
   ```

   A `does not exist` answer for a retired tenant is expected: its database is not restored.
3. The first call, in the operator-managed form: without `--restore-plan` and its confirmations, also when the rebuild had begun from pinned
   approvals. The plan was journaled in the run that ended, and with it the call refuses a registry that holds data. It ends
   `waiting <commit> restore`. If it was made too early and refused, go back to step 1: the refusal is recorded in `failed.json`.
4. The same loop with `ALTER DATABASE \"$db\" ALLOW_CONNECTIONS true`. The second call refuses one that is still closed (`tenant_database_closed`).
5. The second call. It restores nothing: it reads the records of the restores that were made.

**A failure during or after the control migration.** The rebuild takes no snapshot of `liwan_control` and the run keeps no
note that its migration started, so the second call cannot tell a restored control database from one the failed attempt already
migrated: the record still says verified. A halt in `starting`, or in `upgrading` with the `control-migrate` command in the
log, leaves it migrated. Do this by hand before the second call:

1. Steps 1 to 4 of "Starting over" above (the first call starts `control-db` and leaves the control services stopped).
2. Drop the database as the bootstrap superuser, in the form the release uses for its own queries:
   `docker compose -p liwan-control -f /opt/liwan/current/deploy/control-plane/compose.production.yml -f /opt/liwan/current/deploy/control-plane/compose.host-link.yml --env-file <LIWAN_SHARED_ENV_FILE> --env-file <pool state>/release.env exec -T control-db psql -U liwan_control -d postgres -c 'DROP DATABASE liwan_control WITH (FORCE)'`.
3. Remove the old record: `rm -r <pool state>/runs/<commit>/restore/control` (`--scratch-root` refuses a path that exists).
4. Restore the control plane again into `liwan_control` as above (the database is gone, so the restore creates it; with
   `--replace-empty` it also accepts a database that exists and is empty), and check the registry still lists the same tenants.
5. The second call. While a rebuild is unfinished `run` refuses with `rebuild_in_progress`, and `rollback`
cancels a rebuild that waits in `restoring` or has not stopped anything yet.

In operator-managed mode the manual steps include choosing the tag, the control plane restore and its reconcile, the registry recovery, the `restore-original`
loop, the backup timers, the Openship route and DNS, the credentials of outside providers and the loss report.

## Edge check (staging host)

`edge_check.py` is a standalone script (release.py never calls it). It checks a host behind the Openship edge, as staging is. Example:

```sh
python3 -B /opt/liwan/current/deploy/release/edge_check.py --host app.example.com --min-days 21 \
  --route-file /path/app.route.json --target http://127.0.0.1:18080 --vhost-file /etc/nginx/conf.d/app.conf \
  --cert-file /srv/liwan-staging/control/private/control-tls.crt
```

It prints one line per failed check (a network, TLS, file, JSON or `openssl` error is a failed check, not a traceback) and exits 1, or
prints `RESULT: edge ok` and exits 0. Passing none of `--host`, `--route-file`, `--vhost-file` and `--cert-file` is a usage error
(exit 2), so a job with an empty argument list cannot stay green. `--cert-file` is repeatable and names a PEM certificate that must
have `--min-days` left (read with `openssl x509 -enddate`); the daily job lists the control CA and the two internal leaf
certificates (`control-ca.pem`, `control-tls.crt`, `effect-tls.crt`), whose expiry `init-host.sh` only reports when someone runs it. `--host` is requested over
HTTPS at `/favicon.ico` (`HTTPS_PROBE_PATH` in `edge_check.py`) with certificate verification (2xx/3xx passes) and its certificate must have `--min-days` left;
the path is not `/` because the guard refuses `/` on the prospect host with 403 when no tenant is named, while `/favicon.ico` is allowed with or without a tenant and the web container serves it; `--route-file`
is an Openship `.route.json` whose `targetUrl` must equal `--target`; `--vhost-file` must contain
`proxy_set_header Host $host`, `$proxy_add_x_forwarded_for` and `$http_upgrade`.

It goes through DNS and the outer edge, which the release's own `probe_ingress` deliberately does not, so it is the proof of
the public path. Run it after a release has reopened: during the window it fails on the maintenance `503` or on the missing
listener.

## Host report (for the control plane's release read model)

`host_report.py` is a standalone script (release.py never calls it). It turns the host's own `status` report into one file the
control plane reads for `releases.hosts`:

```sh
python3 -B /opt/liwan/current/deploy/release/host_report.py --environment staging --host-id host-1 --out-dir /srv/liwan/control/config/backup-reports
```

It writes `host-release.<host-id>.json` (`host-id` is lowercase letters, digits and hyphens, at most 63 characters, and never `drill` or `watch`: the backup evidence files `<slug>.drill.json` and `<slug>.watch.json` share the directory) atomically into
`--out-dir`, mode 0644, which must exist. Use the directory `LIWAN_BACKUP_REPORT_DIR` names for the control plane: the control plane
refuses a directory that group or others can write, and a file that does. The file holds `contract: 1`, the host id, the time observed
(UTC), the pool order and, per pool, only the served commit and ref and its time, the unfinished run's commit, ref, phase and time, the halt
as a code (any other reason text becomes `unknown`) and the grace record's commits and times. It never holds snapshot names, paths, tenants
or messages. The contract is `hostReleaseFileSchema` in `packages/commercial-contracts/src/platform/read/releases.ts`.

The script only reads state and writes that one file: it takes no lock, runs no release and touches no pool's state, so it may run while a
release holds the lock. It exits 0 when the file is written, 2 for a bad host id, a missing output directory or an unusable config, and 4
when the state cannot be read or holds a value outside the contract (nothing is written then, so the last good file ages and goes stale).
A damaged grace record is such a value (`host_report: grace_record_invalid`): the contract has no word for it, and leaving it out would say
that nothing is kept. A pool state that records nothing is another (`host_report: no_release_recorded`): a host reports from its first release on, and one whose state is
not mounted never reports that it serves and keeps nothing.
A report older than 1800 seconds (`HOST_RELEASE_STALE_AFTER_SECONDS`), or dated more than 60 seconds ahead, is shown as stale. Nothing
installs or schedules the script: a systemd timer that runs it at most every 5 minutes is the operator's later step.

## Halted

A halt record means the service may be in maintenance (the marker stays). A rollback that halted keeps both fences closed:
the marker stays and no worker permit is written. The one exception is a rollback whose previous release had opened already and can
no longer be rendered: it goes on serving, with its permit and worker as they were. Read `status` and the job log, fix the cause,
then run `rollback`: it clears the halt and failed-candidate records and finishes the rollback of the unfinished run. It refuses a run that
already committed (the way back from a committed release is `emergency-restore`, inside its grace period), and inspects the loaded unit first like `run` (`worker_unit_unfenced`). A rollback that halted after `rolled_back` has its swap behind it: `rollback` repeats only the ending, the old services and `proxy`, the ingress check and the permit, never a second swap. The one halt `rollback` cannot finish is `run_journal_unsupported`: the journal itself is what it cannot read, so it answers the same refusal and clears nothing; the way back is the served checkout's own driver, named in the refusal table. A run that stopped before the stop (phases `verified`, `quiescing`, `captured`) holds no snapshot and may have no
tenant inventory, so `rollback` only cancels it: no maintenance, no stop; when the worker had been fenced the permit is written back for the served release and its worker restarted; `run.json` is cleared. After a rolled-back failure there is no halt: the next job run tries the then-current candidate again.
Never delete `run.json` by hand.

### What a halted release leaves behind

A halt a rollback writes (`rollback_halt` for a failed rollback ending) leaves this state on purpose, and nothing
restores it on a timer. After the exception above, a previous release that had opened already, none of it applies: only the halt
record and `run.json` are there.

| What | State after the halt |
| --- | --- |
| maintenance marker (`<pool state>/maintenance/active`) | present: `enter_maintenance` is not undone |
| worker permit (`/var/lib/liwan-release/worker-permit`) | absent: `fence_worker` revoked it and `permit_worker` was never reached |
| `proxy` | stopped (`stop_proxy`), so the site answers no maintenance `503`, only the missing listener; left as it was when the previous stack could not be rendered |
| `guard`, `web`, `ai`, `odoo`, `control-api`, `vendor-console` | stopped, or already started again by the previous release's private start, depending on where the rollback stopped; the databases stay up |
| `run.json` | kept, at the phase it failed in, so `rollback` can finish that run |

The first deploy halts the same way (`halt` in `roll_back`, with `stop_bootstrap` stopping the failed stack) but clears
`run.json`, because there is nothing to roll back to: there `rollback` only clears the halt record, and the way out is a
new `run` that reaches `opening` and removes the marker itself.

The ways back are the endings of `release.py rollback`: `finish_cancel` for a run that stopped before the stop (no
snapshots, no marker: it only writes the served release's permit back and starts its worker), and `finish_rollback` for a
rollback, which starts the previous release in private, starts its `proxy`, removes the marker through `leave_maintenance`,
requires the `200`, then writes the permit and starts the worker. A run that already reached `rolled_back` repeats only
that ending. `rollback` deletes the halt record first; until it runs, `run` answers `RESULT: halted <reason>` (exit 3) and
changes nothing (`run_journal_unsupported` is the one halt no `rollback` can finish, as the refusal table says).

While both fences stay closed the shared worker has no permit and does not run, so provisioning, backups and restores,
tenant deletion and every billing effect (renewals, dunning, notices, refunds) wait for it for every tenant, not just for
the one being changed. Nothing is lost and nothing is charged: the queued work runs in order once an operator writes a
permit. A halt is therefore an operational stop of the whole environment's lifecycle and billing, not a defect of the
release.
