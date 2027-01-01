"""One signed two-step staging operation, with operator authority kept independent.

No caller input or credentials are accepted. Compose remains in memory. A
fresh attempt owns only its private run tree and one atomic evidence bundle;
unknown switch/crash state always retains those materials for safe draining.
"""
from __future__ import annotations

import contextlib
import ctypes
import hashlib
import ipaddress
import math
import os
from pathlib import Path
import stat
import time
import uuid

from . import proof, web_delivery, web_slot, web_staging, web_switch
from .web_slot_policy import render_caddyfile
from .common import ReleaseError
from .web_route_probe import RouteProbe, proof_directory

REFUSED = 'web_preparation_refused'
UNIT_TIMEOUT_SECONDS = 840
FINALIZATION_SECONDS = 320
MAX_CLEANUP_ENTRIES = 20000
POLICY_FIELDS = {'schemaVersion', 'host', 'subnet', 'gateway', 'caddyFile', 'caddySha256',
                 'artifacts', 'originalGenerationSha256', 'unaffectedSha256'}


def _require(condition):
    if not condition:
        raise ReleaseError(REFUSED, 2)


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _mkdirs(layout, path):
    """Create fixed operator-owned ancestors through no-follow directory FDs."""
    descriptor = layout.open(layout.root, directory=True)
    try:
        for component in path.relative_to(layout.root).parts:
            try:
                os.mkdir(component, mode=0o700, dir_fd=descriptor)
            except FileExistsError:
                pass
            child = os.open(component, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
            info = os.fstat(descriptor)
            _require(info.st_uid == layout.owner and not info.st_mode & 0o022)
    finally:
        os.close(descriptor)


def _rename_new(parent, source, destination):
    """Kernel no-replace publication: never replace even an empty owner directory."""
    library = ctypes.CDLL(None, use_errno=True)
    if hasattr(library, 'renameat2'):
        function, flags = library.renameat2, 1  # RENAME_NOREPLACE on Linux
    elif hasattr(library, 'renameatx_np'):
        function, flags = library.renameatx_np, 4  # RENAME_EXCL on Darwin (offline tests)
    else:
        raise ReleaseError(REFUSED, 2)
    function.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    function.restype = ctypes.c_int
    if function(parent, os.fsencode(source), parent, os.fsencode(destination), flags) != 0:
        raise OSError(ctypes.get_errno(), 'evidence publication refused')


def _policy(layout, host):
    raw = layout.read(layout.operator / 'origin-policy.json', mode=0o600, maximum=32768)
    value = web_staging._json(raw)
    _require(type(value) is dict and set(value) == POLICY_FIELDS
             and type(value['schemaVersion']) is int and value['schemaVersion'] == 1
             and value['host'] == host and type(value['caddyFile']) is str
             and value['caddyFile'] == str(layout.operator / 'Caddyfile')
             and all(web_staging._hex(value[key]) for key in
                     ('caddySha256','originalGenerationSha256','unaffectedSha256')))
    network = ipaddress.IPv4Network(value['subnet'], strict=True)
    gateway = ipaddress.IPv4Interface(value['gateway'])
    _require(str(network) == value['subnet'] and network.prefixlen == 24
             and any(network.subnet_of(block) for block in web_slot.RFC1918)
             and str(gateway) == value['gateway'] and gateway.network.prefixlen == 32
             and gateway.ip in network and gateway.ip not in (network.network_address, network.broadcast_address)
             and _sha(layout.read(Path(value['caddyFile']), mode=0o644)) == value['caddySha256'])
    source = layout.path('/opt/liwan/releases/' + web_staging.load_source()['baseCommit'] + '/deploy/stack/Caddyfile')
    _require(layout.read(Path(value['caddyFile']), mode=0o644) == render_caddyfile(layout.read(source)))
    return raw, value


def _state(layout):
    with web_switch._Transaction(layout) as transaction:
        transaction.check()
        return transaction.records(), transaction.selector(), transaction.endpoints()


def _ledger(transaction):
    value, identity = transaction.read('web-preparation.json')
    _require(type(value) is dict and set(value) == {'schemaVersion','lastAttemptedRunId','deliverySha256'}
             and type(value['schemaVersion']) is int and value['schemaVersion'] == 1
             and web_staging._integer(value['lastAttemptedRunId']) and web_staging._hex(value['deliverySha256'])
             and (value['lastAttemptedRunId'] == 0) == (value['deliverySha256'] == '0'*64))
    return value, identity


def _attempt_allowed(layout, run_id):
    # The owner provisions zero once on installation. Missing/invalid state is
    # never recreated, so deleting a ledger cannot reset a consumed attempt.
    with web_switch._Transaction(layout) as transaction:
        value, _ = _ledger(transaction)
        _require(value['lastAttemptedRunId'] < run_id)
    for parent in (layout.path('/var/lib/liwan-release/staging-web/attempts'),layout.operator/'prepared'):
        try:
            descriptor = layout.open(parent,directory=True,mode=0o700)
        except FileNotFoundError:
            continue
        try:
            # Includes interrupted .prepare/.discard directories from any run,
            # and materials still required by active or uncertain traffic.
            _require(not os.listdir(descriptor))
        finally:
            os.close(descriptor)


def _claim(layout, delivery):
    with web_switch._Transaction(layout) as transaction:
        value, identity = _ledger(transaction)
        _require(value['lastAttemptedRunId'] < delivery['runId'])
        transaction.write('web-preparation.json',{'schemaVersion':1,'lastAttemptedRunId':delivery['runId'],
                          'deliverySha256':_sha(proof.canonical(delivery))},identity)


@contextlib.contextmanager
def _fresh_directory(layout, destination):
    """Keep the created inode before publishing a name or syncing its parent."""
    parent = layout.open(destination.parent, directory=True)
    directory, identity, name = None, None, None
    temporary = '.prepare-' + uuid.uuid4().hex
    try:
        try:
            os.mkdir(temporary, mode=0o700, dir_fd=parent)
            name = temporary
            directory = os.open(temporary, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
            info = os.fstat(directory)
            identity = (info.st_dev, info.st_ino)
            _require(info.st_uid == layout.owner and stat.S_IMODE(info.st_mode) == 0o700)
            yield directory, identity
            os.fsync(directory)
            _rename_new(parent, temporary, destination.name)
            name = destination.name  # rename completed even if the next fsync fails
            os.fsync(parent)
        except BaseException as failure:
            if identity is not None:
                try:
                    _remove_owned(layout, destination.parent / name, identity)
                except BaseException as cleanup_failure:
                    raise failure from cleanup_failure
            raise
    finally:
        try:
            if directory is not None:
                os.close(directory)
        finally:
            os.close(parent)


def _publish(layout, run_id, rows):
    destination = proof_directory(layout, run_id)
    with _fresh_directory(layout, destination) as (directory, identity):
        for name, raw in rows.items():
            descriptor = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory)
            with os.fdopen(descriptor, 'wb') as handle:
                handle.write(raw)
                handle.flush()
                os.fsync(handle.fileno())
    return identity


def _remove_owned(layout, path, expected):
    """Capture exact identity before deletion, then unlink through owned FDs."""
    descriptor = layout.open(path, directory=True, mode=0o700)
    parent = None
    temporary = '.discard-' + uuid.uuid4().hex
    try:
        parent = layout.open(path.parent, directory=True)
        info = os.fstat(descriptor)
        _require((info.st_dev,info.st_ino) == expected)
        _rename_new(parent,path.name,temporary)
        current = os.stat(temporary,dir_fd=parent,follow_symlinks=False)
        if (current.st_dev,current.st_ino) != expected:
            # Another operator changed the name before capture. Return their
            # directory untouched; never replace material at the original name.
            _rename_new(parent,temporary,path.name)
            os.fsync(parent)
            raise ReleaseError(REFUSED,2)
        os.fsync(parent)
        count = 0
        def remove_contents(directory):
            nonlocal count
            names = os.listdir(directory)
            _require(len(names) <= MAX_CLEANUP_ENTRIES)
            for name in names:
                count += 1
                entry = os.stat(name,dir_fd=directory,follow_symlinks=False)
                _require(count <= MAX_CLEANUP_ENTRIES and entry.st_uid == layout.owner and not entry.st_mode & 0o022)
                if stat.S_ISDIR(entry.st_mode):
                    child = os.open(name,os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,dir_fd=directory)
                    try:
                        observed = os.fstat(child)
                        _require((observed.st_dev,observed.st_ino) == (entry.st_dev,entry.st_ino))
                        remove_contents(child)
                        after = os.stat(name,dir_fd=directory,follow_symlinks=False)
                        _require((after.st_dev,after.st_ino) == (entry.st_dev,entry.st_ino))
                        os.rmdir(name,dir_fd=directory)
                    finally:
                        os.close(child)
                else:
                    _require(stat.S_ISREG(entry.st_mode) and entry.st_nlink == 1)
                    os.unlink(name,dir_fd=directory)
            os.fsync(directory)
        remove_contents(descriptor)
        current = os.stat(temporary,dir_fd=parent,follow_symlinks=False)
        _require((current.st_dev,current.st_ino) == expected)
        os.rmdir(temporary,dir_fd=parent)
        os.fsync(parent)
    finally:
        # Interrupted owned deletion stays explicitly quarantined; no sweep of
        # unrelated names and no fallback that could erase replacement material.
        try:
            if parent is not None:
                os.close(parent)
        finally:
            os.close(descriptor)


def prepare_and_activate(guard, *, runtime_factory=None, assets=None, origin_probe=None,
                         activate=None, clock=None, monotonic=None, deadline):
    """Called only after real guard.verify inside the same held release locks.

    Injectable operations are offline test seams, never command line options.
    A pre-switch failure is disposable only if durable transaction state AND
    selector inode and endpoints are unchanged; everything else remains in drain.
    """
    from . import web_activate
    from .web_slot_assets import prepare_assets
    from .web_slot_runtime import SlotRuntime
    _require(isinstance(guard, web_staging.StagingGuard) and guard._held
             and guard.delivery is not None and guard.delivery == guard._verified_delivery)
    delivery = web_delivery._snapshot(guard.delivery)
    web_delivery._payload(delivery)
    layout, run_id = guard._layout, delivery['runId']
    clock, monotonic = clock or guard._clock, monotonic or time.monotonic
    started = monotonic()
    _require(type(deadline) in (int,float) and math.isfinite(deadline) and started < deadline <= started + UNIT_TIMEOUT_SECONDS)
    service_deadline = deadline
    expires = min(delivery['expiresAt'],guard._snapshot['permit']['expiresAt'])
    deadline = min(deadline, started + expires - clock())
    preparation_deadline = deadline - FINALIZATION_SECONDS
    def fresh(*, final=False):
        now = clock()
        _require(monotonic() < (deadline if final else preparation_deadline) and web_staging._integer(now,1)
                 and delivery['issuedAt'] <= now < delivery['expiresAt']
                 and now < guard._snapshot['permit']['expiresAt']
                 and guard._held and guard.delivery == guard._verified_delivery == delivery)
    fresh()
    before = _state(layout)
    records, selector, _ = before
    _require(records[0] is None and selector[0] == 0 and records[4]['lastRunId'] < run_id
             and records[4] == guard._snapshot['replay'])
    _attempt_allowed(layout,run_id)
    policy_raw, policy = _policy(layout, guard.tenant['host'])
    bundle = proof_directory(layout, run_id)
    root = layout.path('/var/lib/liwan-release/staging-web/attempts') / str(run_id)
    for path in (root,bundle):
        try:
            path.lstat()
        except FileNotFoundError:
            continue
        raise ReleaseError(REFUSED,2)
    route = RouteProbe(layout, guard.tenant['host'], run_id=run_id)
    origin = origin_probe or route.origin
    origin(policy)
    fresh()
    _claim(layout,delivery)
    _mkdirs(layout,root.parent)
    _mkdirs(layout,bundle.parent)
    with _fresh_directory(layout, root) as (_, root_identity):
        pass
    runtime, bundle_identity = None, None
    try:
        runtime = (runtime_factory or SlotRuntime)(guard,delivery,root,deadline=preparation_deadline,cleanup_deadline=service_deadline)
        baseline_id,candidate_id = runtime.images()
        fresh()
        report,original,candidate = (assets or prepare_assets)(layout,delivery,baseline_id,candidate_id,root,deadline=preparation_deadline)
        _require(original['generationSha256'] == policy['originalGenerationSha256']
                 and report['originalImageId'] == baseline_id and report['candidateImage'] == delivery['images']['linux/amd64'])
        fresh()
        _require(_policy(layout,guard.tenant['host']) == (policy_raw,policy))
        origin(policy)
        prepared = {'host':policy['host'],'subnet':policy['subnet'],'gateway':policy['gateway'],
                    'caddyFile':policy['caddyFile'],'retainedAssets':str(root/'retained')}
        _require(_state(layout) == before)
        fresh()
        plan,ids,config_hashes = runtime.start(prepared)
        fresh()
        _require(type(ids) is dict and type(config_hashes) is dict
                 and set(ids) == set(web_slot.NAMES) == set(config_hashes)
                 and len(set(ids.values())) == len(web_slot.NAMES)
                 and all(web_staging._hex(value) for value in [*ids.values(), *config_hashes.values()]))
        projection = web_activate.slot_projection(plan)
        route_proof = {'schemaVersion':1,'host':policy['host'],'artifacts':policy['artifacts'],
                       'original':original,'candidate':candidate,'unaffectedSha256':policy['unaffectedSha256']}
        rows = {'route-proof.json':proof.canonical(route_proof),'assets-proof.json':proof.canonical(report),
                'slot-plan.json':proof.canonical(projection)}
        rows['activation-proof.json'] = proof.canonical({'schemaVersion':1,'runId':run_id,'host':policy['host'],
            'image':delivery['images']['linux/amd64'],'imageId':candidate_id,'containers':ids,'configHashes':config_hashes,
            'routeProofSha256':_sha(rows['route-proof.json']),'assetsProofSha256':_sha(rows['assets-proof.json']),
            'slotPlanSha256':_sha(rows['slot-plan.json'])})
        bundle_identity = _publish(layout,run_id,rows)
        # Obtain and cryptographically verify the signed delivery again, never
        # replace it with a remembered mutable object or skip live admission.
        fresh()
        verified = guard.verify()
        _require(verified == delivery and guard.delivery == delivery)
        fresh(final=True)
        _require(_policy(layout,guard.tenant['host']) == (policy_raw,policy) and _state(layout) == before)
        origin(policy)
        fresh(final=True)
        if activate is not None:
            return activate(guard)
        return web_activate.activate(guard, deadline=deadline)
    except BaseException:
        # A journal, consumed run, changed selector inode or unavailable state is
        # evidence of possible traffic. Never dispose on such uncertainty.
        try:
            unserved = _state(layout) == before
        except (ReleaseError,OSError,ValueError,TypeError,KeyError):
            unserved = False
        if unserved:
            if runtime is not None:
                runtime.discard()
            if bundle_identity is not None:
                _remove_owned(layout,bundle,bundle_identity)
            _remove_owned(layout,root,root_identity)
        raise
