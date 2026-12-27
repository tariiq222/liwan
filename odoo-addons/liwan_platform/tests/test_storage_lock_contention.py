# Part of Odoo. See LICENSE file for full copyright and licensing details.
import logging
import re
import statistics
import threading
import time

from psycopg2.errors import SerializationFailure

from odoo import SUPERUSER_ID, api
from odoo.tests import TransactionCase, tagged
from odoo.tools import mute_logger

_logger = logging.getLogger(__name__)

UPLOADS = 8
CONTENT_SECONDS = 0.5
SIZE = 1000
WAIT_SECONDS = 60
LOCK_LOGGER = 'odoo.addons.liwan_platform.models.tenant_profile'
LOCK_LINE = re.compile(r'tenant profile lock: .* wait_ms=([\d.]+) hold_ms=([\d.]+|None)')


@tagged('post_install', '-at_install', 'liwan')
class TestStorageLockContention(TransactionCase):
    """Concurrent uploads, each on its own committed connection, with a slow content write.

    A refused upload is rolled back and run again, as ``odoo.service.model.retrying`` does for a request; unlike a
    request it has no backoff and no limit of attempts, so every upload lands and the total can be checked.
    """

    def setUp(self):
        super().setUp()
        if not self.env.cr.dbname.startswith('liwan_scratch_'):
            self.fail('Committed concurrency fixtures require a liwan_scratch_ database.')
        self.cursors = []
        self.created = []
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
            cursor.commit()

    def _used(self):
        with self.registry.cursor() as cursor:
            env = api.Environment(cursor, SUPERUSER_ID, {})
            return env['liwan.entitlement.service']._liwan_profile().storage_used_bytes

    def test_concurrent_uploads_queue_behind_the_content_write(self):
        attachment_class = type(self.env['ir.attachment'])
        file_write = attachment_class._file_write

        def slow_file_write(model, bin_value, checksum):
            time.sleep(CONTENT_SECONDS)
            return file_write(model, bin_value, checksum)

        self.patch(attachment_class, '_file_write', slow_file_write)
        used = self._used()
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
        with self.assertLogs(LOCK_LOGGER, 'DEBUG') as logs, mute_logger('odoo.sql_db'):
            started = time.monotonic()
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(WAIT_SECONDS)
                self.assertFalse(thread.is_alive(), 'an upload never returned')
            wall = time.monotonic() - started
        self.assertEqual(errors, [])

        waits = {thread.name: 0.0 for thread in threads}
        holds = []
        for record in logs.records:
            if match := LOCK_LINE.match(record.getMessage()):
                waits[record.threadName] += float(match[1])
                if match[2] != 'None':
                    holds.append(float(match[2]))
        ordered = sorted(waits.values())
        _logger.info(
            'storage lock contention: threads=%d sleep_s=%.1f wall_s=%.2f wait_ms min=%.0f median=%.0f max=%.0f '
            'serialization_failures=%d hold_ms min=%.0f max=%.0f per_thread_wait_ms=%s per_thread_failures=%s',
            UPLOADS, CONTENT_SECONDS, wall, ordered[0], statistics.median(ordered), ordered[-1],
            sum(failures), min(holds), max(holds), [round(wait) for wait in waits.values()], failures,
        )
        # Today the uploads do not overlap: the row stays locked across each content write.
        self.assertGreaterEqual(wall, UPLOADS * CONTENT_SECONDS)
        self.assertGreater(sum(failures), 0)
        self.assertEqual(self._used(), used + UPLOADS * SIZE)
