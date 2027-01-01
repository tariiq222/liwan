# Saudi endpoint for the joined production batch

`deploy/release/production_batch_saudi.py` implements `LocalAdapter`, the Saudi
endpoint of `production_batch.Coordinator`. It verifies release evidence, records
durable phase intent and calls explicitly supplied local host operations. It has
no listener, remote shell, credentials, installed service or default subprocess
executor. Constructing it grants no deployment authority.

## Supported release command and the remaining boundary

`activation_argv(command)` constructs this supported argument vector:

```text
<current Python> -B <local deploy/release/release.py> run --environment production --tag release/19.0.X.Y.Z
```

The tag comes from the exact validated Coordinator identity; no latest/highest
selection, shell interpolation or additional flags are used. `ReleaseOperations`
requires an explicit `invoke(argv)` implementation returning the release Runner's
`(exit_code, output)` tuple. The adapter has no default executor. Nonzero exits
fail; output is ignored and never persisted. Exit zero is not runtime evidence.

The existing CLI supports `run` and `status`, but has no prepare-only command or
flag. `run` continues through maintenance, snapshots and migrations. Calling it
during batch preparation would violate the preparation contract.
`Releaser.prepare` is not a safe substitute: it is an internal forward step with
checkout, dependency/image preparation and snapshot-name settlement, not a public
isolated gate. The adapter therefore requires a private preparation hook rather
than calling either path early.

CLI `status` reports saved served/run/halt records. It does not prove the actual
runtime image digests, public traffic, healthy template or session continuity.
The observation and gate hooks below are mandatory. The CLI also resumes an
unfinished journal: the host gate must refuse any unrelated unfinished run before
dispatch. The existing co-located maintenance driver does not implement the
approved cross-host topology or demonstrate uninterrupted existing sessions.
The adapter does not declare that driver production-ready for that topology.

## Integration

```python
from deploy.release.production_batch_saudi import LocalAdapter, ReleaseOperations

operations = ReleaseOperations(
    observe=collect_actual_runtime,
    gate=verify_host_local_gates,
    prepare=prepare_private_candidate,
    invoke=authorized_local_release_runner,
)
saudi = LocalAdapter(
    private_journal_directory,
    operations=operations,
    release_document_file=private_document_file,
    staging_proof_file=private_staging_proof_file,
    company_proof_file=private_company_proof_file,
    staging_keys=staging_public_keys,
    company_keys=company_public_keys,
    company_environment='liwan-company',
    acceptance_receipt=private_staging_acceptance_file,
)
# Once only, after independently verifying the baseline:
saudi.initialize(served=None)  # None means a verified empty installation.
# destinations['saudi'] = saudi; Coordinator invokes its three methods.
```

`served` may instead be the exact six-field public Saudi command of an already
verified baseline. Initialization never infers an empty installation from missing
files or a missing process. It writes a separate durable initialization marker;
losing `state.json` cannot permit initialization and repeated migrations. Retain
the journal across restarts. There is no reset, discard, retry or recovery API.

All paths follow `demo_rollout.Store` private-file rules: a canonical private
`0700` journal directory, trusted ancestors, singly linked regular evidence files
owned by root/effective user with no group/other permissions. JSON duplicates and
unknown fields fail. Public-key files follow the existing proof validator.

`status`, `local_gate` and `execute` take one nonblocking journal lock. The hooks
run while it is held and must not reenter the adapter. Every runtime/evidence
writer and every release entry point on the host must honor that same outer
lock, then the release driver's host/pool locks. This is required integration,
not an automatically installed lock around existing Openship jobs. Another tool
must not bypass it between a host gate and invocation. A callback still running
after the Coordinator deadline keeps the lock and cannot be dispatched twice.

## Exact public identity and local evidence

Each hook receives a copy of the unchanged Saudi command returned by
`production_batch.commands(plan)['saudi']`: `target`, `operationId`, `batchDigest`,
`release`, `images`, `platform`. It pins the release tag, full commit, exact release
document digest, public runtime image digests and `linux/amd64`. Neither a partial
identity nor another identity under the same operation id is accepted.

Before both prepare and activation, including direct endpoint calls,
`local_gate`/`execute` independently verify:

- The exact release document digest and public runtime image set.
- Both signed proofs, each bound to that tag, commit and document digest, with
  independent staging and company signing keys and the configured environments.
