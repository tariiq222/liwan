# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""What the bucket half promises, proven offline against an in-memory source.

Every rule here is checked by a test that fails when the rule is removed: the index is one
``<sha256>  <key>`` line per object in key order and the same bytes for the same input, a
copy holds exactly the objects the dump references, a referenced object that is missing or
whose size or SHA-1 differs is a refusal that names no key, a key that could leave the
root is a refusal, and ``populate`` fails when the object read back is not the one it
wrote. Nothing here opens a socket, starts a database, or holds a credential.
"""
from __future__ import annotations

import hashlib
import io
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, unquote, urlsplit

from deploy import s3_client
from deploy.backup import bucket, verify
from deploy.backup.artifact import CONTENTS_MEMBER, DATABASE_MEMBER, MANIFEST_NAME, OBJECTS_DIRECTORY
from deploy.backup.bucket import (
    BucketManifest,
    ObjectMeta,
    ObjectReference,
    ReferencedObjectsError,
    S3BucketSource,
)
from deploy.backup.errors import BackupError
from deploy.s3_client import StorageError

SECRET = 'LIWAN-test-secret-that-must-never-appear'


def references(objects: dict[str, bytes]) -> dict[str, ObjectReference]:
    """What a dump holds for these objects: each key with its SHA-1 and its size."""
    return {
        key: ObjectReference(sha1=hashlib.sha1(value).hexdigest(), size=len(value))
        for key, value in objects.items()
    }


class MemoryBucket:
    """A bucket in memory: the four operations, holding the key like a real source."""

    def __init__(self, objects: dict[str, bytes] | None = None) -> None:
        self.objects = dict(objects or {})
        self.secret = SECRET
        self.fetched: list[list[str]] = []

    def reference_key(self, store_fname: str) -> str:
        return bucket.filestore_reference_key(store_fname)

    def get_files(self, keys, root: Path) -> set[str]:
        self.fetched.append(list(keys))
        for key in keys:
            if key in self.objects:
                target = Path(root, *key.split('/'))
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(self.objects[key])
        return set()

    def copy_out(self, destination: Path) -> BucketManifest:
        """Copy every object this bucket holds, as a dump that references all of them would."""
        return bucket.copy_out(self, references(self.objects), destination)

    def readback_sha256(self, key: str, expected_size: int) -> str:
        if key not in self.objects or len(self.objects[key]) != expected_size:
            raise StorageError(f'object missing or wrong size: {key}')
        return hashlib.sha256(self.objects[key]).hexdigest()

    def put_file(self, key: str, source: Path) -> None:
        self.objects[key] = Path(source).read_bytes()


class DriftingRead(MemoryBucket):
    """A bucket that changes the first stored byte without changing the size."""

    def readback_sha256(self, key: str, expected_size: int) -> str:
        return hashlib.sha256(b'!' + self.objects[key][1:]).hexdigest()


class BucketCase(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix='liwan-bucket-')).resolve()
        self.addCleanup(shutil.rmtree, self.root, True)

    def destination(self, name: str = 'artifact') -> Path:
        path = self.root / name
        path.mkdir()
        return path

    def digests(self, objects: dict[str, bytes]) -> dict[str, str]:
        return {key: hashlib.sha256(value).hexdigest() for key, value in objects.items()}


class TestIndex(BucketCase):
    def test_it_is_one_sorted_line_per_object(self):
        objects = [ObjectMeta(key='ab/cdef', size=3), ObjectMeta(key='aa/bb', size=5)]
        index = bucket.index_bytes(objects, {'ab/cdef': 'b' * 64, 'aa/bb': 'a' * 64})
        self.assertEqual(index, (f"{'a' * 64}  aa/bb\n{'b' * 64}  ab/cdef\n").encode('ascii'))

    def test_the_same_objects_produce_the_same_bytes_whatever_their_order(self):
        digests = {'ab/cdef': 'b' * 64, 'aa/bb': 'a' * 64}
        first = bucket.index_bytes([ObjectMeta('ab/cdef', 3), ObjectMeta('aa/bb', 5)], digests)
        second = bucket.index_bytes([ObjectMeta('aa/bb', 5), ObjectMeta('ab/cdef', 3)], digests)
        self.assertEqual(first, second)

    def test_it_uses_the_tree_digest_convention(self):
        root = self.destination('objects')
        (root / 'ab').mkdir()
        (root / 'ab' / 'cdef').write_bytes(b'attachment payload')
        manifest = bucket.tree_manifest(root)
        self.assertEqual(manifest.index, b'%s  ab/cdef\n' % (
            hashlib.sha256(b'attachment payload').hexdigest().encode('ascii'),
        ))
        self.assertEqual(manifest.index_sha256, hashlib.sha256(manifest.index).hexdigest())
        self.assertEqual((manifest.object_count, manifest.object_bytes),
                         (1, len(b'attachment payload')))

    def test_a_key_that_is_an_ancestor_of_another_key_is_refused(self):
        for keys in (
            ('a', 'a/b'),
            ('a', 'a-1', 'a/b'),
            ('a/b', 'a/b/c/d'),
        ):
            with self.subTest(keys=keys):
                objects = [ObjectMeta(key, 1) for key in keys]
                with self.assertRaises(BackupError) as refused:
                    bucket.require_objects(objects)
                self.assertIn(keys[0], str(refused.exception))
                self.assertIn(keys[-1], str(refused.exception))
        # Keys that share a string prefix without a path boundary do not collide.
        ordered = bucket.require_objects([ObjectMeta('ab', 1), ObjectMeta('a', 1)])
        self.assertEqual([meta.key for meta in ordered], ['a', 'ab'])

    def test_a_duplicate_key_is_refused(self):
        objects = [ObjectMeta('ab/cdef', 3), ObjectMeta('ab/cdef', 3)]
        with self.assertRaises(BackupError):
            bucket.index_bytes(objects, {'ab/cdef': 'a' * 64})
        with self.assertRaises(BackupError):
            bucket.totals(objects)

    def test_a_key_that_could_leave_the_root_is_refused(self):
        for key in ('../escape', '/absolute', 'a//b', 'a/./b', 'a\\b', ''):
            with self.subTest(key=key), self.assertRaises(BackupError):
                bucket.index_bytes([ObjectMeta(key, 1)], {key: 'a' * 64})

    def test_a_control_character_in_a_key_is_refused(self):
        for key in ('a\nb', 'a\rb', 'a\tb', 'a\x00b', 'a\x7fb'):
            with self.subTest(key=key), self.assertRaises(BackupError):
                bucket.require_object_key(key)
            with self.subTest(key=key), self.assertRaises(BackupError):
                bucket.index_bytes([ObjectMeta(key, 1)], {key: 'a' * 64})

    def test_the_refusal_does_not_echo_the_control_character(self):
        with self.assertRaises(BackupError) as refused:
            bucket.require_object_key('a\tb')
        self.assertIn('control character', str(refused.exception))
        self.assertNotIn('\t', str(refused.exception))
        self.assertNotIn('a\tb', str(refused.exception))

    def test_the_single_key_that_forged_a_second_index_line_is_refused(self):
        first, second = 'a' * 64, 'b' * 64
        forged_key = f'ab\n{second}  cd/ef'
        with self.assertRaises(BackupError):
            bucket.index_bytes([ObjectMeta(forged_key, 1)], {forged_key: first})

    def test_an_object_without_a_digest_or_with_a_short_one_is_refused(self):
        objects = [ObjectMeta('ab/cdef', 3)]
        for digests in ({}, {'ab/cdef': 'nothex'}, {'ab/cdef': 'A' * 64}):
            with self.subTest(digests=digests), self.assertRaises(BackupError):
                bucket.index_bytes(objects, digests)


class TestCopyOut(BucketCase):
    def test_it_writes_the_index_and_every_referenced_object(self):
        source = MemoryBucket({'ab/cdef': b'attachment', 'aa/bb': b'second'})
        destination = self.destination()
        manifest = source.copy_out(destination)
        self.assertEqual(sorted(path.name for path in destination.iterdir()),
                         sorted([CONTENTS_MEMBER, OBJECTS_DIRECTORY]))
        self.assertEqual((destination / OBJECTS_DIRECTORY / 'ab' / 'cdef').read_bytes(), b'attachment')
        self.assertEqual((destination / OBJECTS_DIRECTORY / 'aa' / 'bb').read_bytes(), b'second')
        self.assertEqual((destination / CONTENTS_MEMBER).read_bytes(), manifest.index)
        self.assertEqual(manifest.index_sha256, hashlib.sha256(manifest.index).hexdigest())
        self.assertEqual((manifest.object_count, manifest.object_bytes), (2, 16))
        self.assertEqual(source.fetched, [['aa/bb', 'ab/cdef']])

    def test_an_object_nothing_references_is_never_read(self):
        source = MemoryBucket({'ab/cdef': b'attachment', 'zz/orphan': b'half written'})
        destination = self.destination()
        manifest = bucket.copy_out(source, references({'ab/cdef': b'attachment'}), destination)
        self.assertEqual(source.fetched, [['ab/cdef']])
        self.assertEqual(manifest.object_count, 1)
        self.assertFalse((destination / OBJECTS_DIRECTORY / 'zz').exists())

    def test_two_copies_of_the_same_bucket_are_byte_identical(self):
        source = MemoryBucket({'ab/cdef': b'attachment', 'aa/bb': b'second'})
        first, second = self.destination('first'), self.destination('second')
        source.copy_out(first)
        source.copy_out(second)
        self.assertEqual((first / CONTENTS_MEMBER).read_bytes(), (second / CONTENTS_MEMBER).read_bytes())
        for key in ('ab/cdef', 'aa/bb'):
            self.assertEqual((first / OBJECTS_DIRECTORY / key).read_bytes(),
                             (second / OBJECTS_DIRECTORY / key).read_bytes())

    def test_the_empty_source_writes_the_empty_index(self):
        destination = self.destination()
        manifest = bucket.copy_out(None, {}, destination)
        self.assertEqual((destination / CONTENTS_MEMBER).read_bytes(), b'')
        self.assertEqual(manifest, BucketManifest(index=b'', index_sha256=hashlib.sha256(b'').hexdigest(),
                                                 object_count=0, object_bytes=0))

    def test_a_database_only_source_cannot_reference_an_object(self):
        with self.assertRaises(BackupError):
            bucket.copy_out(None, references({'ab/cdef': b'attachment'}), self.destination())

    def test_an_existing_copy_is_not_overwritten(self):
        source = MemoryBucket({'ab/cdef': b'attachment'})
        destination = self.destination()
        source.copy_out(destination)
        with self.assertRaises(BackupError):
            source.copy_out(destination)

    def test_a_missing_referenced_object_is_refused_and_no_index_is_written(self):
        wanted = references({'ab/cdef': b'attachment', 'cd/missing': b'deleted'})
        destination = self.destination()
        with self.assertRaises(ReferencedObjectsError) as refused:
            bucket.copy_out(MemoryBucket({'ab/cdef': b'attachment'}), wanted, destination)
        self.assertEqual((refused.exception.missing, refused.exception.altered), (1, 0))
        self.assertNotIn('cd/missing', str(refused.exception))
        self.assertFalse((destination / CONTENTS_MEMBER).exists())

    def test_a_size_the_dump_did_not_record_is_refused(self):
        wanted = {'ab/cdef': ObjectReference(sha1=hashlib.sha1(b'attachment').hexdigest(), size=99)}
        with self.assertRaises(ReferencedObjectsError) as refused:
            bucket.copy_out(MemoryBucket({'ab/cdef': b'attachment'}), wanted, self.destination())
        self.assertEqual((refused.exception.missing, refused.exception.altered), (0, 1))

    def test_bytes_the_dump_did_not_record_are_refused_even_at_the_same_size(self):
        wanted = references({'ab/cdef': b'attachment'})
        destination = self.destination()
        with self.assertRaises(ReferencedObjectsError) as refused:
            bucket.copy_out(MemoryBucket({'ab/cdef': b'ATTACHMENT'}), wanted, destination)
        self.assertEqual((refused.exception.missing, refused.exception.altered), (0, 1))
        self.assertFalse((destination / CONTENTS_MEMBER).exists())

    def test_an_object_the_source_returned_unasked_is_refused(self):
        class Generous(MemoryBucket):
            def get_files(self, keys, root):
                return super().get_files({**keys, 'zz/extra': 0}, root)

        source = Generous({'ab/cdef': b'attachment', 'zz/extra': b'unreferenced'})
        destination = self.destination()
        with self.assertRaisesRegex(BackupError, 'not the ones the dump references'):
            bucket.copy_out(source, references({'ab/cdef': b'attachment'}), destination)
        self.assertFalse((destination / CONTENTS_MEMBER).exists())

    def test_a_reference_needs_a_real_sha1_and_size(self):
        for sha1, size in (('', 1), ('A' * 40, 1), ('a' * 64, 1), ('a' * 40, -1), ('a' * 40, True)):
            with self.subTest(sha1=sha1, size=size), self.assertRaises(BackupError):
                ObjectReference(sha1=sha1, size=size)

    def test_a_key_that_could_leave_the_root_is_refused_before_any_read(self):
        for key in ('../escape', '/absolute'):
            source = MemoryBucket({key: b'x'})
            with self.subTest(key=key), self.assertRaises(BackupError):
                source.copy_out(self.destination(key.replace('/', '-')))
            self.assertEqual(source.fetched, [])

    def test_colliding_ancestor_and_child_keys_raise_backup_error_before_any_read(self):
        destination = self.destination('collide')
        source = MemoryBucket({'a': b'x', 'a/b': b'y'})
        with self.assertRaises(BackupError) as refused:
            source.copy_out(destination)
        self.assertIn('a', str(refused.exception))
        self.assertIn('a/b', str(refused.exception))
        self.assertEqual(list(destination.iterdir()), [])
        self.assertEqual(source.fetched, [])

    def test_zero_byte_objects_copy_out_with_positive_count_and_zero_bytes(self):
        source = MemoryBucket({'ab/empty': b'', 'cd/marker': b''})
        destination = self.destination('zeros')
        manifest = source.copy_out(destination)
        self.assertEqual((manifest.object_count, manifest.object_bytes), (2, 0))
        self.assertEqual((destination / OBJECTS_DIRECTORY / 'ab' / 'empty').read_bytes(), b'')
        self.assertEqual((destination / OBJECTS_DIRECTORY / 'cd' / 'marker').read_bytes(), b'')


class TestReferenceKeys(BucketCase):
    def test_a_filestore_names_its_object_by_the_store_fname_itself(self):
        self.assertEqual(bucket.filestore_reference_key('ab/cdef'), 'ab/cdef')
        self.assertEqual(bucket.DirectoryBucket(self.root).reference_key('ab/cdef'), 'ab/cdef')

    def test_a_bucket_names_its_object_by_the_part_after_the_storage_code(self):
        self.assertEqual(bucket.bucket_reference_key('tenant_s3://ab/cdef'), 'ab/cdef')

    def test_a_reference_of_the_other_shape_is_refused(self):
        with self.assertRaises(BackupError):
            bucket.filestore_reference_key('tenant_s3://ab/cdef')
        for store_fname in ('ab/cdef', '://ab/cdef'):
            with self.subTest(store_fname=store_fname), self.assertRaises(BackupError):
                bucket.bucket_reference_key(store_fname)

    def test_a_reference_that_could_leave_the_root_is_refused(self):
        for store_fname in ('../escape', '/absolute', 'ab/bad\nkey', ''):
            with self.subTest(store_fname=store_fname), self.assertRaises(BackupError):
                bucket.filestore_reference_key(store_fname)
        with self.assertRaises(BackupError):
            bucket.bucket_reference_key('tenant_s3://../escape')


class TestDirectoryBucketRead(BucketCase):
    def store(self, objects: dict[str, bytes]) -> Path:
        root = self.root / 'filestore'
        for key, value in objects.items():
            path = root.joinpath(*key.split('/'))
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(value)
        return root

    def test_it_copies_the_named_objects_and_leaves_an_absent_one_absent(self):
        root = self.store({'ab/cdef': b'attachment', 'zz/orphan': b'unreferenced'})
        target = self.destination('objects')
        bucket.DirectoryBucket(root).get_files({'ab/cdef': 1024, 'cd/absent': 1}, target)
        self.assertEqual(sorted(path.relative_to(target).as_posix() for path in target.rglob('*') if path.is_file()),
                         ['ab/cdef'])
        self.assertEqual((target / 'ab' / 'cdef').read_bytes(), b'attachment')

    def test_a_file_larger_than_its_row_is_not_copied_past_the_stated_size(self):
        root = self.store({'ab/cdef': bytes(4096)})
        destination = self.destination()
        with self.assertRaises(ReferencedObjectsError) as refused:
            bucket.copy_out(bucket.DirectoryBucket(root), {'ab/cdef': ObjectReference(sha1=hashlib.sha1(bytes(4096)).hexdigest(), size=10)}, destination)
        self.assertEqual(refused.exception.altered, 1)
        self.assertEqual((destination / 'objects' / 'ab' / 'cdef').stat().st_size, 11)

    def test_a_link_at_the_object_or_at_a_parent_is_not_an_object_it_holds(self):
        root = self.store({'ab/cdef': b'attachment'})
        outside = self.root / 'outside'
        outside.mkdir()
        (outside / 'secret').write_bytes(b'not the tenant\'s bytes')
        (root / 'ab' / 'link').symlink_to(outside / 'secret')
        (root / 'cd').symlink_to(outside)
        target = self.destination('objects')
        bucket.DirectoryBucket(root).get_files({'ab/link': 1024, 'cd/secret': 1024, 'ab': 1024}, target)
        self.assertEqual([path for path in target.rglob('*') if path.is_file()], [])

    def test_a_linked_object_is_counted_missing_by_the_copy(self):
        root = self.store({'ab/cdef': b'attachment'})
        (root / 'ab' / 'link').symlink_to(root / 'ab' / 'cdef')
        with self.assertRaises(ReferencedObjectsError) as refused:
            bucket.copy_out(bucket.DirectoryBucket(root), references({'ab/link': b'attachment'}), self.destination())
        self.assertEqual(refused.exception.missing, 1)


class TestCompare(BucketCase):
    def copied(self) -> tuple[Path, bytes]:
        destination = self.destination()
        manifest = MemoryBucket({'ab/cdef': b'attachment', 'aa/bb': b'second'}).copy_out(destination)
        return destination / OBJECTS_DIRECTORY, manifest.index

    def test_the_tree_the_index_describes_has_no_difference(self):
        objects, index = self.copied()
        self.assertEqual(bucket.compare(index, objects), [])

    def test_a_missing_a_changed_and_an_extra_object_are_all_named(self):
        objects, index = self.copied()
        (objects / 'ab' / 'cdef').unlink()
        (objects / 'aa' / 'bb').write_bytes(b'different bytes')
        (objects / 'cd').mkdir()
        (objects / 'cd' / 'extra').write_bytes(b'extra')
        self.assertEqual(bucket.compare(index, objects), ['aa/bb', 'ab/cdef', 'cd/extra'])

    def test_a_symlink_in_the_tree_is_refused(self):
        objects, index = self.copied()
        (objects / 'cd').symlink_to('/etc/hosts')
        with self.assertRaises(BackupError):
            bucket.compare(index, objects)

    def test_a_malformed_or_repeated_index_is_refused(self):
        objects, index = self.copied()
        for malformed in (b'not an index\n', index + index.split(b'\n')[0] + b'\n'):
            with self.subTest(malformed=malformed), self.assertRaises(BackupError):
                bucket.compare(malformed, objects)

    def test_a_forged_index_line_is_refused_on_read(self):
        digest, other = 'a' * 64, 'b' * 64
        forged = (
            f'{digest} ab/cdef\n',          # one space, not two
            f'{digest}  ab\tcdef\n',        # a tab inside the key
            f'{digest}  ab\rcdef\n',        # a carriage return inside the key
            f'{digest}  ab\x00cdef\n',      # a NUL inside the key
            f'{digest}  ab/cdef',           # no final newline
            f'{digest}  ab/cdef\n\n{other}  aa/bb\n',  # a blank line between objects
        )
        for index in forged:
            with self.subTest(index=index), self.assertRaises(BackupError):
                bucket.parse_index(index.encode('latin-1'))
        self.assertEqual(bucket.parse_index(b''), {})
        self.assertEqual(bucket.parse_index(f'{digest}  ab/cdef\n'.encode('ascii')),
                         {'ab/cdef': digest})


class TestPopulate(BucketCase):
    def artifact(self, objects: dict[str, bytes] | None = None) -> tuple[Path, str]:
        destination = self.destination()
        payload = objects if objects is not None else {'ab/cdef': b'attachment', 'aa/bb': b'second'}
        manifest = MemoryBucket(payload).copy_out(destination)
        return destination, manifest.index_sha256

    def test_it_writes_every_object_and_reads_it_back(self):
        artifact, digest = self.artifact()
        target = MemoryBucket()
        bucket.populate(artifact, target, digest)
        self.assertEqual(target.objects, {'ab/cdef': b'attachment', 'aa/bb': b'second'})

    def test_it_populates_a_directory_and_reads_the_objects_back(self):
        artifact, digest = self.artifact({'ab/cdef': b'attachment', '00/empty': b''})
        target = self.destination('target')
        self.assertEqual(bucket.populate(artifact, bucket.DirectoryBucket(target), digest), 2)
        self.assertEqual((target / 'ab/cdef').read_bytes(), b'attachment')
        self.assertEqual((target / '00/empty').read_bytes(), b'')

    def test_zero_byte_objects_populate_and_verify(self):
        artifact, digest = self.artifact({'ab/empty': b'', 'cd/marker': b''})
        target = MemoryBucket()
        bucket.populate(artifact, target, digest)
        self.assertEqual(target.objects, {'ab/empty': b'', 'cd/marker': b''})

    def test_a_wrong_index_digest_is_refused_before_any_write(self):
        artifact, digest = self.artifact()
        target = MemoryBucket()
        other = 'f' * 64
        self.assertNotEqual(other, digest)
        with self.assertRaisesRegex(BackupError, 'pinned manifest digest'):
            bucket.populate(artifact, target, other)
        self.assertEqual(target.objects, {})
        # Even a self-consistent tampered artifact is refused when its index digest does not match.
        (artifact / OBJECTS_DIRECTORY / 'ab' / 'cdef').write_bytes(b'forged')
        tampered = bucket.tree_manifest(artifact / OBJECTS_DIRECTORY)
        (artifact / CONTENTS_MEMBER).write_bytes(tampered.index)
        with self.assertRaisesRegex(BackupError, 'pinned manifest digest'):
            bucket.populate(artifact, target, digest)
        self.assertEqual(target.objects, {})

    def test_a_malformed_or_zeroed_expected_digest_is_refused_before_any_write(self):
        artifact, _digest = self.artifact()
        target = MemoryBucket()
        for bad in ('', 'not-hex', '0' * 64):
            with self.subTest(bad=bad), self.assertRaises(BackupError):
                bucket.populate(artifact, target, bad)
        self.assertEqual(target.objects, {})

    def test_a_short_artifact_is_refused_before_any_write(self):
        artifact, digest = self.artifact()
        (artifact / OBJECTS_DIRECTORY / 'ab' / 'cdef').unlink()
        target = MemoryBucket()
        with self.assertRaisesRegex(BackupError, 'short of') as refused:
            bucket.populate(artifact, target, digest)
        self.assertIn('ab/cdef', str(refused.exception))
        self.assertNotIn('does not name', str(refused.exception))
        self.assertEqual(target.objects, {})

    def test_an_extra_object_is_refused_with_its_own_message(self):
        artifact, digest = self.artifact()
        (artifact / OBJECTS_DIRECTORY / 'cd').mkdir()
        (artifact / OBJECTS_DIRECTORY / 'cd' / 'extra').write_bytes(b'extra')
        target = MemoryBucket()
        with self.assertRaises(BackupError) as refused:
            bucket.populate(artifact, target, digest)
        self.assertIn('does not name', str(refused.exception))
        self.assertIn('cd/extra', str(refused.exception))
        self.assertNotIn('short of', str(refused.exception))
        self.assertEqual(target.objects, {})

    def test_a_read_back_that_differs_fails_the_populate(self):
        artifact, digest = self.artifact()
        with self.assertRaisesRegex(BackupError, 'aa/bb'):
            bucket.populate(artifact, DriftingRead(), digest)

    def test_an_artifact_without_its_index_is_refused(self):
        artifact, digest = self.artifact()
        (artifact / CONTENTS_MEMBER).unlink()
        with self.assertRaises(BackupError):
            bucket.populate(artifact, MemoryBucket(), digest)


class TestDirectoryBucketWrite(BucketCase):
    def payload(self, content: bytes = b'payload') -> Path:
        path = self.root / 'payload'
        path.write_bytes(content)
        return path

    def test_a_new_object_is_written_under_its_key(self):
        root = self.destination('bucket')
        bucket.DirectoryBucket(root).put_file('ab/cdef', self.payload())
        self.assertEqual((root / 'ab' / 'cdef').read_bytes(), b'payload')
        self.assertFalse((root / 'ab' / 'cdef').is_symlink())

    def test_an_existing_object_is_not_overwritten(self):
        root = self.destination('bucket')
        target = bucket.DirectoryBucket(root)
        target.put_file('ab/cdef', self.payload())
        with self.assertRaises(BackupError):
            target.put_file('ab/cdef', self.payload(b'second'))
        self.assertEqual((root / 'ab' / 'cdef').read_bytes(), b'payload')

    def test_a_symlinked_target_is_refused_and_nothing_is_written_outside(self):
        root = self.destination('bucket')
        outside = self.root / 'outside'
        outside.write_bytes(b'original')
        (root / 'ab').mkdir()
        (root / 'ab' / 'cdef').symlink_to(outside)
        with self.assertRaises(BackupError):
            bucket.DirectoryBucket(root).put_file('ab/cdef', self.payload(b'pwned'))
        self.assertEqual(outside.read_bytes(), b'original')
        self.assertTrue((root / 'ab' / 'cdef').is_symlink())

    def test_a_symlinked_parent_is_refused_and_nothing_is_written_outside(self):
        root = self.destination('bucket')
        outside = self.destination('outside')
        (root / 'ab').symlink_to(outside, target_is_directory=True)
        with self.assertRaises(BackupError):
            bucket.DirectoryBucket(root).put_file('ab/cdef', self.payload(b'pwned'))
        self.assertEqual(list(outside.iterdir()), [])


class TestNoSecret(BucketCase):
    def test_no_secret_reaches_a_manifest_or_a_message(self):
        source = MemoryBucket({'ab/cdef': b'attachment'})
        destination = self.destination()
        manifest = source.copy_out(destination)
        self.assertNotIn(SECRET, repr(manifest))
        self.assertNotIn(SECRET, repr(ObjectMeta('ab/cdef', 3)))
        self.assertEqual(set(manifest.payload()), {
            'contents_sha256', 'contents_object_count', 'contents_object_bytes',
        })
        self.assertNotIn(SECRET, (destination / CONTENTS_MEMBER).read_text(encoding='ascii'))

        wanted = references({'ab/cdef': b'attachment', 'cd/absent': b'x'})
        with self.assertRaises(BackupError) as refused:
            bucket.copy_out(MemoryBucket({'ab/cdef': b'attachment'}), wanted, self.destination('second'))
        self.assertNotIn(SECRET, str(refused.exception))


class FakeS3Transport:
    """In-memory S3 HTTP transport supporting ListObjectsV2, HEAD, GET, PUT, and multipart uploads."""

    def __init__(self, bucket_name: str, initial: dict[str, bytes] | None = None) -> None:
        self.bucket = bucket_name
        self.objects: dict[str, bytes] = dict(initial or {})
        self._uploads: dict[str, tuple[str, dict[int, bytes]]] = {}
        self._next_upload = 1

    def __call__(self, request: s3_client.HttpRequest) -> tuple[int, dict[str, str], bytes]:
        parsed = urlsplit(request.url)
        prefix = f'/{self.bucket}'
        assert parsed.path.startswith(prefix), parsed.path
        raw_key = parsed.path[len(prefix):].lstrip('/')
        key = unquote(raw_key)
        query = parse_qs(parsed.query, keep_blank_values=True)

        if request.method == 'GET' and not key and query.get('list-type') == ['2']:
            filter_prefix = query.get('prefix', [''])[0]
            items = [
                f'<Contents><Key>{k}</Key><Size>{len(v)}</Size></Contents>'
                for k, v in sorted(self.objects.items()) if k.startswith(filter_prefix)
            ]
            body = f'<ListBucketResult><IsTruncated>false</IsTruncated>{"".join(items)}</ListBucketResult>'.encode('utf-8')
            return 200, {}, body

        if request.method == 'HEAD':
            if key not in self.objects:
                return 404, {}, b''
            return 200, {'Content-Length': str(len(self.objects[key]))}, b''

        if request.method == 'GET':
            if key not in self.objects:
                return 404, {}, b''
            data = self.objects[key]
            if request.download is not None:
                request.download.write(data)
                return 200, {'Content-Length': str(len(data))}, b''
            return 200, {'Content-Length': str(len(data))}, data

        if request.method == 'POST' and 'uploads' in query:
            upload_id = f'up-{self._next_upload}'
            self._next_upload += 1
            self._uploads[upload_id] = (key, {})
            body = f'<InitiateMultipartUploadResult><UploadId>{upload_id}</UploadId></InitiateMultipartUploadResult>'.encode('utf-8')
            return 200, {}, body

        if request.method == 'PUT' and 'uploadId' in query:
            upload_id = query['uploadId'][0]
            part_number = int(query['partNumber'][0])
            self._uploads[upload_id][1][part_number] = request.body
            return 200, {'ETag': f'"part-{part_number}"'}, b''

        if request.method == 'POST' and 'uploadId' in query:
            upload_id = query['uploadId'][0]
            target_key, parts = self._uploads.pop(upload_id)
            headers_lower = {k.lower(): v for k, v in request.headers.items()}
            if headers_lower.get('if-none-match') == '*' and target_key in self.objects:
                return 412, {}, b''
            self.objects[target_key] = b''.join(parts[n] for n in sorted(parts))
            return 200, {}, b'<CompleteMultipartUploadResult/>'

        if request.method == 'DELETE' and 'uploadId' in query:
            self._uploads.pop(query['uploadId'][0], None)
            return 204, {}, b''

        if request.method == 'PUT':
            headers_lower = {k.lower(): v for k, v in request.headers.items()}
            if headers_lower.get('if-none-match') == '*' and key in self.objects:
                return 412, {}, b''
            self.objects[key] = request.body
            return 200, {}, b''

        return 405, {}, b''


class TestS3BucketSourceAndVerify(BucketCase):
    def _credentials(self, bucket_name: str = 'tenant-bucket') -> s3_client.Credentials:
        return s3_client.Credentials(
            access_key='AKIA_TEST_KEY',
            secret_key=SECRET,
            region='me-jeddah-1',
            endpoint='https://namespace.compat.objectstorage.me-jeddah-1.oraclecloud.com',
            bucket=bucket_name,
        )

    def test_an_oversized_remote_object_is_counted_without_downloading_it(self):
        initial = {'ab/cdef': b'longer than the row'}
        calls = []
        remote = FakeS3Transport('tenant-src', initial)

        def transport(request):
            calls.append(request.method)
            return remote(request)

        source = S3BucketSource.from_credentials(self._credentials('tenant-src'), transport=transport)
        with self.assertRaises(ReferencedObjectsError) as refused:
            bucket.copy_out(source, references({'ab/cdef': b'abc', 'cd/absent': b'x'}), self.destination())
        self.assertEqual((refused.exception.missing, refused.exception.altered), (1, 1))
        self.assertEqual(calls, ['HEAD', 'HEAD'])

    def test_each_downloaded_object_is_reported_once_and_a_failed_one_never(self):
        remote = FakeS3Transport('tenant-src', {'ab/one': b'abc', 'ab/two': b'abc', 'cd/larger': b'longer than the row'})
        sizes = {'ab/one': 3, 'cd/absent': 3, 'cd/larger': 3, 'ab/two': 3}

        def refusing(request):
            return (403, {}, b'') if request.method == 'GET' and request.url.endswith('ab/two') else remote(request)

        for transport, downloaded in ((remote, ['one', 'two']), (refusing, ['one'])):
            root = self.destination(f'objects-{len(downloaded)}')
            source = S3BucketSource.from_credentials(self._credentials('tenant-src'), transport=transport)
            with self.subTest(downloaded=downloaded), patch.object(bucket.watch, 'moved') as moved:
                if transport is refusing:
                    with self.assertRaises(StorageError):
                        source.get_files(sizes, root)
                else:
                    self.assertEqual({'cd/larger'}, source.get_files(sizes, root))
                self.assertEqual(downloaded, sorted(path.name for path in root.rglob('*') if path.is_file()))
                self.assertEqual(len(downloaded), moved.call_count)

    def test_restore_readback_refuses_a_mismatched_head_before_get(self):
        for reported_size in (2, 4000):
            with self.subTest(reported_size=reported_size):
                artifact = self.destination(f'artifact-{reported_size}')
                manifest = MemoryBucket({'ab/cdef': b'abc'}).copy_out(artifact)
                remote = FakeS3Transport('tenant-dst')
                reads = []

                def transport(request):
                    if request.method in ('HEAD', 'GET'):
                        reads.append(request.method)
                    if request.method == 'HEAD':
                        return 200, {'Content-Length': str(reported_size)}, b''
                    return remote(request)

                target = S3BucketSource.from_credentials(self._credentials('tenant-dst'), transport=transport)
                with self.assertRaisesRegex(BackupError, 'size'):
                    bucket.populate(artifact, target, manifest.index_sha256)
                self.assertEqual(reads, ['HEAD'])

    def test_restore_readback_hashes_the_object_without_temporary_disk(self):
        artifact = self.destination('artifact')
        manifest = MemoryBucket({'ab/cdef': b'abc'}).copy_out(artifact)
        remote = FakeS3Transport('tenant-dst')
        target = S3BucketSource.from_credentials(self._credentials('tenant-dst'), transport=remote)

        with patch.object(tempfile, 'TemporaryDirectory', side_effect=AssertionError('readback must not stage a file')):
            self.assertEqual(bucket.populate(artifact, target, manifest.index_sha256), 1)
        self.assertEqual(remote.objects, {'ab/cdef': b'abc'})

    def test_restore_readback_stops_when_get_exceeds_the_reported_size(self):
        artifact = self.destination('artifact')
        manifest = MemoryBucket({'ab/cdef': b'abc'}).copy_out(artifact)
        remote = FakeS3Transport('tenant-dst')
        reads = []

        class Response(io.BytesIO):
            status = 200
            headers = {}

            def read(self, size=-1):
                reads.append(size)
                return super().read(size)

        def transport(request):
            if request.method != 'GET':
                return remote(request)
            with patch.object(s3_client.urllib.request, 'urlopen', return_value=Response(b'abcd')):
                return s3_client.urlopen_transport(request)

        target = S3BucketSource.from_credentials(self._credentials('tenant-dst'), transport=transport)
        with self.assertRaisesRegex(BackupError, 'size'):
            bucket.populate(artifact, target, manifest.index_sha256)
        self.assertEqual(reads, [3, 1])

    def test_copy_out_and_populate_round_trip_including_empty_object(self):
        initial = {'ab/cdef': b'invoice-pdf-bytes', '00/empty': b''}
        src_transport = FakeS3Transport('tenant-src', initial)
        dst_transport = FakeS3Transport('tenant-dst')
        src = S3BucketSource.from_credentials(self._credentials('tenant-src'), transport=src_transport)
        dst = S3BucketSource.from_credentials(self._credentials('tenant-dst'), transport=dst_transport)

        copied_dir = self.destination('artifact')
        manifest = bucket.copy_out(src, references(initial), copied_dir)
        self.assertEqual(manifest.object_count, 2)
        self.assertEqual(manifest.object_bytes, len(b'invoice-pdf-bytes'))

        # An object the dump references and the bucket no longer holds is counted, not copied.
        with self.assertRaises(ReferencedObjectsError) as short:
            bucket.copy_out(src, references({**initial, 'zz/collected': b'gone'}), self.destination('short'))
        self.assertEqual((short.exception.missing, short.exception.altered), (1, 0))
        self.assertEqual(src.reference_key('tenant_s3://ab/cdef'), 'ab/cdef')

        bucket.populate(copied_dir, dst, manifest.index_sha256)
        self.assertEqual(dst_transport.objects, initial)
        # Re-populating into the same non-empty bucket refuses overwrite (If-None-Match: *).
        with self.assertRaises(BackupError) as refused:
            bucket.populate(copied_dir, dst, manifest.index_sha256)
        self.assertNotIn(SECRET, str(refused.exception))

        # Non-empty multipart overwrite is also refused (412 + abort) directly via S3BucketSource.put_file.
        payload = self.root / 'nonempty'
        payload.write_bytes(b'second-bytes')
        with self.assertRaises(StorageError):
            dst.put_file('ab/cdef', payload)
        self.assertEqual(dst_transport.objects['ab/cdef'], b'invoice-pdf-bytes')

        # Symlink sources and traversal/control-char keys are refused before any HTTP call.
        link = self.root / 'link'
        link.symlink_to(payload)
        calls = []
        guard_src = S3BucketSource.from_credentials(
            self._credentials('tenant-dst'),
            transport=lambda req: (calls.append(req), (500, {}, b''))[1],
        )
        with self.assertRaises(BackupError):
            guard_src.put_file('ab/new', link)
        for bad_key in ('../escape', 'ab/bad\nkey'):
            with self.assertRaises(BackupError):
                guard_src.put_file(bad_key, payload)
            with self.assertRaises(BackupError):
                guard_src.readback_sha256(bad_key, 3)
        self.assertEqual(calls, [])

    def test_restore_verified_populates_target_bucket_and_checks_attachments(self):
        import json as _json

        initial = {'ab/cdef': b'attachment-one'}
        src_transport = FakeS3Transport('tenant-src', initial)
        dst_transport = FakeS3Transport('tenant-dst')
        src = S3BucketSource.from_credentials(self._credentials('tenant-src'), transport=src_transport)
        dst = S3BucketSource.from_credentials(self._credentials('tenant-dst'), transport=dst_transport)

        artifact_dir = self.destination('verified-artifact')
        dump_path = artifact_dir / DATABASE_MEMBER
        dump_path.write_bytes(b'PGDMP-fake')
        copied = bucket.copy_out(src, references(initial), artifact_dir)
        (artifact_dir / MANIFEST_NAME).write_text(_json.dumps({
            'db_name': 'liwan_tenant_a',
            'consistency': 'SNAPSHOT',
            'database_sha256': hashlib.sha256(b'PGDMP-fake').hexdigest(),
            **copied.payload(),
        }), encoding='utf-8')

        fake_bin = self.root / 'fake-bin'
        fake_bin.write_text('#!/bin/sh\nexit 0\n', encoding='utf-8')
        fake_bin.chmod(0o755)

        def fake_runner(argv, **kwargs):
            cmd = ' '.join(argv)
            if 'ir_module_module' in cmd and 'installed' in cmd:
                return SimpleNamespace(returncode=0, stdout='liwan_core\nliwan_platform\n', stderr='')
            if 'ir_module_module' in cmd or verify.SQL_POWERFUL_ROLES in argv:
                return SimpleNamespace(returncode=0, stdout='0\n', stderr='')
            if 'ir_attachment' in cmd:
                return SimpleNamespace(returncode=0, stdout='tenant_s3://ab/cdef\n', stderr='')
            return SimpleNamespace(returncode=0, stdout='', stderr='')

        tools = verify.RestoreTools(pg_restore=fake_bin, psql=fake_bin, runner=fake_runner)
        pg = verify.PostgresConnection(user='odoo')

        with self.assertRaises(BackupError):
            verify.restore_verified(artifact=artifact_dir, target_db='liwan_scratch_bad', tools=tools, pg=pg)
        with self.assertRaises(BackupError):
            verify.restore_verified(
                artifact=artifact_dir,
                target_db='liwan_scratch_both',
                target_filestore=self.root / 'liwan_scratch_both',
                target_bucket=dst,
                tools=tools,
                pg=pg,
            )

        with patch.object(verify, 'expected_modules', return_value=['liwan_core', 'liwan_platform']):
            result = verify.restore_verified(
                artifact=artifact_dir,
                target_db='liwan_scratch_oci_ok',
                target_bucket=dst,
                tools=tools,
                pg=pg,
            )
        self.assertTrue(result['restore_verified'], result)
        self.assertEqual(result['checks']['missing_attachment_files'], [])
        self.assertEqual(dst_transport.objects, initial)

        # Missing attachment referenced in DB marks restore_verified False.
        dst2 = S3BucketSource.from_credentials(self._credentials('tenant-dst2'), transport=FakeS3Transport('tenant-dst2'))

        def missing_runner(argv, **kwargs):
            if 'ir_attachment' in ' '.join(argv):
                return SimpleNamespace(returncode=0, stdout='tenant_s3://ab/cdef\ntenant_s3://zz/missing\n', stderr='')
            return fake_runner(argv, **kwargs)

        tools_missing = verify.RestoreTools(pg_restore=fake_bin, psql=fake_bin, runner=missing_runner)
        with patch.object(verify, 'expected_modules', return_value=['liwan_core', 'liwan_platform']):
            bad_result = verify.restore_verified(
                artifact=artifact_dir,
                target_db='liwan_scratch_oci_missing',
                target_bucket=dst2,
                tools=tools_missing,
                pg=pg,
            )
        self.assertFalse(bad_result['restore_verified'])
        self.assertEqual(bad_result['checks']['missing_attachment_files'], ['tenant_s3://zz/missing'])


if __name__ == '__main__':
    unittest.main()
