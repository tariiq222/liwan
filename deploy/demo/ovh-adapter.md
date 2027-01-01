# Private OVH file adapter

`deploy/release/production_batch_ovh.py` supplies `FileAdapter`, the German endpoint
for `production_batch.Coordinator`. It executes private file publication. It does
not launch a server, install images, collect health, alter a live route, migrate
sessions or run a shell command. There is no command-executing CLI. Use the Python
API from the trusted host orchestrator. This implements the local D05 adapter
boundary; it establishes neither a deployed OVH service nor production acceptance.

## Inputs and initialization

The operator pre-stages an immutable website directory and the demo candidate in
one of the two slots already governed by `demo_rollout.Store`. That journal must
already contain the signed staging offer and separate acceptance receipt described
in [the demo contract](README.md). The adapter never constructs those receipts or
installs the candidate. Its inventory must include the exact successful stage
operation receipt, healthy sealed template and smoke result. It refuses missing,
unknown, occupied, unhealthy or stale candidates, including a full two-slot pool.

```python
from deploy.release.production_batch_ovh import FileAdapter, site_digest

adapter = FileAdapter(
    adapter_directory,
    demo_directory=demo_journal_directory,
    inventory_file=inventory_file,
    health_file=health_file,
    site_directories={digest_a: immutable_root_a, digest_b: immutable_root_b},
)
# Once, only after independently verifying an empty installation:
adapter.initialize()
# Construct the Coordinator with destinations['germany'] = adapter.
# Its status(command) and execute(command + phase/policy) calls are automatic.
```

Use canonical absolute paths. Both journal directories must be private `0700`,
separate directories. JSON evidence files must be singly linked regular files, owned by root or the
effective account and private `0600` or stricter. Static site assets may be public
readable (`0644`), but must be regular singly linked files with trusted ownership
and no group/other writers.
Parents must have trusted ownership and no group/other writers; sticky temporary
ancestors follow the existing Store rule. Symlinks, duplicate JSON keys and unknown
receipt fields are refused. The website is bounded to 2048 files, 2048 directories,
64 MiB total and 16 MiB per asset. Static assets are hashed as bounded streams;
public readability never relaxes journal or evidence permissions. It may contain HTML,
CSS and JS; contents are not interpreted as commands.

`site_digest(directory)` computes SHA256 of compact UTF-8 JSON, with sorted keys:
`{relativePosixPath: fileSha256}`. JSON uses `ensure_ascii=False` and separators
`(',', ':')`. Directory names and file names participate through their relative
POSIX paths. There must be at least one file. The result must equal the exact
`command['site']['buildDigest']`; the command also pins the website commit.
The adapter verifies bytes and the command binding, while the trusted build
producer owns the association between that commit and those bytes.

`initialize()` creates no public state and accepts no unknown existing runtime.
Do not initialize after journal loss. Existing installation recovery needs separate
operator reconciliation. `site_directories` is an operator-pinned map of at most
64 build digests to distinct canonical immutable roots, including every serving
and candidate site version. On the next operation construct an adapter with both
roots retained. Each serving check hashes the served digest's own root, and each
candidate check hashes the candidate digest's root. Unknown roots are refused.
Do not mutate an active site bundle in place.

## Fresh outside evidence

`inventory_file` is exactly the existing demo inventory schema. The trusted
collector persists a monotonically increasing sequence and includes all active
sessions, reservations and pending cleanup under the host lock. Old sessions
remain bound to their original slot. No session identifier, customer data or
session registry is stored by this adapter.

`health_file` has exactly these fields:

```python
health = {
    'contract': 1,
    'command': german_command,       # complete unmodified Coordinator command
    'observedAt': unix_seconds,      # current, never future, at most 120s old
    'sequence': collector_sequence,  # durable, globally increasing
    'inventoryDigest': sha(inventory),
    'checks': {'tls': True, 'disk': True},
    'serving': None,
}
```

Here `sha` is `production_batch.sha`, SHA256 of `demo_rollout.canonical(value)`.
`command` is the eight-field German identity returned by
`production_batch.commands(plan)['germany']`, excluding `phase` and `policy`.
It contains only public release identity, allowed public runtime image digests,
platform, site identity and operation binding. Do not send a release document,
approval, signature, credential or private image to this endpoint.

The collector changes `serving` only after observing the actual consumer's site
build and actual new-admissions target:

```python
health['serving'] = {
    'publicationDigest': sha(consumed_publication),
    'command': consumed_publication['command'],
    'admission': consumed_publication['admission'],
    'admissions': consumed_publication['admissions'],  # 'open' or 'closed'
}
```

