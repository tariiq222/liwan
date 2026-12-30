"""Isolated web handover contracts; no host or external service."""
import copy
import importlib
import json
from pathlib import Path
import tempfile
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
import unittest
from unittest.mock import patch

from deploy.release.common import Lock, ReleaseError, write_json


def manifest(release, web):
    return {
        'releaseId': release, 'liwanCommit': web * 40, 'odooCommit': 'a' * 40,
        'images': {'odoo': 'lab/odoo@sha256:' + 'a' * 64, 'web': 'lab/web@sha256:' + web * 64},
        'assetsId': release, 'moduleVersions': {'liwan_core': '19.0.1.0.0'},
        'upgradeModules': [], 'installModules': [], 'mode': 'online', 'affectedServices': ['web'],
        'aiStateVersion': 'ai1',
        'compatibilityEvidence': {'reviewer': 'lab_reviewer', 'reference': 'lab_review',
                                  'apiCompatible': True, 'sessionCompatible': True,
                                  'concurrentWritesCompatible': True, 'jobsCompatible': True},
        'rollbackPolicy': {'oldWritesCompatible': True},
    }


class WebHandover(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory(prefix='liwan-web-handover-')
        self.addCleanup(self.scratch.cleanup)
        self.root = Path(self.scratch.name).resolve()
        (self.root / '.web-handover-lab').write_text('isolated-loopback-only\n')
        self.tenant = {'tenantId': 'tenant_a', 'host': 'a.example.test', 'database': 'db_a',
                       'filestore': 'db_a', 'enabled': True, 'registryRevision': 1}
        self.source, self.target = manifest('r1', 'b'), manifest('r2', 'c')
        self.route = {'schemaVersion': 1, 'tenantId': 'tenant_a', 'identityRevision': 1,
                      'routeRevision': 1, 'fence': 1, 'releaseId': 'r1', 'poolId': 'blue', 'state': 'serving'}
        self.pools = {'schemaVersion': 1, 'pools': {
            name: {'poolId': name, 'releaseId': release, 'odooUrl': 'http://127.0.0.1:19001',
                   'webUrl': f'http://127.0.0.1:{port}', 'wsUrl': 'http://127.0.0.1:19001'}
            for name, release, port in [('blue', 'r1', 19002), ('green', 'r2', 19003)]}}
        self.registry = {'schemaVersion': 1, 'snapshotRevision': 1, 'targets': [self.tenant]}
        write_json(self.root / 'registry.json', self.registry)
        write_json(self.root / 'pools.json', self.pools)
        write_json(self.root / 'tenant_a.json', self.route)

    def invoke(self, *, source=None, target=None, expected=None, ready=None, reverse=False):
        try:
            module = importlib.import_module('deploy.release.web_handover')
        except ModuleNotFoundError:
            self.fail('the isolated web-only handover routine is missing')
        return module.rehearse_web_handover(
            self.root, tenant=self.tenant, source=source or self.source, target=target or self.target,
            expected=expected or self.pin(self.route), target_pool='blue' if reverse else 'green',
            readiness=self.readiness(reverse) if ready is None else ready, reverse=reverse)

    @staticmethod
    def pin(route):
        return {key: route[key] for key in ('releaseId', 'poolId', 'routeRevision', 'fence')}

    def readiness(self, reverse=False):
        return {'tenantId': 'tenant_a', 'identityRevision': 1, 'releaseId': 'r1' if reverse else 'r2',
                'poolId': 'blue' if reverse else 'green', 'routeRevision': 2 if reverse else 1,
                'fence': 2 if reverse else 1, 'health': True, 'retainedAssets': True,
                'sessions': True, 'capacity': True, 'activityClear': True}

    def stored(self):
        return json.loads((self.root / 'tenant_a.json').read_text())

    def refused(self, **kwargs):
        before = (self.root / 'tenant_a.json').read_bytes()
        with self.assertRaises(ReleaseError):
            self.invoke(**kwargs)
        self.assertEqual((self.root / 'tenant_a.json').read_bytes(), before)

    def test_switch_and_reverse_preserve_both_pins_and_pending_leases(self):
        lease = self.root / 'leases' / 'tenant_a' / 'active.json'
        lease.parent.mkdir(parents=True)
        lease.write_text('{"poolId":"pending","routeRevision":0,"fence":0}')
        lease_bytes, pools_bytes = lease.read_bytes(), (self.root / 'pools.json').read_bytes()
        next_route = self.invoke()
        self.assertEqual(next_route, {**self.route, 'releaseId': 'r2', 'poolId': 'green',
                                     'routeRevision': 2, 'fence': 2, 'draining': [self.pin(self.route)]})
        self.assertEqual(self.stored(), next_route)
        back = self.invoke(source=self.target, target=self.source, expected=self.pin(next_route), reverse=True)
        self.assertEqual(back, {**self.route, 'routeRevision': 3, 'fence': 3,
                                'draining': [self.pin(self.route), self.pin(next_route)]})
        self.assertEqual(lease.read_bytes(), lease_bytes)
        self.assertEqual((self.root / 'pools.json').read_bytes(), pools_bytes)
        self.assertEqual(list(self.root.glob('*.retired')), [])
        self.refused(expected=self.pin(back))

    def test_stale_identity_generation_and_unproven_readiness_are_refused(self):
        for field in ('health', 'retainedAssets', 'sessions', 'capacity', 'activityClear'):
            for wrong in (False, 1):
                with self.subTest(field=field, wrong=wrong):
                    self.refused(ready={**self.readiness(), field: wrong})
        for field, wrong in [('releaseId', 'wrong'), ('poolId', 'blue'), ('tenantId', 'tenant_b'),
                             ('identityRevision', 2), ('routeRevision', 2), ('fence', 2), ('unknown', True)]:
            self.refused(ready={**self.readiness(), field: wrong})
        for field, wrong in [('releaseId', 'r0'), ('poolId', 'green'), ('routeRevision', 2), ('fence', 2)]:
            self.refused(expected={**self.pin(self.route), field: wrong})

    def test_incompatible_unreviewed_or_non_web_candidate_is_refused(self):
        variants = []
        for field, value in [('odooCommit', 'd' * 40), ('aiStateVersion', 'ai2'),
                             ('affectedServices', ['web', 'odoo']), ('mode', 'tenant_maintenance'),
                             ('upgradeModules', ['liwan_core']), ('moduleVersions', {'liwan_core': '19.0.2.0.0'}),
                             ('unknown', 'value')]:
            variants.append({**copy.deepcopy(self.target), field: value})
        for field, value in [('images', {'odoo': 'lab/odoo@sha256:' + 'd' * 64}),
                             ('compatibilityEvidence', {'sessionCompatible': False}),
                             ('compatibilityEvidence', {'reference': ''}),
                             ('compatibilityEvidence', {'unknown': True}),
                             ('rollbackPolicy', {'oldWritesCompatible': False}),
                             ('rollbackPolicy', {'unknown': True})]:
            candidate = copy.deepcopy(self.target)
            candidate[field].update(value)
            variants.append(candidate)
        for index, candidate in enumerate(variants):
            with self.subTest(index=index):
                self.refused(target=candidate)

    def test_ci_placeholder_is_not_review_evidence_on_either_side(self):
        for side, release in (('source', self.source), ('target', self.target)):
            write_json(self.root / 'tenant_a.json', self.route)
            unreviewed = copy.deepcopy(release)
            unreviewed['compatibilityEvidence']['reviewer'] = 'unreviewed-ci'
            with self.subTest(side=side):
                self.refused(**{side: unreviewed})

    def operation_fixture(self, mode):
        if mode == 'forward':
            return self.invoke
        next_route = self.invoke()
        if mode == 'reverse':
            return lambda: self.invoke(source=self.target, target=self.source,
                                      expected=self.pin(next_route), reverse=True)
        return lambda: self.retire(next_route, self.route)

    def test_registry_pending_barrier_refuses_all_operations_and_dangling_links(self):
        for mode in ('forward', 'reverse', 'retire'):
            for dangling in (False, True):
                with self.subTest(mode=mode, dangling=dangling):
                    self.setUp()
                    action = self.operation_fixture(mode)
                    before = (self.root / 'tenant_a.json').read_bytes()
                    barrier = self.root / 'registry.json.pending'
                    if dangling:
                        barrier.symlink_to(self.root / 'absent')
                    else:
                        barrier.write_text('{}')
                    with self.assertRaises(ReleaseError):
                        action()
                    self.assertEqual((self.root / 'tenant_a.json').read_bytes(), before)
                    self.assertEqual(list(self.root.glob('*.retired')), [])

    def test_registry_barrier_appearing_during_reads_refuses_all_operations(self):
        module = importlib.import_module('deploy.release.web_handover')
        for mode in ('forward', 'reverse', 'retire'):
            for filename, occurrence in (('registry.json', 1), ('pools.json', 1), ('pools.json', 2)):
                with self.subTest(mode=mode, filename=filename):
                    self.setUp()
                    action = self.operation_fixture(mode)
                    before = (self.root / 'tenant_a.json').read_bytes()
                    original, count = module._json, 0

                    def read(path):
                        nonlocal count
                        value = original(path)
                        if path.name == filename:
                            count += 1
                            if count == occurrence:
                                (self.root / 'registry.json.pending').write_text('{}')
                        return value

                    with patch.object(module, '_json', side_effect=read), self.assertRaises(ReleaseError):
                        action()
                    self.assertEqual((self.root / 'tenant_a.json').read_bytes(), before)

    def test_barrier_after_final_snapshot_check_still_blocks_route_publication(self):
        module = importlib.import_module('deploy.release.web_handover')
        for mode in ('forward', 'reverse', 'retire'):
            self.setUp()
            action = self.operation_fixture(mode)
            before = (self.root / 'tenant_a.json').read_bytes()
            original, count = module._registry, 0

            def read(root):
                nonlocal count
                value = original(root)
                count += 1
                if count == 2:
                    (self.root / 'registry.json.pending').write_text('{}')
                return value

            with patch.object(module, '_registry', side_effect=read), self.assertRaises(ReleaseError):
                action()
            self.assertEqual((self.root / 'tenant_a.json').read_bytes(), before)

    def test_registry_barrier_read_error_and_retirement_publications_fail_closed(self):
        module = importlib.import_module('deploy.release.web_handover')
        for mode in ('forward', 'reverse', 'retire'):
            self.setUp()
            action = self.operation_fixture(mode)
            before = (self.root / 'tenant_a.json').read_bytes()
            original = Path.lstat

            def inspect(path, *args, **kwargs):
                if path.name == 'registry.json.pending':
                    raise PermissionError('synthetic unreadable publication barrier')
                return original(path, *args, **kwargs)

            with patch.object(Path, 'lstat', inspect), self.assertRaises(ReleaseError):
                action()
            self.assertEqual((self.root / 'tenant_a.json').read_bytes(), before)
        for occurrence in (1, 2):
            self.setUp()
            action = self.operation_fixture('retire')
            before = (self.root / 'tenant_a.json').read_bytes()
            original, count = module._unblocked, 0

            def unblocked(*args):
                nonlocal count
                original(*args)
                count += 1
                if count == occurrence:
                    (self.root / 'registry.json.pending').write_text('{}')

            with patch.object(module, '_unblocked', side_effect=unblocked), self.assertRaises(ReleaseError):
                action()
            self.assertEqual((self.root / 'tenant_a.json').read_bytes(), before)
            self.assertEqual(len(list(self.root.glob('*.retired'))), occurrence - 1)

    def test_registry_host_and_resource_rules_apply_to_every_tenant(self):
        invalid = [('host', 'INVALID'), ('host', 'A.EXAMPLE.TEST'), ('host', 'a..example.test'),
                   ('host', 'a.example.test.'), ('host', 'a.' + 'b' * 64 + '.test'),
                   ('host', 'a.' + '.'.join(['b' * 63] * 4)), ('host', 'ä.example.test'),
                   ('database', 'bad/name'), ('database', 'db-invalid'), ('database', 'a' * 64),
                   ('filestore', 'bad/name'), ('filestore', 'db-invalid')]
        for selected in (True, False):
            for field, value in invalid:
                with self.subTest(selected=selected, field=field, value=value):
                    self.setUp()
                    row = self.tenant if selected else {**self.tenant, 'tenantId': 'tenant_b',
                        'host': 'b.example.test', 'database': 'db_b', 'filestore': 'db_b', 'enabled': False}
                    row = {**row, field: value}
                    if field in ('database', 'filestore'):
                        row['database'] = row['filestore'] = value
                    if selected:
                        self.tenant = row
                    write_json(self.root / 'registry.json', {**self.registry,
                        'targets': [row] if selected else [self.tenant, row]})
                    self.refused()

    def test_maintenance_and_unfinished_release_blockers_keep_the_route(self):
        for marker in ('tenant_a.maintenance', 'ai.maintenance', 'run.json', 'halted.json',
                       'maintenance/active', 'tenant_a.blue.1.retired', 'tenant_a.green.2.retired'):
            path = self.root / marker
            path.parent.mkdir(exist_ok=True)
            path.write_text('{}')
            with self.subTest(marker=marker):
                self.refused()
            path.unlink()

    def test_unsafe_unknown_or_mismatched_routing_and_pools_are_refused(self):
        for field, value in [('tenantId', 'tenant_b'), ('identityRevision', 2), ('state', 'maintenance'),
                             ('routeRevision', True), ('fence', 0), ('releaseId', 'r0'),
                             ('unknown', 1), ('draining', [{'poolId': 'missing'}])]:
            write_json(self.root / 'tenant_a.json', {**self.route, field: value})
            with self.subTest(route=field):
                self.refused()
        write_json(self.root / 'tenant_a.json', self.route)
        changes = [('green', 'releaseId', 'wrong'), ('green', 'odooUrl', 'http://127.0.0.1:19099'),
                   ('green', 'webUrl', 'https://example.test'), ('green', 'unknown', True),
                   ('blue', 'wsUrl', 'http://127.0.0.1:19099')]
        for pool, field, value in changes:
            bad = copy.deepcopy(self.pools)
            bad['pools'][pool][field] = value
            write_json(self.root / 'pools.json', bad)
            with self.subTest(pool=pool, field=field):
                self.refused()
        extra = copy.deepcopy(self.pools)
        extra['pools']['third'] = {**extra['pools']['blue'], 'poolId': 'third'}
        write_json(self.root / 'pools.json', extra)
        self.refused()

    def test_wrong_registry_identity_symlinks_and_missing_lab_marker_are_refused(self):
        for change in ({'enabled': False}, {'database': 'other_db'}, {'registryRevision': 2}):
            write_json(self.root / 'registry.json', {**self.registry, 'targets': [{**self.tenant, **change}]})
            self.refused()
        write_json(self.root / 'registry.json', self.registry)
        for filename in ('registry.json', 'pools.json', 'tenant_a.json', '.web-handover-lab'):
            path, outside = self.root / filename, self.root / 'outside.json'
            content = path.read_bytes()
            outside.write_bytes(content)
            path.unlink()
            path.symlink_to(outside)
            self.refused()
            path.unlink()
            path.write_bytes(content)
            outside.unlink()
        (self.root / '.web-handover-lab').unlink()
        self.refused()

    def test_unknown_or_clashing_other_registry_entry_blocks_publication(self):
        for other in ({'tenantId': 'tenant_b', 'unknown': True},
                      {**self.tenant, 'tenantId': 'tenant_b', 'host': 'b.example.test'}):
            write_json(self.root / 'registry.json', {**self.registry, 'targets': [self.tenant, other]})
            self.refused()

    def test_reverse_requires_compatible_writes_health_and_retained_target(self):
        self.refused(reverse=True, source=self.target, target=self.source)
        next_route = self.invoke()
        broken = copy.deepcopy(self.source)
        broken['rollbackPolicy']['oldWritesCompatible'] = False
        self.refused(source=self.target, target=broken, expected=self.pin(next_route), reverse=True)
        self.refused(source=self.target, target=self.source, expected=self.pin(next_route),
                     ready={**self.readiness(True), 'health': False}, reverse=True)
        self.refused(expected=self.pin(next_route))

    def test_one_writer_wins_and_lock_conflicts_never_publish(self):
        with Lock(self.root / 'lock') as held:
            self.assertTrue(held)
            self.refused()
        barrier = Barrier(2)

        def switch():
            barrier.wait(timeout=3)
            try:
                return self.invoke()
            except ReleaseError:
                return None

        with ThreadPoolExecutor(max_workers=2) as executor:
            outcomes = list(executor.map(lambda _: switch(), range(2)))
        self.assertEqual(sum(result is not None for result in outcomes), 1)
        self.assertEqual(self.stored()['routeRevision'], 2)

    def retire(self, expected, generation):
        module = importlib.import_module('deploy.release.web_handover')
        action = getattr(module, 'retire_web_generation', None)
        self.assertTrue(callable(action), 'safe retirement routine is missing')
        return action(self.root, tenant=self.tenant, expected=self.pin(expected), generation=self.pin(generation))

    def test_retirement_blocks_on_active_and_pending_then_allows_another_forward(self):
        next_route = self.invoke()
        back = self.invoke(source=self.target, target=self.source, expected=self.pin(next_route), reverse=True)
        directory = self.root / 'leases' / self.tenant['tenantId']
        directory.mkdir(parents=True)
        lease = {'tenantId': 'tenant_a', 'pid': 42, 'operation': 'http', **self.pin(self.route)}
        lease.pop('releaseId')
        old, pending, current = [directory / (f'00000000-0000-4000-8000-{n:012d}.json') for n in range(3)]
        write_json(old, lease)
        write_json(pending, {**lease, 'poolId': 'pending', 'routeRevision': 0, 'fence': 0})
        write_json(current, {**lease, 'routeRevision': 3, 'fence': 3})
        before = {path: path.read_bytes() for path in (old, pending, current)}
        self.assertFalse(self.retire(back, self.route))
        self.assertTrue((self.root / 'tenant_a.blue.1.retired').is_file())
        self.assertEqual(self.stored(), back)
        self.assertEqual({path: path.read_bytes() for path in before}, before)
        old.unlink()  # only the test simulates the operation naturally finishing
        self.assertFalse(self.retire(back, self.route))
        pending.unlink()
        self.assertTrue(self.retire(back, self.route))
        self.refused(expected=self.pin(back), ready={**self.readiness(), 'routeRevision': 3, 'fence': 3})
        self.assertTrue(self.retire(self.stored(), next_route))
        clean = self.stored()
        self.assertEqual(clean['draining'], [])
        self.assertEqual(current.read_bytes(), before[current])
        again = self.invoke(expected=self.pin(clean), ready={**self.readiness(), 'routeRevision': 3, 'fence': 3})
        self.assertEqual((again['routeRevision'], again['fence']), (4, 4))

    def test_uncertain_or_malformed_lease_blocks_retirement_without_deletion(self):
        next_route = self.invoke()
        directory = self.root / 'leases' / self.tenant['tenantId']
        directory.mkdir(parents=True)
        path = directory / '00000000-0000-4000-8000-000000000000.json'
        for text in ('{', '{}', '{"tenantId":"tenant_b"}',
                     '{"tenantId":"tenant_a","tenantId":"tenant_b"}'):
            path.write_text(text)
            with self.assertRaises(ReleaseError):
                self.retire(next_route, self.route)
            self.assertEqual(path.read_text(), text)
            self.assertEqual(self.stored(), next_route)
        path.unlink()
        temporary = directory / '00000000-0000-4000-8000-000000000000.json.tmp'
        temporary.write_text('{}')
        self.assertFalse(self.retire(next_route, self.route))
        self.assertEqual(temporary.read_text(), '{}')

    def test_retirement_refuses_current_or_stale_generation_and_unsafe_lease_tree(self):
        next_route = self.invoke()
        for expected, generation in ((self.route, self.route), (next_route, next_route)):
            with self.assertRaises(ReleaseError):
                self.retire(expected, generation)
        outside = self.root / 'outside'
        outside.mkdir()
        (self.root / 'leases').symlink_to(outside, target_is_directory=True)
        with self.assertRaises(ReleaseError):
            self.retire(next_route, self.route)
        self.assertEqual(list(outside.iterdir()), [])


if __name__ == '__main__':
    unittest.main()