- The separate exact staging acceptance receipt and its freshness.
- The explicit host-local gate result below.

The same production_batch proof validators apply: evidence is at most 24 hours
old, future evidence is refused, and the gate rechecks expiry after slow hooks.
Passing the Coordinator's earlier `create` gate cannot skip the Saudi local gate.
Proofs, the document and private operator material never enter the German command.
The Coordinator separately verifies and refreshes the owner's batch approval;
the adapter is a trusted in-process endpoint, not an unauthenticated activation API.

`gate(command)` returns exactly:

```python
{
    'contract': 1,
    'command': command,
    'observedAt': unix_seconds,
    'checks': {
        'source': True,
        'backup': True,
        'restore': True,
        'migrations': True,
        'noOverlap': True,
    },
}
```

Every result must be literal `True`; the receipt must be current and at most 120
seconds old. The trusted implementation must actually verify source/tag/main and
document/image identity, required backup availability, restoration rehearsal,
migration rehearsal/classification and absence of conflicting host/pool runs.
`noOverlap` covers every configured pool and all release entry points using the
same outer lock. A typed receipt is a local trust claim, not remote attestation.
Do not implement these checks by returning the example or using lab override keys.

## Private prepare, runtime observation and activation

`prepare(command)` must prepare only the exact private candidate, preserving live
data, routing and existing sessions. It returns literal `True`, but that result
alone does not establish readiness. There is no default implementation because
the release CLI supplies no isolated preparation boundary.

`observe(command)` returns exactly:

```python
{
    'contract': 1,
    'command': command,
    'observedAt': unix_seconds,
    'sequence': durable_collector_sequence,
    'served': None,  # Or an exact previously authorized Saudi command.
    'candidate': None,
    'admissions': 'open',
    'oldSessionsPreserved': True,
}
```

When independent private readiness checks pass, `candidate` is:

```python
{
    'command': command,
    'checks': {'inventory': True, 'template': True, 'tls': True, 'disk': True},
    'publicCandidate': False,
    'liveDataChanged': False,
    'lastSafePoint': 'before_live_migration',
}
```

The actual runtime collector must establish the served tag/commit/document and
image identity, correct public routing, health and session continuity. A current
symlink, saved release journal, requested tag or exit code is insufficient.
Receipts must be no more than 120 seconds old and never future-dated. Sequence
numbers increase durably across all operations; reuse permits only identical
content. The same complete identity is required for the private candidate. All
checks must pass to become `ready`. Unknown serving identity, stale observation,
changed content at the same sequence, public candidate before activation, changed
live data during prepare or loss of session continuity refuses the operation.

`execute` accepts only Coordinator `prepare` and `activate` with their exact
phase policies. Saudi has no close-admissions or reopen operation. Before a
callback it fsyncs a `dispatched` phase intent. A repeat returns without calling
the callback again, even after failure, a lost acknowledgement or restart. A
prepared operation without a readiness observation remains `preparing`; an
activation without actual served identity remains `activating`. It never retries
the migration command. A fresh actual served observation can reconcile a lost
reply. An unconfirmed operation also blocks another operation's preparation.
The bounded journal holds at most 64 operation identities; retention/recovery
needs a separately reviewed design.

Only a previously dispatched activation may appear as the served candidate.
During uncertainty the Coordinator closes new German admissions through the
OVH adapter and preserves its existing bindings; it does not close Saudi traffic.
That joint behavior is reconciliation with a durable hold, not distributed
atomicity or automatic rollback.

## Focused local verification

```sh
PATH=/opt/homebrew/opt/openssl@3/bin:$PATH python3 -B -m unittest deploy.release.test_production_batch_saudi -v
```

The tests run the real Coordinator, real Saudi adapter and real OVH file adapter
with private files, real independent signed proofs, an actual staged static site
and injected synthetic host operations. The activation runner only parses the
constructed argument vector using the actual release parser; it starts no service
and runs no release. Cases cover separate prepare/activate, both proof gates,
lock/identity binding, readiness, aged evidence, journal loss, lost replies,
uncertain-activation fencing, no duplicate migration invocation and Germany's
confirmed admissions hold after a missing Saudi serving acknowledgement.
These checks establish the local integration contract. They prove no installed
Saudi executor, real-host readiness, staging acceptance or production deployment.
