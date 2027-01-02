# Part of Odoo. See LICENSE file for full copyright and licensing details.
from contextlib import closing, contextmanager, suppress
from datetime import timedelta
from io import BytesIO
from unittest.mock import patch

import psycopg2
from PIL import Image

from odoo import SUPERUSER_ID, api
from odoo.tests import TransactionCase, tagged
from odoo.tools import SQL

from odoo.addons.base.models.assetsbundle import AssetsBundle
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_platform.models.entitlement_service import (
    INBOUND_MEDIA_CONTEXT,
    INBOUND_MEDIA_TOKEN,
    OPERATOR_CONTEXT,
)

MIB = 1048576
# A wait on another cursor's lock would never end in one thread: fail instead.
LOCK_TIMEOUT = '5s'


@tagged('post_install', '-at_install', 'liwan')
class TestStorageCounter(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tenant_profile = cls.env.ref('liwan_platform.tenant_profile')
        cls.service = cls.env['liwan.entitlement.service'].sudo()
        cls.Attachment = cls.env['ir.attachment']
        cls.service._liwan_recount_storage()

    def _used(self):
        return self.service._liwan_storage_used()

    def _limit_above_usage(self, headroom_mib=1000):
        used = self.service._liwan_count_storage_bytes()
        self._set_limit(-(-used // MIB) + headroom_mib)

    def _set_limit(self, limit_mb):
        self.tenant_profile.sudo().with_context(**{OPERATOR_CONTEXT: True}).write({
            'features': {**self.tenant_profile.features, 'storage.limit_mb': limit_mb},
        })

    def _statements(self, action):
        self.env.flush_all()
        before = self.cr.sql_log_count
        action()
        self.env.flush_all()
        return self.cr.sql_log_count - before

    def _bulk(self, count):
        self.Attachment.create([{'name': f'bulk{index}.txt', 'raw': b'x', 'mimetype': 'text/plain'} for index in range(count)])

    def test_unlink_and_create_cost_does_not_grow_with_attachments(self):
        self._limit_above_usage()
        self._bulk(10)
        small = self.Attachment.create({'name': 'probe.txt', 'raw': b'abc', 'mimetype': 'text/plain'})
        small_create = self._statements(lambda: self.Attachment.create({'name': 'c.txt', 'raw': b'abc', 'mimetype': 'text/plain'}))
        small_unlink = self._statements(small.unlink)
        self._bulk(300)
        large = self.Attachment.create({'name': 'probe.txt', 'raw': b'abc', 'mimetype': 'text/plain'})
        large_create = self._statements(lambda: self.Attachment.create({'name': 'c.txt', 'raw': b'abc', 'mimetype': 'text/plain'}))
        large_unlink = self._statements(large.unlink)
        self.assertEqual(large_create, small_create)
        self.assertEqual(large_unlink, small_unlink)

    def test_total_follows_every_attachment_change(self):
        def assert_exact():
            self.assertEqual(self._used(), self.service._liwan_count_storage_bytes())

        record = self.Attachment.create({'name': 'a.txt', 'raw': b'x' * 100, 'mimetype': 'text/plain'})
        assert_exact()
        record.write({'raw': b'x' * 5000})
        assert_exact()
        record.write({'raw': b'x' * 40})
        assert_exact()
        record.write({'type': 'url', 'raw': False, 'url': 'https://example.test/a'})
        assert_exact()
        record.write({'type': 'binary', 'raw': b'y' * 70})
        assert_exact()
        record.unlink()
        assert_exact()

    def test_total_follows_a_multi_record_write_and_a_copy(self):
        first, second = self.Attachment.create([
            {'name': 'a.txt', 'raw': b'x' * 100, 'mimetype': 'text/plain'},
            {'name': 'b.txt', 'raw': b'y' * 300, 'mimetype': 'text/plain'},
        ])
        (first | second).write({'raw': b'z' * 50})
        self.assertEqual(self._used(), self.service._liwan_count_storage_bytes())
        first.copy()
        self.assertEqual(self._used(), self.service._liwan_count_storage_bytes())
        (first | second).write({'raw': b'z' * 5000})
        self.assertEqual(self._used(), self.service._liwan_count_storage_bytes())

    def test_a_shrunk_image_is_counted_at_its_stored_size(self):
        image = Image.linear_gradient('L').resize((4000, 3000)).convert('RGB')
        buffer = BytesIO()
        image.save(buffer, format='JPEG', quality=95)
        content = buffer.getvalue()
        self._limit_above_usage()
        record = self.Attachment.create({'name': 'big.jpg', 'raw': content, 'mimetype': 'image/jpeg', 'res_model': 'res.partner'})
        self.assertNotEqual(record.file_size, len(content))
        self.assertEqual(self._used(), self.service._liwan_count_storage_bytes())
        record.write({'raw': content})
        self.assertEqual(self._used(), self.service._liwan_count_storage_bytes())

    def test_the_over_limit_flag_index_serves_the_orm_predicate(self):
        attachments = self.Attachment.sudo()
        query = attachments._search([('liwan_over_storage_limit', '=', True)], limit=1)
        self.env.flush_all()
        self.cr.execute('SET LOCAL enable_seqscan = off')
        self.cr.execute(SQL('EXPLAIN %s', query.select('ir_attachment.id')))
        plan = '\n'.join(row[0] for row in self.cr.fetchall())
        self.assertIn('liwan_over_storage_limit_idx', plan)

    def test_recount_repairs_drift(self):
        self.Attachment.create({'name': 'a.txt', 'raw': b'x' * 100, 'mimetype': 'text/plain'})
        exact = self.service._liwan_count_storage_bytes()
        self.service._liwan_record_storage(-30)
        self.assertEqual(self.service._liwan_recount_storage(), (exact - 30, exact))
        self.assertEqual(self._used(), exact)
        self.assertEqual(self.service._liwan_recount_storage(), (exact, exact))

    def test_a_savepoint_rollback_takes_its_changes_back(self):
        kept = self.Attachment.create({'name': 'kept.txt', 'raw': b'x' * 4000, 'mimetype': 'text/plain'})
        used = self._used()
        for change in (
            lambda: self.Attachment.create({'name': 'gone.txt', 'raw': b'y' * 700, 'mimetype': 'text/plain'}),
            lambda: kept.write({'raw': b'z' * 10}),
            kept.unlink,
        ):
            with closing(self.cr.savepoint()):
                change()
                self.assertNotEqual(self._used(), used)
            self.assertEqual(self._used(), used)
        self.assertEqual(used, self.service._liwan_count_storage_bytes())

    @contextmanager
    def _assert_no_profile_lock(self):
        self.env.flush_all()
        revision = self.tenant_profile.quota_revision
        with patch.object(type(self.tenant_profile), '_liwan_lock', autospec=True) as lock:
            yield
            self.env.flush_all()
        lock.assert_not_called()
        self.assertEqual(self.tenant_profile.quota_revision, revision)

    def _change_an_attachment(self):
        record = self.Attachment.create({'name': 'a.txt', 'raw': b'x' * 100, 'mimetype': 'text/plain'})
        record.write({'raw': b'x' * 5000})
        record.write({'raw': b'x' * 40})
        record.write({'mimetype': 'text/csv'})
        record.unlink()

    def test_attachment_changes_under_the_limit_never_lock_the_tenant_profile(self):
        self._limit_above_usage()
        with self._assert_no_profile_lock():
            self._change_an_attachment()

    def test_attachment_changes_without_a_limit_never_lock_the_tenant_profile(self):
        self._set_limit(None)
        with self._assert_no_profile_lock():
            self._change_an_attachment()

    def test_attachment_changes_over_the_limit_never_lock_the_tenant_profile(self):
        record = self.Attachment.create({'name': 'a.txt', 'raw': b'x' * (2 * MIB), 'mimetype': 'text/plain'})
        self._set_limit(1)
        with self._assert_no_profile_lock():
            with self.assertRaises(LiwanAccessRule):
                self.Attachment.create({'name': 'b.txt', 'raw': b'y', 'mimetype': 'text/plain'})
            with self.assertRaises(LiwanAccessRule):
                record.write({'raw': b'x' * (3 * MIB)})
            record.write({'raw': b'x' * MIB})
            record.unlink()

    def test_a_total_that_is_too_high_flags_no_file_under_a_new_limit(self):
        record = self.Attachment.create({'name': 'a.txt', 'raw': b'x' * 100, 'mimetype': 'text/plain'})
        exact = self.service._liwan_count_storage_bytes()
        self.service._liwan_record_storage(5 * MIB)
        self.tenant_profile.sudo().with_context(**{OPERATOR_CONTEXT: True}).write({
            'features': {**self.tenant_profile.features, 'storage.limit_mb': -(-exact // MIB) + 1},
        })
        self.assertFalse(record.liwan_over_storage_limit)
        self.assertEqual(self.service._liwan_over_limit_storage_bytes(), 0)

    def test_a_shared_connection_checks_the_limit_and_reserves_nothing(self):
        self._limit_above_usage(headroom_mib=1)
        with self.enter_registry_test_mode():
            self.Attachment.create({'name': 'fits.txt', 'raw': b'x' * 100, 'mimetype': 'text/plain'})
            with self.assertRaises(LiwanAccessRule):
                self.Attachment.create({'name': 'over.txt', 'raw': b'x' * (3 * MIB), 'mimetype': 'text/plain'})
        self.cr.execute('SELECT count(*) FROM liwan_storage_reservation WHERE owner_xid = pg_current_xact_id()::text::bigint')
        self.assertEqual(self.cr.fetchone(), (0,))
        self.assertEqual(self._used(), self.service._liwan_count_storage_bytes())

    def test_over_limit_attachments_still_trigger_the_full_plan(self):
        record = self.Attachment.create({'name': 'a.txt', 'raw': b'x' * (2 * MIB), 'mimetype': 'text/plain'})
        self._limit_above_usage(headroom_mib=0)
        self.assertFalse(record.liwan_over_storage_limit)
        self.tenant_profile.sudo().with_context(**{OPERATOR_CONTEXT: True}).write({
            'features': {**self.tenant_profile.features, 'storage.limit_mb': 1},
        })
        self.assertTrue(record.liwan_over_storage_limit)
        self.assertGreater(self.service._liwan_over_limit_storage_bytes(), 0)
        self._limit_above_usage()
        self.assertFalse(record.liwan_over_storage_limit)
        self.assertEqual(self.service._liwan_over_limit_storage_bytes(), 0)

    def test_over_the_limit_files_stay_readable_uploads_stay_refused_and_deleting_reopens_uploads(self):
        big = self.Attachment.create({'name': 'big.txt', 'raw': b'x' * (2 * MIB), 'mimetype': 'text/plain'})
        self.tenant_profile.sudo().with_context(**{OPERATOR_CONTEXT: True}).write({
            'features': {**self.tenant_profile.features, 'storage.limit_mb': 1},
        })
        self.assertTrue(big.liwan_over_storage_limit)
        self.assertEqual(len(big.raw), 2 * MIB)
        with self.assertRaises(LiwanAccessRule) as caught:
            self.Attachment.create({'name': 'new.txt', 'raw': b'y', 'mimetype': 'text/plain'})
        self.assertEqual(caught.exception.code, 'feature_not_included')
        big.write({'raw': b'z' * 10})
        self._limit_above_usage()
        big.unlink()
        self.Attachment.create({'name': 'new.txt', 'raw': b'y', 'mimetype': 'text/plain'})

    def _inbound_upload(self, size, token=INBOUND_MEDIA_TOKEN):
        attachments = self.Attachment.with_context(**{INBOUND_MEDIA_CONTEXT: token})
        return attachments.create({'name': 'inbound.txt', 'raw': b'x' * size, 'mimetype': 'text/plain'})

    def _set_read_only(self, state):
        values = {
            'payment_suspended': {'status': 'suspended', 'suspension_reason': 'non_payment'},
            'expired': {'valid_until': self.service._liwan_utc_today() - timedelta(days=1)},
        }[state]
        self.tenant_profile.sudo().with_context(**{OPERATOR_CONTEXT: True}).write(values)
        self.assertEqual(self.service._liwan_effective_state(), state)

    def _assert_upload_refused(self, code, create):
        with self.assertRaises(LiwanAccessRule) as caught:
            create()
        self.assertEqual(caught.exception.code, code)

    def test_an_inbound_file_is_stored_and_counted_above_the_limit(self):
        self.Attachment.create({'name': 'a.txt', 'raw': b'x' * (2 * MIB), 'mimetype': 'text/plain'})
        self._set_limit(1)
        used = self._used()
        record = self._inbound_upload(1000)
        self.assertEqual(self._used(), used + 1000)
        self.assertEqual(self._used(), self.service._liwan_count_storage_bytes())
        # The claim leaves the flag to the daily settle: the file is counted and readable before and after it.
        self.assertFalse(record.liwan_over_storage_limit)
        self.assertGreater(self.service._liwan_over_limit_storage_bytes(), 0)
        self.service._liwan_settle_storage()
        self.assertTrue(record.liwan_over_storage_limit)
        self.assertEqual(len(record.raw), 1000)

    def test_an_inbound_file_is_stored_in_a_read_only_tenant(self):
        self._limit_above_usage()
        for state in ('payment_suspended', 'expired'):
            with self.subTest(state=state), closing(self.cr.savepoint()):
                self._set_read_only(state)
                used = self._used()
                self._inbound_upload(1000)
                self.assertEqual(self._used(), used + 1000)
            self.env.invalidate_all()

    def test_a_staff_upload_stays_refused_above_the_limit_and_in_a_read_only_tenant(self):
        values = {'name': 'staff.txt', 'raw': b'y', 'mimetype': 'text/plain'}
        self.Attachment.create({'name': 'a.txt', 'raw': b'x' * (2 * MIB), 'mimetype': 'text/plain'})
        self._set_limit(1)
        self._assert_upload_refused('feature_not_included', lambda: self.Attachment.create(values))
        self._limit_above_usage()
        for state in ('payment_suspended', 'expired'):
            with self.subTest(state=state), closing(self.cr.savepoint()):
                self._set_read_only(state)
                self._assert_upload_refused('tenant_read_only', lambda: self.Attachment.create(values))
            self.env.invalidate_all()

    def test_a_string_in_the_inbound_media_context_exempts_nothing(self):
        self.Attachment.create({'name': 'a.txt', 'raw': b'x' * (2 * MIB), 'mimetype': 'text/plain'})
        self._set_limit(1)
        self._assert_upload_refused('feature_not_included', lambda: self._inbound_upload(1, token='1'))

    def test_an_inbound_claim_calls_the_limit_warning_only_in_an_active_tenant(self):
        self.Attachment.create({'name': 'a.txt', 'raw': b'x' * (2 * MIB), 'mimetype': 'text/plain'})
        self._set_limit(1)
        used = self._used()
        with patch.object(type(self.service), '_liwan_storage_claimed', autospec=True) as claimed:
            self._inbound_upload(1000)
            claimed.assert_called_once()
            self.assertEqual(claimed.call_args.args[1:], (used, used + 1000, MIB))
            claimed.reset_mock()
            # The warning writes rows as its recipients, which a suspended tenant refuses.
            self._set_read_only('payment_suspended')
            self._inbound_upload(1000)
            claimed.assert_not_called()


@tagged('post_install', '-at_install', 'liwan')
class TestStorageCounterConcurrency(TransactionCase):
    """Committed claims on connections of their own; every test leaves the total equal to the attachment table."""

    def setUp(self):
        super().setUp()
        if not self.env.cr.dbname.startswith('liwan_scratch_'):
            self.fail('Committed concurrency fixtures require a liwan_scratch_ database.')
        self.limit = self.env.ref('liwan_platform.tenant_profile').features.get('storage.limit_mb')
        self.created = []
        # Cleanups run last in, first out: the cursors close before the attachments go and the total is recounted.
        self.addCleanup(self._restore)
        self._recount()
        self.used = self._committed(lambda env: env['liwan.entitlement.service']._liwan_storage_used())

    def _committed(self, call):
        with self.registry.cursor() as cursor:
            return call(api.Environment(cursor, SUPERUSER_ID, {}))

    def _recount(self):
        self._committed(lambda env: env['liwan.entitlement.service']._liwan_recount_and_settle_storage())

    def _restore(self):
        self._committed(lambda env: env['ir.attachment'].browse(self.created).exists().unlink())
        self._set_limit(self.limit)
        self._recount()

    def _set_limit(self, limit_mb):
        def write(env):
            profile = env.ref('liwan_platform.tenant_profile').with_context(**{OPERATOR_CONTEXT: True})
            profile.write({'features': {**profile.features, 'storage.limit_mb': limit_mb}})
        self._committed(write)

    def _open(self):
        """An environment on a connection of its own whose snapshot starts now."""
        cursor = self.registry.cursor()
        self.addCleanup(cursor.close)
        # For the session, not the transaction: the tests reuse the cursor after a commit. The pool resets it on reuse.
        cursor.execute('SELECT set_config(%s, %s, false)', ['lock_timeout', LOCK_TIMEOUT])
        cursor.commit()
        env = api.Environment(cursor, SUPERUSER_ID, {})
        env['ir.attachment'].search_count([], limit=1)
        return env

    def _upload(self, env, size, name='upload.txt'):
        attachment = env['ir.attachment'].create({'name': name, 'raw': b'x' * size, 'mimetype': 'text/plain'})
        self.created.append(attachment.id)
        return attachment

    def _assert_refused(self, env, size):
        with self.assertRaises(LiwanAccessRule) as caught:
            self._upload(env, size)
        self.assertEqual((caught.exception.status, caught.exception.code), (403, 'feature_not_included'))
        env.cr.rollback()

    def _assert_total(self, expected):
        """The committed total is ``expected`` and matches the attachment table."""
        self.assertEqual(self._committed(lambda env: (
            env['liwan.entitlement.service']._liwan_storage_used(), env['liwan.entitlement.service']._liwan_count_storage_bytes(),
        )), (expected, expected))

    def _limit_for_one(self):
        """Set a limit that takes one upload of the returned size and not two."""
        limit_mb = -(-self.used // MIB) + 2
        self._set_limit(limit_mb)
        return (limit_mb * MIB - self.used) // 2 + 1

    def test_two_uploads_that_fit_alone_do_not_fit_together(self):
        size = self._limit_for_one()
        first, second = self._open(), self._open()
        self._upload(first, size)
        self._assert_refused(second, size)
        second['ir.attachment'].search_count([], limit=1)  # a snapshot older than the commit below
        first.cr.commit()
        self._assert_refused(second, size)
        self._assert_total(self.used + size)

    def test_the_limit_is_exact_to_the_byte(self):
        limit_mb = -(-self.used // MIB) + 1
        self._set_limit(limit_mb)
        room = limit_mb * MIB - self.used
        first, second = self._open(), self._open()
        self._upload(first, room - 10)
        self._assert_refused(second, 11)
        self._upload(second, 10)
        first.cr.commit()
        second.cr.commit()
        self._assert_total(limit_mb * MIB)

    def test_a_rolled_back_upload_frees_its_bytes(self):
        size = self._limit_for_one()
        first, second = self._open(), self._open()
        self._upload(first, size)
        self._assert_refused(second, size)
        first.cr.rollback()
        self._upload(second, size)
        second.cr.commit()
        self._assert_total(self.used + size)

    def test_a_killed_upload_frees_its_bytes(self):
        size = self._limit_for_one()
        killed, second = self.registry.cursor(), self._open()
        self._upload(api.Environment(killed, SUPERUSER_ID, {}), size)
        self._assert_refused(second, size)
        second.cr.execute('SELECT pg_terminate_backend(%s, 5000)', [killed.connection.info.backend_pid])
        self.assertEqual(second.cr.fetchone(), (True,))
        with suppress(psycopg2.Error):
            killed.close()
        self._upload(second, size)
        second.cr.commit()
        self._assert_total(self.used + size)
        # The next reservation deleted the dead one.
        second.cr.execute('SELECT count(*) FROM liwan_storage_reservation')
        self.assertEqual(second.cr.fetchone(), (1,))

    def test_a_reservation_from_another_cluster_holds_nothing(self):
        size = self._limit_for_one()
        env = self._open()
        env.cr.execute('INSERT INTO liwan_storage_reservation (owner_xid, bytes) VALUES (%s, %s)', [2 ** 60, size])
        env.cr.commit()
        self._upload(env, size)
        env.cr.commit()
        self._assert_total(self.used + size)

    def test_bytes_freed_by_the_same_transaction_can_be_used_and_come_back_with_a_savepoint(self):
        size = self._limit_for_one()
        env = self._open()
        old = self._upload(env, size)
        env.cr.commit()
        old.unlink()
        self._upload(env, size)
        self._assert_refused(self._open(), size)
        env.cr.commit()
        self._assert_total(self.used + size)

        kept = env['ir.attachment'].browse(self.created).exists()
        with closing(env.cr.savepoint()):
            kept.unlink()
            self._upload(env, size)
        self._upload(env, 10)
        env.cr.commit()
        self._assert_total(self.used + size + 10)

    def test_savepoint_rollbacks_that_commit_leave_the_total_exact(self):
        env = self._open()
        kept = self._upload(env, 4000)
        env.cr.commit()
        with closing(env.cr.savepoint()):
            kept.unlink()
        with closing(env.cr.savepoint()):
            self._upload(env, 700)
        env.cr.commit()
        self._assert_total(self.used + 4000)

    def test_an_upload_and_a_seat_claim_commit_together(self):
        self._set_limit(-(-self.used // MIB) + 1)
        env = self._open()
        self._upload(env, 1000)
        env['liwan.entitlement.service']._liwan_claim_users(1)
        self._upload(env, 500)
        env.cr.commit()
        self._assert_total(self.used + 1500)

    def test_an_upload_does_not_wait_for_a_held_profile_row(self):
        self._set_limit(-(-self.used // MIB) + 1)
        holder, env = self._open(), self._open()
        holder['liwan.entitlement.service']._liwan_profile()._liwan_lock()
        env.cr.execute("SET LOCAL lock_timeout = '2s'")
        self._upload(env, 1000)
        self._upload(holder, 500)
        env.cr.commit()
        holder.cr.commit()
        self._assert_total(self.used + 1500)

    def test_a_recount_during_an_upload_leaves_the_total_exact(self):
        env = self._open()
        freed = self._upload(env, 3000)
        env.cr.commit()
        self._set_limit(-(-self.used // MIB) + 1)
        self._upload(env, 1000)
        freed.unlink()
        self._recount()
        self._assert_total(self.used + 3000)
        env.cr.commit()
        self._assert_total(self.used + 1000)

    def test_a_total_left_too_high_is_recounted_before_an_upload_is_refused(self):
        size = self._limit_for_one()
        self._committed(lambda env: env['liwan.entitlement.service']._liwan_record_storage(2 * size))
        env = self._open()
        self._upload(env, size)
        env.cr.commit()
        self._assert_total(self.used + size)
        self._assert_refused(env, size)

    def test_a_replaced_asset_is_never_refused_and_is_recounted_after_the_commit(self):
        self._set_limit(0)
        env = self._open()

        def save(content):
            # The bundle version is a hash of its files; a new version replaces the attachment of the old one by SQL.
            self.patch(AssetsBundle, 'get_version', lambda bundle, kind: content[-7:])
            asset = AssetsBundle('liwan.storage.fixture', [], env=env).save_attachment('css', content)
            self.created.append(asset.id)
            return asset

        first = save('body { color: red; } /* long */ aaaaaaa')
        env.cr.commit()
        second = save('body {} bbbbbbb')
        env.cr.commit()
        self.assertFalse(first.exists())
        self._assert_total(self.used + second.file_size)

    def test_the_daily_recount_folds_the_ledger_and_keeps_an_upload_in_flight(self):
        env = self._open()
        self._upload(env, 1000)
        env.cr.commit()
        self._upload(env, 200)
        self._committed(lambda env: env['liwan.entitlement.service']._liwan_record_storage(77))
        self._committed(lambda env: env['liwan.tenant.profile']._liwan_cron_recount_storage())
        with self.registry.cursor() as cursor:
            cursor.execute('SELECT owner_xid, bytes FROM liwan_storage_entry')
            self.assertEqual(cursor.fetchall(), [(0, self.used + 1000)])
        env.cr.commit()
        self._assert_total(self.used + 1200)
