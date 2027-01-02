# Public demo release slots

The approved public-demo design is an isolated OVH demo service beside the site. New trials use the healthy demo release
activated with [Saudi customer production](../../docs/agents/integration-rules.md#coordinated-production-release-owner-decision-2026-12-31).
Staging acceptance alone must never switch public admissions. A trial stays on its original release for its entire 24-hour lifetime. Expiry
and completed cleanup free its resources. At most two release slots may exist; while both are occupied,
only the newest approved waiting release is retained. Customer services are never a fallback target.

`deploy/release/demo_rollout.py` provides a **local journal and decision CLI** for that design. It does not
create OVH resources, install a scheduler, deploy images, probe endpoints, change routing, migrate trials,
or delete databases/files. No release hook or running demo service is established by this tool. Host
provisioning, the trusted inventory collector, atomic admissions adapter and cleanup integration remain
operator work, separately verified before activation.

## Local operator contract

Run from a trusted release checkout on the intended demo host, under the account that owns the private
journal. Use two operator-pinned identifiers, such as `demo-a` and `demo-b`; identifiers are labels, never
paths, database names, URLs or commands. The journal pins the pair permanently. Initialize only on a
verified empty demo installation. Unknown installed releases are refused, including after journal loss.

```sh
# Example paths contain no credentials. Provision the parent with trusted ownership first.
install -d -m 700 /var/lib/liwan-demo-rollout
python3 -B -m deploy.release.demo_rollout init \
  --state-dir /var/lib/liwan-demo-rollout --slot demo-a --slot demo-b

# Files are acquired/prepared locally by the trusted operator, not fetched by this CLI.
python3 -B -m deploy.release.demo_rollout offer \
  --state-dir /var/lib/liwan-demo-rollout \
  --candidate /var/lib/liwan-demo-rollout/candidate.json \
  --proof /var/lib/liwan-demo-rollout/staging-proof.json \
  --staging-acceptance /var/lib/liwan-demo-rollout/staging-acceptance.json \
  --public-key /etc/liwan-demo/staging.pub

python3 -B -m deploy.release.demo_rollout reconcile \
  --state-dir /var/lib/liwan-demo-rollout \
  --inventory /var/lib/liwan-demo-rollout/inventory.json
```

Use canonical absolute paths (resolve system aliases such as `/var` when necessary). The existing journal
directory must be mode `0700`; its files and JSON inputs must be regular, singly linked private files
(`0600` or stricter), owned by root or the effective account. Symlinks are refused. Parent directories
must have trusted ownership and no group/other writers, apart from sticky system temporary ancestors.
The pinned public key follows the existing [proof trust rules](../release/proof.py), including trusted
parents; it may be public-readable. `--public-key` may be repeated for an operator-approved key rotation.
Do not derive trust anchors or slot names from the candidate document or inventory.

A candidate JSON object has **exactly** these fields, with a real release identity in place of the example:

```json
{
  "tag": "release/19.0.0.0.42",
  "commit": "0123456789abcdef0123456789abcdef01234567",
  "releaseDocumentDigest": "ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff"
}
```

The staging proof is the existing signed JSON document. `proof.require` verifies the Ed25519 signature
against the pinned key and binds that exact tag, commit and digest. This CLI additionally requires the
signed `environment` to equal `staging`. Obtain the digest from the actual release document bytes with
`proof.document_digest`, not by reserializing JSON. An offer is an already approved release input; a
staging signature establishes only that staging served this exact identity; it does not prove that smoke
or acceptance checks passed, and it is not the owner's deployment approval. The CLI additionally requires
`--staging-acceptance`, a separate private local receipt produced by a trusted local test runner only after
confirming the source identity and passing smoke and acceptance checks for that exact release:

```json
{
  "contract": 1,
  "environment": "staging",
  "release": {
    "tag": "release/19.0.0.0.42",
    "commit": "0123456789abcdef0123456789abcdef01234567",
    "releaseDocumentDigest": "ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff"
  },
  "smoke": "passed",
  "acceptance": "passed",
  "sourceConfirmed": true
}
```

These are the only allowed fields. Both checks must say `passed`, source confirmation must be boolean
`true`, and the release and environment must match exactly. The receipt must satisfy the same private-file
and trusted-parent requirements as other local JSON inputs. The Python API also requires its private
file path through `Store.offer(..., acceptance_receipt=path)`; omitting it is refused even with a valid
serving proof. A remote response, owner assertion or copied example is not an acceptance receipt. The
trusted runner must write it after actual checks pass; this tool validates the receipt, not those tests.
There is **no integrated receipt producer or automated staging acceptance runner supplied here**. Until
that runner is connected and verified, obtaining its authentic local output and checking source provenance
remain a manual operator boundary. These example values are illustrative and establish no test result.
The CLI has no independent GitHub/tag lookup and cannot establish release approval or source ancestry itself.

Numeric ordering reuses `source.release_version`/`tag_order`, so `...10` follows `...9`. Older offers are
refused even when their signatures are valid. A repeated identical highest offer is harmless; a changed
identity under that tag or a commit reused under another known tag is refused. A newer offer replaces only
the waiting queue. An in-flight stage/switch keeps its recorded operation identity until confirmed or
cleanly failed, so it cannot overwrite a slot that an earlier action may already have occupied.

## Inventory and receipts

The CLI reads a snapshot; it never collects or verifies runtime observations itself. Its caller must be a
trusted local host orchestrator. Collect a **complete**, consistent snapshot under the same host-level
admissions/reservation/cleanup lock used when applying a decision. Include pending admissions and resource
operations, not only established sessions. Persist the monotonically increasing sequence at the collector;
restarting it at one is a refusal, not a reset procedure. The timestamp is a Unix second, at most 120 seconds
old and never in the future. There must be exactly the two pinned slots and no omitted/duplicate fields.
Duplicate JSON keys and unknown fields are refused.

This is the initial empty snapshot shape. Replace `observedAt` and `sequence` with the collector's actual
fresh values before invoking the CLI:

```json
{
  "contract": 1,
  "sequence": 1,
  "observedAt": 1800000000,
  "trialTtlSeconds": 86400,
  "admission": null,
  "slots": [
    {
      "id": "demo-a", "release": null,
      "healthy": false, "templateClean": false, "smokePassed": false,
      "active": 0, "reserved": 0, "pendingCleanup": 0,
      "emptyConfirmed": true, "stageReceipt": null
    },
    {
      "id": "demo-b", "release": null,
      "healthy": false, "templateClean": false, "smokePassed": false,
      "active": 0, "reserved": 0, "pendingCleanup": 0,
      "emptyConfirmed": true, "stageReceipt": null
    }
  ]
}
```

| Field | Collector's required evidence |
| --- | --- |
| `release` | The exact three-field identity actually installed in this slot, never a mutable image tag alone. It must match the journal's staged binding. |
| `healthy` | Fresh health checks of this isolated slot's actual services and exact release. |
| `templateClean` | The release's golden demo template is seeded, checked and sealed with the expected module/image binding. Reuse [DemoTemplates](../release/demo_template.py) and its base-template checks; an existing database name alone is insufficient. |
| `smokePassed` | A completed smoke of the candidate's real demo journey and exact template/release; failure, absent receipt or unresolved smoke cleanup means false. |
| `active` | All trials bound to this release that have not expired. Include connected and disconnected users. |
| `reserved` | Every accepted or in-flight allocation that may still create a trial on this slot. |
| `pendingCleanup` | Expired trials, failed allocations, smoke leftovers and other unsettled operations/resources still belonging to the slot. |
| `emptyConfirmed` | Positive evidence that the isolated slot and its trial/template resources have been cleaned, all three counts are zero, and no allocator can still create a trial there. Never infer this from expiry, a missing receipt, missing database, failed registry read or unreachable service. |
| `stageReceipt` | A durable receipt bound to the CLI's stage `operationId`; `ready` for an observed installed candidate, or `failed_clean` only after independently confirmed complete cleanup and a null release. |
| `admission` | The durable **actual** new-admissions target, including the exact switch `operationId`, slot and release. It is null only before the first switch. Existing trials keep their own immutable binding. |

For an occupied slot, `emptyConfirmed` is false and `release` is the candidate object. After completing a
stage, set `stageReceipt` to `{"operationId":"<stage operation id>","status":"ready"}`. Health, template and
smoke must all be true, with zero candidate trial counts, before the CLI proposes switching. A failed check
preserves the confirmed admission and returns `wait`. A missing stage receipt also waits. If a stage fails
and cleanup is fully verified, report a null release, zero counts, `emptyConfirmed: true` and a matching
`failed_clean` receipt. The latest queue can then take that empty slot with a new operation id. The journal
remembers the consumed failure while the new stage is pending, so a restart or a fresh snapshot still
showing the previous durable failure repeats the same new operation safely. A matching clean failure
also cancels an outstanding switch proposal **only when actual admissions remain on the previous target**.
It cannot cancel an actually admitted release, and a missing/unknown receipt never establishes failure.
A terminally canceled switch cannot be confirmed later; a stale admission receipt is refused.

After the admissions adapter atomically applies a switch, copy the decision's entire `target` object into
the next snapshot's `admission`. Only that exact receipt confirms the journal's new admission. A proposed
switch is not a confirmation. Lost switch receipts require reconciliation with the actual durable router
state; never invent a receipt or reset the journal. A retired slot stays bound while any trial/reservation
or cleanup remains, and even zero counts alone do not free it. Report a null release and positive clean-empty
evidence only after the separate cleanup mechanism finishes. The CLI never issues a destructive cleanup
instruction and never reclaims the current admission slot.

## Decisions and host integration

Every result is a single JSON object on stdout. Exit `0` means a decision/accepted offer; exit `2` means a
closed refusal with a stable `reason`. Refusals omit input contents, key material and file paths. Argument
syntax errors use argparse's normal exit `2`. Typical reconcile results include `stateRevision`,
`inventorySequence`, `admission`, `queued`, optional `target` and the non-admission `retained` slots/counts.

| `action` | Orchestrator's interpretation |
| --- | --- |
| `stage_empty_slot` | Stage only `target.release` into `target.slot`, idempotently keyed by `target.operationId`, after rechecking the exact clean-empty snapshot under the host lock. Never apply the single-stack release command to an occupied demo host. |
| `switch_new_admissions` | Atomically compare-and-swap only the new-trial admission target to `target`, after revalidating candidate health/template/smoke and the previous admission under the host lock. Persist the exact receipt. |
| `keep_old_until_confirmed_idle` | Both slots remain occupied; retain every trial and only the newest queued release. Independent expiry/cleanup may later free a retired slot. |
| `wait` | No authorized forward action; preserve the existing admission and all trial bindings. This includes candidate check failures and current-admission outages. |
| `refused` | Stop applying actions; repair missing/conflicting evidence or state through operator investigation. `state_busy` means another journal operation holds the lock; retry later with fresh inventory. |

A minimal adapter loop is: acquire the host's admissions/cleanup mutex; collect and persist one inventory;
call `reconcile`; validate its inventory sequence and unchanged journal revision; revalidate the physical
preconditions; perform only its typed stage or admissions action; persist the operation receipt; release
the mutex. A following fresh observation confirms effects. An offer may update the journal revision in
parallel, so serialize offers through that host mutex or reject stale decisions and obtain a new sequence.
The journal's own flock serializes journal mutations only; it cannot lock external allocators, Docker,
Postgres or the router. Do not execute strings from results or translate identifiers into arbitrary paths.
The adapter must pin the two demo projects/endpoints outside candidate-controlled data.

Identical sequence plus identical inventory returns the same recorded decision and operation id. Changed
or older observations are refused. After any offer, obtain a **new** inventory sequence to see its effect;
replaying an old snapshot deliberately returns its previously recorded decision. Revalidate freshness at
execution time; a recorded action never authorizes executing it later against changed physical state.
The journal uses mode `0600`, an exclusive flock, fsync-before-rename and directory fsync. Its separate
initialization marker prevents accidental fresh initialization when `state.json` alone is lost. Preserve
the whole directory and actual routing/operation receipts together. Corrupt/missing state is a stop;
there is no automatic journal reconstruction, rollback, failover or recovery into customer services.

Focused local verification (real Ed25519 signatures and private temporary files, no host effects):

```sh
PATH=/opt/homebrew/opt/openssl@3/bin:/opt/homebrew/bin:$PATH \
  python3.14 -B -m unittest deploy.release.test_demo_rollout
```

These checks establish local decision/journal behavior only. The adapter, OVH topology, real 24-hour expiry,
concurrent admissions across processes/services, DNS, release hook and production demo smoke still need
their own integration and deployment evidence.
