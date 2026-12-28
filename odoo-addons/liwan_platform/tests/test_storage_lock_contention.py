# Part of Odoo. See LICENSE file for full copyright and licensing details.
import threading
import time

from psycopg2.errors import SerializationFailure

from odoo import SUPERUSER_ID, api
from odoo.tests import TransactionCase, tagged
from odoo.tools import mute_logger

from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

UPLOADS = 8
CONTENT_SECONDS = 0.5
SIZE = 1000
MIB = 1048576
WAIT_SECONDS = 60
# Serial uploads need UPLOADS * CONTENT_SECONDS = 4 s, so under 2 s still proves overlap, with room for a loaded runner.
OVERLAP_SECONDS = 2.0


@tagged('post_install', '-at_install', 'liwan')
class TestStorageLockContention(TransactionCase):
    """Concurrent uploads, each on its own committed connection, with a slow content write.

    An upload that fails to serialize would be rolled back and run again, as ``odoo.service.model.retrying`` does for a
    request; it has no backoff and no limit of attempts here, so every upload lands and the failures are counted.
    """

    def setUp(self):
        super().setUp()
        if not self.env.cr.dbname.startswith('liwan_scratch_'):
            self.fail('Committed concurrency fixtures require a liwan_scratch_ database.')
        self.cursors = []
        self.created = []
        self.limit = self.env.ref('liwan_platform.tenant_profile').features.get('storage.limit_mb')
        # Cleanups run last in, first out: the open cursors release their locks before the attachments go.
        self.addCleanup(self._remove_attachments)
        self.addCleanup(self._close_cursors)

    def _close_cursors(self):
        for cursor in self.cursors:
            cursor.rollback()
            cursor.close()

    def _remove_attachments(self):
        with self.registry.cursor() as cursor:
            env = api.Environment(cursor, SUPERUSER_ID, {})
            env['ir.attachment'].browse(self.created).exists().unlink()
        self._set_limit(self.limit)

    def _set_limit(self, limit_mb):
        with self.registry.cursor() as cursor:
            env = api.Environment(cursor, SUPERUSER_ID, {OPERATOR_CONTEXT: True})
            profile = env.ref('liwan_platform.tenant_profile')
            profile.write({'features': {**profile.features, 'storage.limit_mb': limit_mb}})

    def _used(self):
        with self.registry.cursor() as cursor:
            env = api.Environment(cursor, SUPERUSER_ID, {})
            return env['liwan.entitlement.service']._liwan_storage_used()

    def test_concurrent_uploads_do_not_wait_for_each_others_content(self):
        attachment_class = type(self.env['ir.attachment'])
        file_write = attachment_class._file_write

        def slow_file_write(model, bin_value, checksum):
            time.sleep(CONTENT_SECONDS)
            return file_write(model, bin_value, checksum)

        self.patch(attachment_class, '_file_write', slow_file_write)
        used = self._used()
        # A limit makes every upload check the usage of the others and reserve its bytes.
        self._set_limit(used // MIB + 100)
        # Environments are built here: a new cursor's first one takes the registry lock, which the test runner holds.
        environments = []
        for _index in range(UPLOADS):
            cursor = self.registry.cursor()
            self.cursors.append(cursor)
            cursor.execute("SET LOCAL lock_timeout = '%ds'" % WAIT_SECONDS)  # the snapshot starts here
            environments.append(api.Environment(cursor, SUPERUSER_ID, {}))
        barrier = threading.Barrier(UPLOADS)
        failures = [0] * UPLOADS
        errors = []

        def upload(index, env):
            try:
                barrier.wait(WAIT_SECONDS)
                while True:
                    try:
                        attachment = env['ir.attachment'].create({
                            'name': f'contention{index}.txt', 'mimetype': 'text/plain',
                            'raw': str(index).encode() * SIZE,
                        })
                        attachment_id = attachment.id
                        env.cr.commit()
                        self.created.append(attachment_id)
                        return
                    except SerializationFailure:
                        failures[index] += 1
                        env.cr.rollback()
                        env.clear()
            except Exception as error:  # noqa: BLE001 - handed to the asserting thread
                errors.append(error)

        threads = [
            threading.Thread(target=upload, args=(index, env), name=f'upload-{index}')
            for index, env in enumerate(environments)
        ]
        with mute_logger('odoo.sql_db'):
            started = time.monotonic()
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(WAIT_SECONDS)
                self.assertFalse(thread.is_alive(), 'an upload never returned')
            wall = time.monotonic() - started
        self.assertEqual(errors, [])

        # The uploads overlap: together they take far less than one content write after another.
        self.assertLess(wall, OVERLAP_SECONDS)
        self.assertEqual(sum(failures), 0)
        self.assertEqual(self._used(), used + UPLOADS * SIZE)