Inventory `admission` must equal that consumed admission. Before the first
publication, both are null. A null serving observation never confirms an admissions
hold. A published pointer is not a serving observation; without the outside receipt,
status remains `activating`, and the Coordinator holds new trials after uncertainty.
`active` requires a fresh receipt for a previously published operation, matching
slot and digest, healthy demo slot and passing TLS/disk evidence. A receipt for a
prepared but unpublished operation is refused. A prior operation may remain the
actual serving baseline while a new pointer awaits consumption. During B
preparation, `health.command` remains exactly B for B's status/prepare checks,
while `health.serving` and inventory admission may still identify A. Allocation
strictly validates the collector command shape and rejects a conflict with any
recorded operation, then validates the independently observed serving operation,
current slot health and that serving site's own immutable root. It admits A while B stages or awaits consumption and
admits B only after a fresh consumption receipt for B. B's collector receipt can
arrive before status(B): allocation may inspect that unregistered, strictly shaped
collector command while serving A, but never enrolls it. The actual serving
command must always be a known published operation with its exact slot binding.
Status and execute continue to require exact command binding; only those paths
can register a candidate operation.

The receipt is a trusted local claim, not cryptographic remote attestation. Its
producer must really perform the TLS, disk, release, site and admissions observations.
File ownership and shared-lock discipline are the explicit trust boundary. This
module does not contain that producer. Copying the example or hashing a pointer
alone is insufficient evidence. Health sequence reuse accepts only identical bytes;
sequence rollback and changed content at the same sequence are refused. Inventory
replay is independently checked by the existing demo journal.

## Atomic publication, consumption and allocation

One fsynced private `state.json` replacement publishes the site identity and demo
admissions target together, alongside operation deduplication and the hold. Read
`adapter.publication()` only as a private pointer snapshot:

```python
publication = {
    'command': german_command,
    'admission': {'slot': slot_id, 'release': release_identity, 'operationId': switch_id},
    'admissions': 'open',
}
```

The `switch_id` belongs to the demo journal and differs from the batch operation id.
The complete batch command is immutable under its operation id. A repeated activation
across restart does not republish. Concurrent operations use the same nonblocking
flock, and an in-flight prepared operation fences another preparation. The existing
demo journal is acquired second, always after the adapter lock.

The real consumer, collectors, reservation writer and cleanup must all take this
same outer adapter lock. The public context manager allows a trusted consumer to
apply the exact pointer without racing a close:

```python
with adapter.publication_locked() as publication:
    # Apply to the separately implemented local consumer; observe actual result.
    # Atomically write complete private inventory/health evidence under this lock.
    # Do not call adapter.status/execute/publication again inside the context.
    ...
```

The adapter supplies no generic consumer callback, configurable shell, privileged
service control or automatic receipt writer. Collectors must also use this context
when collecting an initial null publication. Writing health and inventory as two
atomic private files is safe only while holding the outer lock across both writes.

For an actual allocation use the reservation context:

```python
with adapter.admission_locked() as binding:
    # Persist an allocator-owned pending reservation for this exact binding before
    # releasing this lock. All later session access uses that stored binding.
    ...
```

`adapter.new_admission()` returns the actual observed serving binding as a **read-only snapshot**; it
cannot reserve capacity. The allocator must not allocate later from that snapshot.
It must persist in-flight reservations under the context and expose them to the
inventory collector before unlock. Existing session access never consults the
new-admissions pointer. The adapter stores no duplicate session table and performs
no cleanup or migration of old slots.

`close_admissions` durably sets a global sticky hold and closes the pointer under
the same lock. It needs an already bound batch operation, and does not require
healthy outside evidence. It blocks every later activation and local allocation,
including delayed retries after restart. Existing bindings are unchanged. The
Coordinator only confirms external closure after a fresh consumed closed receipt;
a file hold alone establishes no live router acknowledgement. There is no reopen,
reset or forget-operation API. Separate verified operator recovery is required.
The bounded journal admits at most 64 distinct operation identities; reaching that
limit refuses new operations and requires a separately designed retention process.

## Focused synthetic check

From the repository root, with Python and OpenSSL supporting Ed25519:

```sh
python3 -B -m unittest deploy.release.test_production_batch_ovh -v
```

On the current Mac, prepend Homebrew OpenSSL because the system build lacks that
algorithm:

```sh
PATH=/opt/homebrew/opt/openssl@3/bin:$PATH python3 -B -m unittest deploy.release.test_production_batch_ovh -v
```

The test fixture runs a real Coordinator, real signed staging/company evidence,
private demo journal and file adapter with a synthetic Saudi endpoint. A separate
synthetic consumer reads real staged site bytes and then writes health evidence.
Tests cover atomic identity publication, missing acknowledgement and closure,
distinct-site A admissions during B stage/ready/unconsumed publication, second-release
slot retention, full capacity, altered serving-site/evidence, private-file
trust, shared locks, restart, operation rebinding and delayed activation after hold.
These are local synthetic checks. They do not prove a real OVH process, HTTP route,
TLS endpoint, installed scheduler, live slot capacity or production deployment.
