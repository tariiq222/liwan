# Part of Odoo. See LICENSE file for full copyright and licensing details.
import datetime
import hashlib
import importlib.util
import io
import json
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import openpyxl

from odoo import SUPERUSER_ID, Command, fields
from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged
from odoo.tools import mute_logger

from .common import LiwanApiCase, exempt_isolation_route
from .tenant_export_columns import COLUMNS
from .tenant_export_support import assert_columns_pinned
from odoo.addons.liwan_api.controllers import tenant_export as controller_module
from odoo.addons.liwan_api.models import tenant_export as export_module
from odoo.addons.liwan_api.models import tenant_export_archive as archive_module
from odoo.addons.liwan_api.models import tenant_export_pack as pack_module
from odoo.addons.liwan_api.models.tenant_export_hooks import (
    SENSITIVE_NAME,
    model_dataset,
)
from odoo.addons.liwan_api.serializers.tenant_export import dump_export
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

PASSWORD = 'tenant_export_pass_123'
URL = '/api/v1/admin/tenant-export'
HOOKS = 'liwan.tenant.export.hooks'
MIGRATION = Path(__file__).parents[1] / 'migrations' / '19.0.1.11.1' / 'post-expire_tree_exports.py'


class ExportFixture:
    """A tenant root with one branch and an administrator who holds the system administrator role in the root only."""

    @classmethod
    def _fixture(cls):
        cls.tenant_profile = cls.env.ref('liwan_platform.tenant_profile')
        cls.tenant_profile._liwan_initialize_legacy_policy(cls.env['liwan.feature.registry']._liwan_installed_module_ids())
        cls.root = cls.tenant_profile.root_company_id
        cls.branch = cls.env['res.company'].browse(
            cls.tenant_profile.with_context(**{OPERATOR_CONTEXT: True})._liwan_apply_branches(
                'tenant-export', 'test', [{'branch_id': 'export-branch', 'name': 'Export branch'}],
            )[0]['odoo_company_id'],
        )
        cls.access = cls.env['liwan.access.service']
        cls.admin_role = cls.env.ref('liwan_core.role_system_admin')
        cls.admin = cls._user('export_admin', [cls.root.id, cls.branch.id])
        cls.other_admin = cls._user('export_other_admin', [cls.root.id, cls.branch.id])
        cls.employee = new_test_user(
            cls.env, login='export_employee', password=PASSWORD, name='Export employee', groups='liwan_core.group_employee',
        )
        cls.access._liwan_replace_assignments(
            cls.employee, [{'role_id': cls.env.ref('liwan_core.role_employee').id, 'company_id': cls.root.id}],
        )

    @classmethod
    def _user(cls, login, companies):
        """An administrator with the role in the root company only, whatever companies the account belongs to."""
        user = new_test_user(
            cls.env, login=login, password=PASSWORD, name=login, groups='liwan_core.group_employee',
            company_id=cls.root.id, company_ids=[Command.set(companies)],
        )
        cls.access._liwan_replace_assignments(user, [{'role_id': cls.admin_role.id, 'company_id': cls.root.id}])
        return user

    def exports(self, user=None, companies=None):
        env = self.env(user=(user or self.admin).id, context={'allowed_company_ids': companies or [self.root.id]})
        return env['liwan.tenant.export']

    def run_cron(self, times=1):
        for _ in range(times):
            self.env['liwan.tenant.export']._liwan_cron_build()

    def one_step_per_run(self):
        """Every cron run stops after its first step, as if that step had used up the budget of the run."""
        return patch.object(export_module, 'RUN_BUDGET', -1)

    def build(self, user=None, runs=60):
        job = self.exports(user)._liwan_request()
        for _ in range(runs):
            self.run_cron()
            job.invalidate_recordset()
            if job.state not in ('requested', 'running'):
                break
        return job

    def archive(self, job):
        return zipfile.ZipFile(job._liwan_zip())

    def age(self, job, delta):
        """Move the request of ``job`` back in time (the creation time is not writable through the ORM)."""
        self.env.cr.execute('UPDATE liwan_tenant_export SET create_date = create_date - %s WHERE id = %s', [delta, job.id])
        job.invalidate_recordset()

    def reset_cooldown(self):
        self.env['liwan.tenant.export'].search([]).with_user(SUPERUSER_ID).unlink()

    def sample(self, partner, **kwargs):
        """Register a one-dataset hook over ``partner`` so a test controls exactly what is exported."""
        env = self.env

        def datasets(_model):
            return [model_dataset(
                env, 'sample', 'sample_partners', 'Sample partners', 'res.partner', fields=('id', 'name', 'comment'),
                domain=[('id', '=', partner.id)], scope='Only the sample partner.', **kwargs,
            )]

        return patch.object(type(self.env[HOOKS]), '_liwan_export_datasets', datasets)


@tagged('post_install', '-at_install', 'liwan')
class TestTenantExport(ExportFixture, TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._fixture()

    # ---- authorization ----

    def test_the_capability_is_the_system_administrator_only(self):
        permission = self.env.ref('liwan_api.permission_tenant_export')
        self.assertFalse(permission.custom_role_allowed)
        with self.assertRaises(ValidationError):
            self.env['liwan.access.role'].create({'key': 'export_custom', 'name_ar': 'x', 'permission_ids': [Command.link(permission.id)]})
        self.assertTrue(self.access._liwan_has_capability(self.admin, 'tenant.export'))
        self.assertFalse(self.access._liwan_has_capability(self.employee, 'tenant.export'))

    def test_vendor_support_never_holds_the_capability(self):
        support = new_test_user(self.env, login='export_vendor', groups='liwan_core.group_vendor_support')
        self.assertNotIn('tenant.export', self.access._liwan_capability_keys(support))

    def test_an_administrator_without_a_branch_role_exports_in_every_branch_mode(self):
        for mode in ('delegated', 'isolated', 'inherited'):
            with self.subTest(mode=mode):
                self.root.write({'liwan_branch_access_mode': mode})
                self.reset_cooldown()
                job = self.exports()._liwan_request()
                self.assertEqual(job.state, 'requested')

    def test_only_the_root_session_may_export(self):
        with self.assertRaises(LiwanAccessRule) as caught:
            self.exports(companies=[self.branch.id])._liwan_request()
        self.assertEqual((caught.exception.code, caught.exception.status), ('forbidden', 403))
        self.assertFalse(self.env['liwan.tenant.export'].search_count([]))
        with self.assertRaises(LiwanAccessRule):
            self.exports(user=self.employee)._liwan_request()

    # ---- the data ----

    def test_a_dataset_declares_columns_that_exist_and_none_is_sensitive(self):
        datasets = {item['key']: item for item in self.env[HOOKS]._liwan_export_datasets()}
        for key, dataset in datasets.items():
            for column in dataset['header']:
                self.assertFalse(SENSITIVE_NAME.search(column), f'{key} exports {column}')
        self.assertEqual(
            datasets['users']['header'],
            ['id', 'login', 'name', 'email', 'active', 'company_id', 'company_ids', 'lang', 'tz', 'create_date', 'login_date'],
        )
        for name in ('login', 'name', 'email', 'active', 'company_id', 'company_ids', 'lang', 'tz', 'login_date'):
            self.assertIn(name, self.env['res.users']._fields)
        self.assertIn('latest_version', self.env['ir.module.module']._fields)

    def test_the_base_datasets_cover_both_companies_and_the_roles(self):
        job = self.build()
        self.assertEqual(job.state, 'done', job.failure)
        with self.archive(job) as zipped:
            names = set(zipped.namelist())
            self.assertTrue({'base/users.xlsx', 'base/companies.xlsx', 'base/roles.xlsx', 'manifest.json', 'manifest.xlsx'} <= names)
            manifest = json.loads(zipped.read('manifest.json'))
            companies = openpyxl.load_workbook(io.BytesIO(zipped.read('base/companies.xlsx')), read_only=True)['Companies']
            users = openpyxl.load_workbook(io.BytesIO(zipped.read('base/users.xlsx')), read_only=True)['Users']
        rows = {item['key']: item['rows'] for item in manifest['datasets']}
        self.assertGreaterEqual(rows['companies'], 2)
        rows_of = list(companies.iter_rows(values_only=True))
        self.assertIn('Export branch', {row[rows_of[0].index('name')] for row in rows_of[1:]})
        people = list(users.iter_rows(values_only=True))
        self.assertIn('export_admin', {row[people[0].index('login')] for row in people[1:]})
        self.assertEqual(job.counts['rows'], rows)

    def test_role_assignments_of_vendor_support_are_hidden_like_the_users(self):
        support = new_test_user(self.env, login='export_hidden_vendor', groups='liwan_core.group_vendor_support')
        self.env['liwan.access.assignment'].create({'user_id': support.id, 'role_id': self.admin_role.id, 'company_id': support.company_id.id})
        datasets = {item['key']: item for item in self.env[HOOKS]._liwan_export_datasets()}
        rows, _last, _done = datasets['role_assignments']['rows'](0, 10_000)
        header = datasets['role_assignments']['header']
        self.assertNotIn(support.id, [row[header.index('user_id')] for row in rows])
        self.assertIn(self.admin.id, [row[header.index('user_id')] for row in rows])
        self.assertTrue(datasets['role_assignments']['filter']['scope'])

    def test_the_exported_columns_are_pinned(self):
        assert_columns_pinned(self, COLUMNS)

    # ---- the job ----

    def test_the_job_lifecycle_and_one_at_a_time(self):
        job = self.exports()._liwan_request()
        self.assertEqual(job.state, 'requested')
        with self.assertRaises(LiwanAccessRule) as caught:
            self.exports()._liwan_request()
        self.assertEqual((caught.exception.code, caught.exception.status), ('export_in_progress', 409))
        for _ in range(60):
            self.run_cron()
            job.invalidate_recordset()
            if job.state == 'done':
                break
        self.assertEqual(job.state, 'done', job.failure)
        self.assertTrue(job._liwan_path().is_dir())
        self.assertEqual(job.steps_done, job.steps_total)
        self.assertEqual(job.expires_at - job.finished_at, export_module.RETENTION)
        self.assertGreater(job.size_bytes, 0)

    def test_the_cooldown_blocks_a_new_request_for_a_day_and_a_failure_does_not_use_it(self):
        job = self.build()
        self.assertEqual(job.state, 'done')
        with self.assertRaises(LiwanAccessRule) as caught:
            self.exports()._liwan_request()
        self.assertEqual((caught.exception.code, caught.exception.status), ('export_cooldown', 429))
        self.assertIn('next_request_at', caught.exception.details)
        listing = self.exports()._liwan_listing()
        self.assertEqual(listing[2], job.create_date + export_module.COOLDOWN)
        job.with_user(SUPERUSER_ID).write({'state': 'failed', 'failure': 'build_failed'})
        self.assertIsNone(self.exports()._liwan_listing()[2])
        self.assertTrue(self.exports()._liwan_request())

    def test_a_finished_export_replaces_the_previous_archive(self):
        first = self.build()
        first_path = first._liwan_path()
        self.age(first, export_module.COOLDOWN * 2)
        committed = []
        real = type(first)._liwan_checkpoint

        def checkpoint(record):
            committed.append((record.state, first.state, first_path.is_dir()))
            return real(record)

        with patch.object(type(first), '_liwan_checkpoint', checkpoint):
            second = self.build()
        self.assertEqual(second.state, 'done')
        self.assertEqual(committed[-1], ('done', 'expired', True), 'the files outlive the commit of both rows')
        first.invalidate_recordset()
        self.assertEqual((first.state, first.archive_name), ('expired', False))
        self.assertFalse(first_path.exists())
        self.assertTrue(second._liwan_path().is_dir())

    def test_an_archive_above_two_gibibytes_finishes_with_its_exact_size(self):
        size = 2**31 + 5
        with patch.object(type(self.env['liwan.tenant.export']), '_liwan_archive_size', lambda _self: size):
            job = self.build()
        job.invalidate_recordset()
        self.assertEqual((job.state, job.size_bytes), ('done', size))
        self.assertEqual(dump_export(job)['size_bytes'], size)

    def refused_finish(self, runs):
        """Finish one export, then run a second whose final write PostgreSQL refuses ``runs`` times."""
        first = self.build()
        self.age(first, export_module.COOLDOWN * 2)
        second = self.exports()._liwan_request()
        too_large = patch.object(type(second), '_liwan_archive_size', lambda _self: 2**63)
        with too_large, mute_logger('odoo.sql_db', export_module.__name__):
            for attempt in range(1, runs + 1):
                self.run_cron()
                (first + second).invalidate_recordset()
                self.assertEqual(second.attempts, attempt)
        return first, second

    def assert_downloadable(self, job):
        self.assertEqual(job.state, 'done')
        self.assertEqual(self.exports()._liwan_download(job.id), job)
        with self.archive(job) as zipped:
            self.assertIsNone(zipped.testzip())
            self.assertIn('manifest.json', zipped.namelist())
        self.assertTrue(dump_export(job)['downloadable'])

    def test_a_refused_finish_keeps_the_previous_archive_and_the_next_run_succeeds(self):
        first, second = self.refused_finish(1)
        first_path = first._liwan_path()
        self.assertEqual(second.state, 'running')
        self.assert_downloadable(first)
        self.run_cron()
        (first + second).invalidate_recordset()
        self.assertEqual((first.state, second.state, second.attempts), ('expired', 'done', 0))
        self.assertFalse(first_path.exists())
        self.assert_downloadable(second)

    def test_a_finish_that_keeps_being_refused_fails_the_job_and_keeps_the_previous_archive(self):
        first, second = self.refused_finish(export_module.MAX_ATTEMPTS)
        self.assertEqual((second.state, second.failure, second.archive_name), ('failed', 'build_failed', False))
        self.assertFalse(any(second._liwan_dir().glob(f'{second.id}-*')))
        self.assert_downloadable(first)

    def upgrade(self):
        spec = importlib.util.spec_from_file_location('post_expire_tree_exports', MIGRATION)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        migration.migrate(self.env.cr, '19.0.1.11.0')

    def as_tree_only(self, job):
        """Turn a finished export into what an earlier version left: the files in the directory and no zip."""
        path = job._liwan_path()
        with self.archive(job) as zipped:
            zipped.extractall(path)
        job._liwan_zip().unlink()

    def test_the_upgrade_expires_a_finished_export_that_has_no_zip_and_offers_a_new_request(self):
        job = self.build()
        self.as_tree_only(job)
        old = job._liwan_path()
        self.assertTrue(self.exports()._liwan_listing()[2])
        self.upgrade()
        job.invalidate_recordset()
        self.assertEqual((job.state, job.archive_name), ('expired', False))
        self.assertFalse(dump_export(job)['downloadable'])
        self.assertTrue(old.is_dir(), 'the expiry cron deletes it, not the upgrade')
        self.env['liwan.tenant.export']._liwan_cron_expire()
        self.assertFalse(old.exists())
        self.assertIsNone(self.exports()._liwan_listing()[2])
        self.assertEqual(self.build().state, 'done')

    def test_the_upgrade_restarts_a_running_export_cleanly_and_leaves_a_zip(self):
        finished = self.build()
        self.age(finished, export_module.COOLDOWN * 2)
        kept = finished.read(['state', 'archive_name', 'size_bytes', 'progress', 'steps_done', 'finished_at'])
        job = self.exports()._liwan_request()
        with self.one_step_per_run():
            self.run_cron()
        job.invalidate_recordset()
        old = job._liwan_path()
        job.with_user(SUPERUSER_ID).write({'attempts': 2})
        requested_at = job.create_date
        self.upgrade()
        (finished + job).invalidate_recordset()
        self.assertEqual(
            (job.state, job.archive_name, job.progress, job.steps_done, job.steps_total, job.attempts, job.create_date),
            ('requested', False, False, 0, 0, 0, requested_at),
        )
        self.assertEqual(finished.read(list(kept[0])), kept)
        self.env['liwan.tenant.export']._liwan_cron_expire()
        self.assertFalse(old.exists())
        self.assert_downloadable(finished)
        self.run_cron()
        job.invalidate_recordset()
        self.assertEqual(job.state, 'done', job.failure)
        self.assert_downloadable(job)

    def test_the_upgrade_does_not_extend_the_time_limit_of_a_restarted_export(self):
        job = self.exports()._liwan_request()
        with self.one_step_per_run():
            self.run_cron()
        self.age(job, export_module.MAX_AGE * 2)
        self.upgrade()
        self.run_cron()
        job.invalidate_recordset()
        self.assertEqual((job.state, job.failure), ('failed', 'timeout'))

    def triggers(self):
        return self.env['ir.cron.trigger'].search_count([('cron_id', '=', self.env.ref('liwan_api.ir_cron_tenant_export').id)])

    def test_a_run_does_every_step_its_own_budget_allows_and_asks_for_the_next_run_at_once(self):
        job = self.exports()._liwan_request()
        before = self.triggers()
        with self.one_step_per_run():
            self.run_cron()
        self.assertEqual((job.state, self.triggers()), ('running', before + 1))
        # Odoo tells a cron that its 10 seconds are over; that is no reason to stop.
        with patch.object(export_module, 'module', SimpleNamespace(current_test=None)), \
                patch.object(type(self.env['ir.cron']), '_commit_progress', lambda *_args, **_kwargs: 0):
            self.run_cron()
        self.assertEqual((job.state, self.triggers()), ('done', before + 1))

    def test_a_failed_step_waits_for_the_next_interval(self):
        self.exports()._liwan_request()
        before = self.triggers()
        with patch.object(archive_module, 'run_step', side_effect=ValueError), mute_logger(export_module.__name__):
            self.run_cron()
        self.assertEqual(self.triggers(), before)

    def test_a_build_that_takes_several_runs_completes(self):
        job = self.exports()._liwan_request()
        with self.one_step_per_run():
            self.run_cron()
            job.invalidate_recordset()
            self.assertEqual(job.state, 'running')
            self.assertEqual(job.steps_done, 1)
            self.assertLess(job.steps_done, job.steps_total)
            for _ in range(job.steps_total * 2 + 10):
                self.run_cron()
                job.invalidate_recordset()
                if job.state == 'done':
                    break
        self.assertEqual(job.state, 'done', job.failure)
        self.assertEqual(job.steps_done, job.steps_total)

    def test_a_killed_step_resumes_without_duplicating_or_losing_rows_or_files(self):
        parent = self.env['res.partner'].create({'name': 'Export resume owner'})
        for index in range(5):
            self.env['ir.attachment'].create({'name': f'doc{index}.txt', 'raw': f'doc {index}'.encode(), 'res_model': 'res.partner', 'res_id': parent.id})
        with self.sample(parent, attachments=True), patch.object(archive_module, 'CHUNK_ROWS', 1), patch.object(archive_module, 'FILE_RECORDS', 1):
            job = self.exports()._liwan_request()
            real = archive_module._files_step
            calls = []

            def killed_once(root, progress, dataset):
                calls.append(1)
                real(root, progress, dataset)
                if len(calls) == 1:
                    msg = 'killed after the copy, before the progress was kept'
                    raise RuntimeError(msg)

            with patch.object(archive_module, '_files_step', killed_once):
                for _ in range(40):
                    self.run_cron()
                    job.invalidate_recordset()
                    if job.state == 'done':
                        break
        self.assertEqual(job.state, 'done', job.failure)
        with self.archive(job) as zipped:
            files = sorted(name for name in zipped.namelist() if name.startswith('files/sample/'))
            manifest = json.loads(zipped.read('manifest.json'))
        self.assertEqual(len(files), 5)
        entry = manifest['datasets'][0]
        self.assertEqual((entry['rows'], entry['files']), (1, 5))

    def test_a_step_that_keeps_failing_fails_the_job_with_a_fixed_code(self):
        job = self.exports()._liwan_request()
        with patch.object(archive_module, 'run_step', side_effect=ValueError('secret detail /srv/path')):
            for _ in range(export_module.MAX_ATTEMPTS):
                self.run_cron()
        job.invalidate_recordset()
        self.assertEqual((job.state, job.failure), ('failed', 'build_failed'))
        self.assertNotIn('secret', job.failure)
        self.assertFalse(job.archive_name)
        self.assertFalse(any(self.env['liwan.tenant.export']._liwan_dir().glob(f'{job.id}-*')))
        self.assertTrue(self.exports()._liwan_request())

    def test_an_export_that_cannot_finish_in_time_fails(self):
        job = self.exports()._liwan_request()
        self.age(job, export_module.MAX_AGE * 2)
        self.run_cron()
        job.invalidate_recordset()
        self.assertEqual((job.state, job.failure), ('failed', 'timeout'))

    def test_a_build_without_enough_free_disk_fails_before_writing_and_tells_the_requester(self):
        job = self.exports()._liwan_request()
        with patch.object(type(job), '_liwan_free_bytes', lambda _self, _directory: 0):
            self.run_cron()
        job.invalidate_recordset()
        self.assertEqual((job.state, job.failure), ('failed', 'insufficient_disk'))
        self.assertFalse(job.archive_name)

    def test_a_build_reserves_the_disk_that_packing_needs(self):
        job = self.exports()._liwan_request().with_user(SUPERUSER_ID)
        needed = job._liwan_data_size() + pack_module.STEP_BYTES + export_module.DISK_MARGIN
        for free, state in ((needed, 'running'), (needed - 1, 'failed')):
            with self.subTest(state=state), patch.object(type(job), '_liwan_data_size', lambda _self: needed - pack_module.STEP_BYTES - export_module.DISK_MARGIN), \
                    patch.object(type(job), '_liwan_free_bytes', lambda _self, _directory, free=free: free):
                job.write({'state': 'requested'})
                job._liwan_begin()
                self.assertEqual(job.state, state)
        self.assertEqual(job.failure, 'insufficient_disk')

    def test_a_disk_that_fills_up_before_a_packing_step_fails_the_job(self):
        job = self.exports()._liwan_request()
        with patch.object(type(job), '_liwan_begin', self.begin_then(type(job)._liwan_begin, 0)):
            self.run_cron()
        job.invalidate_recordset()
        self.assertEqual((job.state, job.failure, job.archive_name), ('failed', 'insufficient_disk', False))
        self.assertFalse(any(job._liwan_dir().glob(f'{job.id}-*')))

    def test_a_packing_step_counts_the_space_of_the_packed_sources_as_free(self):
        job = self.exports()._liwan_request()
        reserved = 10**12
        real = pack_module.needed_bytes
        seen = []

        def free(record, _directory):
            """A disk that holds exactly what is left to pack once the committed parts are deleted."""
            pack = record.progress and record.progress['pack']
            if not pack:
                return reserved
            tree = record._liwan_path() / pack_module.TREE
            left = sum(size for _path, size in archive_module.exported_files(tree))
            packed_but_kept = left - (pack['bytes'] - pack['packed_bytes'])
            seen.append(packed_but_kept)
            return real(pack) - packed_but_kept

        with patch.object(type(job), '_liwan_free_bytes', free), patch.object(pack_module, 'STEP_FILES', 2):
            for _ in range(60):
                self.run_cron()
                if job.state != 'running':
                    break
        self.assertEqual((job.state, job.failure), ('done', False))
        self.assertGreater(len(seen), 2)
        self.assertEqual(set(seen), {0})

    def begin_then(self, real, free):
        """``_liwan_begin`` that passes, after which the disk has ``free`` bytes left."""
        def begin(record):
            started = real(record)
            patcher = patch.object(type(record), '_liwan_free_bytes', lambda _self, _directory: free)
            patcher.start()
            self.addCleanup(patcher.stop)
            return started
        return begin

    def test_packing_resumes_over_several_runs_and_deletes_a_part_only_after_its_commit(self):
        partner = self.env['res.partner'].create({'name': 'Export packed owner'})
        for index in range(5):
            self.env['ir.attachment'].create({'name': f'doc{index}.txt', 'raw': b'packed', 'res_model': 'res.partner', 'res_id': partner.id})
        job = self.exports()._liwan_request()
        seen = []

        def checkpoint(record):
            pack = record.progress and record.progress['pack']
            # The commit of a finished part, not the one that only counts a failed attempt at the next part.
            if pack and pack['part'] and record.state == 'running' and not record.attempts:
                seen.append((pack['part'], (record._liwan_path() / pack_module.TREE / pack['cursor']).is_file()))

        real = pack_module.run_step
        failed = []

        def fails_once_per_part(build, state):
            part = state['part']
            more = real(build, state)
            if part not in failed:
                failed.append(part)
                msg = 'killed after the zip was written, before the commit'
                raise RuntimeError(msg)
            return more

        with self.sample(partner, attachments=True), self.one_step_per_run(), patch.object(type(job), '_liwan_checkpoint', checkpoint), \
                patch.object(pack_module, 'STEP_FILES', 2), \
                patch.object(pack_module, 'run_step', fails_once_per_part), mute_logger(export_module.__name__):
            for _ in range(40):
                self.run_cron()
                job.invalidate_recordset()
                if job.state != 'running':
                    break
        self.assertEqual(job.state, 'done', job.failure)
        parts = job.progress['pack']['steps']
        self.assertGreater(parts, 2)
        self.assertEqual(failed, list(range(parts)))
        self.assertEqual({part for part, _kept in seen}, set(range(1, parts)))
        self.assertTrue(all(kept for _part, kept in seen), 'the last committed part is still there when it is committed')
        self.assertEqual((job.steps_done, job.steps_total), (len(job.progress['plan']) + 1 + parts,) * 2)
        with self.archive(job) as zipped:
            self.assertIsNone(zipped.testzip())
            self.assertEqual(len(zipped.namelist()), job.progress['pack']['files'])
        self.assertEqual([path.name for path in job._liwan_path().iterdir()], [pack_module.ZIP_NAME])

    def test_a_requester_demoted_or_deactivated_before_the_build_fails_the_job(self):
        job = self.env['liwan.tenant.export'].browse(self.exports()._liwan_request().id)
        self.access._liwan_replace_assignments(self.admin, [{'role_id': self.env.ref('liwan_core.role_employee').id, 'company_id': self.root.id}])
        self.run_cron()
        job.invalidate_recordset()
        self.assertEqual((job.state, job.failure), ('failed', 'requester_not_authorized'))
        self.access._liwan_replace_assignments(self.admin, [{'role_id': self.admin_role.id, 'company_id': self.root.id}])
        self.reset_cooldown()
        job = self.env['liwan.tenant.export'].browse(self.exports()._liwan_request().id)
        self.admin.with_user(SUPERUSER_ID).write({'active': False})
        self.run_cron()
        job.invalidate_recordset()
        self.assertEqual(job.failure, 'requester_not_authorized')

    def test_a_requester_demoted_after_the_build_cannot_download_but_another_administrator_can(self):
        job = self.build()
        self.assertEqual(job.state, 'done')
        self.assertEqual(self.exports(user=self.other_admin)._liwan_download(job.id), job)
        self.access._liwan_replace_assignments(self.admin, [{'role_id': self.env.ref('liwan_core.role_employee').id, 'company_id': self.root.id}])
        with self.assertRaises(LiwanAccessRule) as caught:
            self.exports(user=self.admin)._liwan_download(job.id)
        self.assertEqual(caught.exception.status, 403)

    def test_a_download_past_the_expiry_is_refused_before_the_cron_runs(self):
        job = self.build()
        job.with_user(SUPERUSER_ID).write({'expires_at': fields.Datetime.now() - datetime.timedelta(minutes=1)})
        with self.assertRaises(LiwanAccessRule) as caught:
            self.exports()._liwan_download(job.id)
        self.assertEqual(caught.exception.status, 404)
        self.assertEqual((dump_export(job)['state'], dump_export(job)['downloadable']), ('expired', False))

    def test_the_expiry_cron_deletes_the_archive_and_leftovers_independently_of_the_build(self):
        job = self.build()
        path = job._liwan_path()
        leftover = self.env['liwan.tenant.export']._liwan_dir() / '999-0123456789abcdef'
        leftover.mkdir()
        kept = path / pack_module.TREE
        kept.mkdir(parents=True)
        self.env['liwan.tenant.export']._liwan_cron_expire()
        self.assertFalse((path / pack_module.WORK).exists(), 'the sources of a published zip')
        self.assert_downloadable(job)
        job.with_user(SUPERUSER_ID).write({'expires_at': fields.Datetime.now() - datetime.timedelta(minutes=1)})
        self.env['liwan.tenant.export']._liwan_cron_expire()
        job.invalidate_recordset()
        self.assertEqual(job.state, 'expired')
        self.assertFalse(path.exists())
        self.assertFalse(leftover.exists())

    def test_the_expiry_cron_keeps_the_directory_of_a_build_whose_name_is_committed_while_it_lists(self):
        exports = self.env['liwan.tenant.export']
        job = exports._liwan_request()
        name = f'{job.id}-0123456789abcdef'
        running = exports._liwan_dir() / name
        running.mkdir(parents=True)
        real = type(running).iterdir

        def listed_then_committed(path):
            entries = list(real(path))
            job.with_user(SUPERUSER_ID).write({'state': 'running', 'archive_name': name})
            return iter(entries)

        with patch.object(type(running), 'iterdir', listed_then_committed):
            exports._liwan_cron_expire()
        self.assertTrue(running.is_dir())

    def test_the_expiry_cron_lists_the_directories_between_a_commit_and_its_next_query(self):
        exports = self.env['liwan.tenant.export']
        exports._liwan_dir().mkdir(parents=True, exist_ok=True)
        events = []
        cursor = type(self.env.cr)
        execute, iterdir = cursor.execute, Path.iterdir

        def executed(cr, *args, **kwargs):
            events.append('query')
            return execute(cr, *args, **kwargs)

        def listed(path):
            events.append('list')
            return iterdir(path)

        with patch.object(type(exports), '_liwan_checkpoint', lambda _self: events.append('commit')), \
                patch.object(cursor, 'execute', executed), patch.object(Path, 'iterdir', listed):
            (exports._liwan_dir() / '999-0123456789abcdef').mkdir()
            exports._liwan_cron_expire()
        at = events.index('commit')
        self.assertIn('query', events[:at], 'the run opened an older view before')
        self.assertEqual(events[at:at + 3], ['commit', 'list', 'query'])

    def test_a_build_begins_by_naming_the_directory_before_creating_it(self):
        job = self.exports()._liwan_request().with_user(SUPERUSER_ID)
        seen = []
        real = type(job)._liwan_checkpoint

        def checkpoint(record):
            seen.append(bool(record.archive_name) and not record._liwan_path().exists())
            return real(record)

        with patch.object(type(job), '_liwan_checkpoint', checkpoint):
            job._liwan_begin()
        self.assertEqual(seen, [True])
        self.assertTrue(job._liwan_path().is_dir())

    def test_a_build_whose_earlier_chunk_is_missing_does_not_finish_as_successful(self):
        parent = self.env['res.partner'].create({'name': 'Export missing chunk owner'})
        with self.sample(parent), patch.object(archive_module, 'CHUNK_ROWS', 1):
            job = self.exports()._liwan_request()
            real = archive_module.run_step
            lost = []

            def lose_first_chunk(env, root, progress, datasets):
                if progress['workbooks'] and not lost:
                    (root / progress['workbooks'][0]).unlink()
                    lost.append(1)
                return real(env, root, progress, datasets)

            with patch.object(archive_module, 'run_step', lose_first_chunk):
                for _ in range(export_module.MAX_ATTEMPTS + 40):
                    self.run_cron()
                    job.invalidate_recordset()
                    if job.state not in ('running', 'requested'):
                        break
        self.assertEqual(lost, [1])
        self.assertEqual((job.state, job.failure), ('failed', 'build_failed'))

    def test_the_requester_is_an_id_so_removing_the_account_is_not_blocked(self):
        job = self.build()
        user = new_test_user(self.env, login='export_removed', groups='liwan_core.group_employee')
        job.with_user(SUPERUSER_ID).write({'requester_id': user.id})
        self.env['liwan.tenant.export.log'].search([('export_id', '=', job.id)]).with_user(SUPERUSER_ID).write({'actor_id': user.id})
        user.unlink()
        self.assertTrue(job.exists())

    def test_a_failing_notification_does_not_undo_a_finished_build(self):
        with patch.object(type(self.env['liwan.tenant.export']), '_liwan_notify_outcome', side_effect=RuntimeError('bell down')):
            job = self.build()
        self.assertEqual(job.state, 'done')
        self.assertTrue(job._liwan_path().is_dir())

    def test_the_log_holds_ids_and_counts_only(self):
        job = self.build()
        self.exports()._liwan_download(job.id)._liwan_log_download(0)
        log = self.env['liwan.tenant.export.log'].search([('export_id', '=', job.id)], order='id')
        self.assertEqual(log.mapped('kind'), ['request', 'built', 'download'])
        self.assertEqual(log[0].actor_id, self.admin.id)
        self.assertEqual(log[1].counts, job.counts)
        self.assertNotIn('Export branch', json.dumps(log.mapped('counts')))
        with self.assertRaises(Exception):  # noqa: B017 - AccessError for a non superuser
            log.with_user(self.admin).write({'kind': 'request'})
        with self.assertRaises(Exception):  # noqa: B017
            log.with_user(self.admin).unlink()

    def test_the_archive_is_no_attachment_and_never_counts_as_storage(self):
        attachments = self.env['ir.attachment'].search_count([])
        used = self.env['liwan.entitlement.service']._liwan_storage_used()
        self.build()
        self.assertEqual(self.env['ir.attachment'].search_count([]), attachments)
        self.assertEqual(self.env['liwan.entitlement.service']._liwan_storage_used(), used)

    # ---- the content ----

    def test_files_are_included_with_a_checksum_and_listed_in_the_manifest(self):
        partner = self.env['res.partner'].create({'name': 'Export file owner'})
        content = b'tenant export file'
        attachment = self.env['ir.attachment'].create({'name': 'proof.txt', 'raw': content, 'res_model': 'res.partner', 'res_id': partner.id})
        with self.sample(partner, attachments=True):
            job = self.build()
        self.assertEqual(job.state, 'done', job.failure)
        path = f'files/sample/sample_partners/{partner.id}/{attachment.id}_proof.txt'
        with self.archive(job) as zipped:
            self.assertEqual(zipped.read(path), content)
            sheet = openpyxl.load_workbook(io.BytesIO(zipped.read('sample/sample_partners_files.xlsx')), read_only=True)['File manifest']
            manifest = json.loads(zipped.read('manifest.json'))
        rows = list(sheet.iter_rows(values_only=True))
        self.assertEqual(rows[0], ('dataset', 'record_id', 'file', 'name', 'size_bytes', 'sha256'))
        self.assertEqual(rows[1], ('sample_partners', partner.id, path, 'proof.txt', len(content), hashlib.sha256(content).hexdigest()))
        self.assertEqual(manifest['datasets'][0]['files'], 1)
        self.assertEqual(job.counts['files'], 1)

    def test_an_attachment_whose_name_looks_like_a_temporary_is_in_the_zip_and_in_the_manifest(self):
        partner = self.env['res.partner'].create({'name': 'Export partial names'})
        contents = {}
        for name, exported in (('report.part', 'report.part'), (f'report{archive_module.TEMPORARY_SUFFIX}', 'report.part_')):
            attachment = self.env['ir.attachment'].create({'name': name, 'raw': name.encode(), 'res_model': 'res.partner', 'res_id': partner.id})
            contents[f'files/sample/sample_partners/{partner.id}/{attachment.id}_{exported}'] = name.encode()
        with self.sample(partner, attachments=True):
            job = self.build()
        self.assertEqual(job.state, 'done', job.failure)
        with self.archive(job) as zipped:
            zipped_files = {name: zipped.read(name) for name in zipped.namelist() if name.startswith('files/')}
            sheet = openpyxl.load_workbook(io.BytesIO(zipped.read('sample/sample_partners_files.xlsx')), read_only=True)['File manifest']
            manifest = json.loads(zipped.read('manifest.json'))
        self.assertEqual(zipped_files, contents)
        self.assertEqual({row[2] for row in list(sheet.iter_rows(values_only=True))[1:]}, set(contents))
        self.assertEqual(manifest['datasets'][0]['files'], len(contents))

    def test_an_attachment_with_an_absolute_or_odd_name_stays_inside_the_tree(self):
        partner = self.env['res.partner'].create({'name': 'Export odd names'})
        for name in ('/etc/passwd', '../../escape.txt', '..', 'a\\b\\c.txt', 'x' * 300 + '.pdf', ''):
            self.env['ir.attachment'].create({'name': name or 'unnamed', 'raw': b'x', 'res_model': 'res.partner', 'res_id': partner.id})
        with self.sample(partner, attachments=True):
            job = self.build()
        self.assertEqual([path.name for path in job._liwan_path().iterdir()], [pack_module.ZIP_NAME])
        with self.archive(job) as zipped:
            names = [Path(name).name for name in zipped.namelist() if name.startswith('files/')]
        self.assertEqual(len(names), 6)
        self.assertTrue(all(len(name) <= 140 and '/' not in name for name in names))
        self.assertTrue(any(name.endswith('.pdf') for name in names), 'a long name keeps its extension')
        with self.archive(job) as zipped:
            self.assertFalse([name for name in zipped.namelist() if '..' in name.split('/') or name.startswith('/')])

    def test_the_size_is_the_size_of_the_zip_on_the_disk(self):
        job = self.build()
        self.assertEqual(job.size_bytes, job._liwan_zip().stat().st_size)

    def test_a_zip_that_is_gone_or_cut_is_not_found(self):
        job = self.build()
        zipped = job._liwan_zip()
        content = zipped.read_bytes()
        for damage in (lambda: zipped.write_bytes(content[:-1]), zipped.unlink):
            damage()
            with self.assertRaises(LiwanAccessRule) as caught:
                self.exports()._liwan_download(job.id)
            self.assertEqual((caught.exception.code, caught.exception.status), ('not_found', 404))

    def test_a_download_from_the_middle_is_logged_when_the_account_has_no_row_yet(self):
        job = self.build()
        downloads = [('export_id', '=', job.id), ('kind', '=', 'download')]
        log = self.env['liwan.tenant.export.log']
        for user, start, rows in ((self.admin, 5, 1), (self.admin, 9, 1), (self.other_admin, 1, 2), (self.admin, 0, 3)):
            self.exports(user)._liwan_download(job.id)._liwan_log_download(start)
            self.assertEqual(log.search_count(downloads), rows, (user.login, start))

    def test_a_download_from_the_middle_is_logged_again_an_hour_after_the_last_row(self):
        job = self.build()
        downloads = [('export_id', '=', job.id), ('kind', '=', 'download')]
        log = self.env['liwan.tenant.export.log']
        self.exports()._liwan_download(job.id)._liwan_log_download(0)
        for age, rows in ((export_module.CONTINUATION - datetime.timedelta(minutes=1), 1), (datetime.timedelta(minutes=2), 2)):
            self.env.flush_all()
            self.env.cr.execute('UPDATE liwan_tenant_export_log SET create_date = create_date - %s WHERE export_id = %s', [age, job.id])
            self.env.invalidate_all()
            self.exports()._liwan_download(job.id)._liwan_log_download(1)
            self.assertEqual(log.search_count(downloads), rows)
        self.exports()._liwan_download(job.id)._liwan_log_download(1)
        self.assertEqual(log.search_count(downloads), 2, 'the new row opens the next hour')

    def test_zip_entries_have_a_normal_file_mode(self):
        job = self.build()
        with self.archive(job) as zipped:
            for info in zipped.infolist():
                self.assertEqual(info.external_attr >> 16, 0o644, info.filename)

    def test_a_formula_looking_value_is_neutralised_through_the_real_export(self):
        partner = self.env['res.partner'].create({'name': '=HYPERLINK("http://x","y")', 'comment': '+1+1'})
        with self.sample(partner):
            job = self.build()
        with self.archive(job) as zipped:
            sheet = openpyxl.load_workbook(io.BytesIO(zipped.read('sample/sample_partners.xlsx')))['Sample partners']
        for cell in (sheet['B2'], sheet['C2']):
            self.assertEqual(cell.data_type, 's')
            self.assertFalse(str(cell.value).startswith(('=', '+')), cell.value)

    def test_a_text_too_long_for_a_cell_goes_to_a_side_file_with_a_marker_and_a_count(self):
        long_text = 'long ' * 10_000
        partner = self.env['res.partner'].create({'name': 'Export long note', 'comment': f'<p>{long_text}</p>'})
        with self.sample(partner):
            job = self.build()
        self.assertEqual(job.state, 'done', job.failure)
        side = f'overflow/sample/sample_partners/{partner.id}_comment.txt'
        with self.archive(job) as zipped:
            self.assertEqual(zipped.read(side).decode().strip(), long_text.strip())
            sheet = openpyxl.load_workbook(io.BytesIO(zipped.read('sample/sample_partners.xlsx')))['Sample partners']
            manifest = json.loads(zipped.read('manifest.json'))
        self.assertIn(side, sheet['C2'].value)
        self.assertEqual(manifest['datasets'][0]['overflow_cells'], 1)
        self.assertEqual(job.counts['overflow_cells'], 1)

    def test_a_dataset_over_the_chunk_size_is_split_into_numbered_workbooks(self):
        for index in range(3):
            self.env['res.partner'].create({'name': f'Export chunk {index}'})
        env = self.env

        def datasets(_model):
            return [model_dataset(env, 'sample', 'chunks', 'Chunks', 'res.partner', fields=('id', 'name'),
                                  domain=[('name', 'like', 'Export chunk')], scope='Only the chunk partners.')]

        with patch.object(type(self.env[HOOKS]), '_liwan_export_datasets', datasets), patch.object(archive_module, 'CHUNK_ROWS', 2):
            job = self.build()
        with self.archive(job) as zipped:
            names = set(zipped.namelist())
            manifest = json.loads(zipped.read('manifest.json'))
        self.assertTrue({'sample/chunks.xlsx', 'sample/chunks_0002.xlsx'} <= names)
        self.assertEqual(manifest['datasets'][0]['rows'], 3)

    def test_the_manifest_states_filters_and_lists_every_model_that_holds_rows(self):
        stray = self.env['res.partner'].create({'name': 'Export stray partner'})
        job = self.build()
        with self.archive(job) as zipped:
            manifest = json.loads(zipped.read('manifest.json'))
        users = next(item for item in manifest['datasets'] if item['key'] == 'users')
        self.assertTrue(users['filter']['scope'])
        self.assertLessEqual(users['filter']['rows_exported'], users['filter']['rows_in_model'])
        flat = {item['model']: item for group in manifest['not_included'] for item in group['models']}
        # A stock model with rows and no dataset is listed with its row count, a LiwanOS technical one with its reason.
        self.assertEqual(flat['liwan.account.token']['reason'], 'credentials')
        self.assertTrue(all(item['rows'] > 0 for model, item in flat.items() if not model.startswith('liwan.')))
        self.assertNotIn('ir.model', flat)
        self.assertEqual(manifest['not_included'], sorted(manifest['not_included'], key=lambda group: group['owner']))
        for model, item in flat.items():
            if 'payroll' in model or 'payslip' in model:
                self.assertEqual(item['reason'], 'compensation', model)
        self.assertTrue(manifest['also_not_included'])
        self.assertTrue(stray.exists())

    def test_an_attachment_of_a_model_that_is_not_exported_is_counted_not_dropped(self):
        partner = self.env['res.partner'].create({'name': 'Export unexported owner'})
        self.env['ir.attachment'].create({'name': 'left.txt', 'raw': b'12345', 'res_model': 'res.partner', 'res_id': partner.id})
        self.env['ir.attachment'].create({'name': 'loose.txt', 'raw': b'123'})
        with self.sample(self.env['res.partner']):
            job = self.build()
        with self.archive(job) as zipped:
            manifest = json.loads(zipped.read('manifest.json'))
        left = {item['model']: item for item in manifest['attachments_not_exported']}
        self.assertGreaterEqual(left['res.partner']['files'], 1)
        self.assertGreaterEqual(left['res.partner']['bytes'], 5)
        self.assertGreaterEqual(left['']['files'], 1)
        self.assertNotIn('ir.ui.view', left)

    def test_a_dataset_with_a_filter_must_state_its_scope(self):
        with self.assertRaises(ValueError):
            model_dataset(self.env, 'x', 'y', 'Y', 'res.partner', fields=('id',), domain=[('id', '=', 1)])

    def test_the_ready_progress_is_in_the_job_view(self):
        job = self.build()
        shown = dump_export(job)
        self.assertEqual((shown['steps_done'], shown['steps_total']), (job.steps_total, job.steps_total))
        self.assertIsNone(shown['failure'])


@tagged('post_install', '-at_install', 'liwan')
class TestTenantExportRoutes(ExportFixture, LiwanApiCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._fixture()

    def _operator(self):
        return self.tenant_profile.with_context(**{OPERATOR_CONTEXT: True})

    def _walk(self):
        self.authenticate('export_admin', PASSWORD)
        self.env['liwan.tenant.export'].search([]).unlink()
        listed = self.api('GET', URL)
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual(listed.json()['total'], 0)
        requested = self.api('POST', URL, {})
        self.assertEqual(requested.status_code, 200, requested.text)
        body = requested.json()
        self.assertEqual((body['state'], body['steps_done']), ('requested', 0))
        for _ in range(60):
            self.run_cron()
            if self.env['liwan.tenant.export'].browse(body['id']).state == 'done':
                break
        head = self.api('HEAD', f'{URL}/{body["id"]}/download')
        self.assertEqual((head.status_code, head.content), (200, b''))
        download = self.api('GET', f'{URL}/{body["id"]}/download')
        self.assertEqual(download.status_code, 200, download.text[:200])
        self.assertEqual(download.headers['Content-Type'], 'application/zip')
        self.assertIn('manifest.json', zipfile.ZipFile(io.BytesIO(download.content)).namelist())
        again = self.api('POST', URL, {})
        self.assertEqual((again.status_code, again.json()['code']), (429, 'export_cooldown'))
        self.assertIn('next_request_at', again.json()['details'])
        self.assertEqual(self.api('GET', URL).json()['total'], 1)
        return body

    def test_an_employee_is_refused_and_an_administrator_exports(self):
        self.authenticate('export_employee', PASSWORD)
        self.assertEqual(self.api('GET', URL).status_code, 403)
        self.assertEqual(self.api('POST', URL, {}).status_code, 403)
        self._walk()

    def test_the_routes_work_while_the_tenant_is_unpaid(self):
        self._operator().write({'status': 'suspended', 'suspension_reason': 'non_payment'})
        self._walk()

    def test_the_routes_work_while_the_tenant_is_expired(self):
        self._operator().write({'valid_until': datetime.datetime.now(datetime.UTC).date() - datetime.timedelta(days=1)})
        self.assertEqual(self.env['liwan.entitlement.service']._liwan_effective_state(), 'expired')
        self._walk()

    def test_the_routes_are_a_lockout_for_a_vendor_suspension(self):
        self.authenticate('export_admin', PASSWORD)
        self._operator().write({'status': 'suspended'})
        refused = self.api('GET', URL)
        self.assertEqual((refused.status_code, refused.json()['code']), (403, 'tenant_suspended'))
        self.assertIn(self.api('POST', URL, {}).status_code, (401, 403))

    def test_the_request_takes_no_fields_and_a_missing_download_is_a_404(self):
        self.authenticate('export_admin', PASSWORD)
        self.assertEqual(self.api('POST', URL, {'user': 1}).status_code, 422)
        self.assertEqual(self.api('GET', f'{URL}/999999/download').status_code, 404)

    def download(self, job, method='GET', **headers):
        names = {name.replace('_', '-'): value for name, value in headers.items()}
        return self.url_open(f'{URL}/{job.id}/download', method=method, headers=names)

    def test_a_download_has_a_length_an_etag_and_ranges_and_a_row_per_start(self):
        job = self.build()
        self.authenticate('export_admin', PASSWORD)
        content = job._liwan_zip().read_bytes()
        log = self.env['liwan.tenant.export.log']

        def rows():
            return log.search_count([('export_id', '=', job.id), ('kind', '=', 'download')])

        head = self.download(job, 'HEAD')
        self.assertEqual((head.status_code, head.content, rows()), (200, b'', 0))
        whole = self.download(job)
        self.assertEqual((whole.status_code, whole.content, rows()), (200, content, 1))
        for answer in (head, whole):
            self.assertEqual(answer.headers['Content-Length'], str(len(content)))
            self.assertEqual(answer.headers['Accept-Ranges'], 'bytes')
            self.assertEqual(answer.headers['Content-Type'], 'application/zip')
            self.assertEqual(answer.headers['Cache-Control'], 'private, no-store')
            self.assertEqual(answer.headers['X-Content-Type-Options'], 'nosniff')
            self.assertRegex(answer.headers['Content-Disposition'], r'^attachment; filename="?liwan-export-\d{4}-\d\d-\d\d\.zip"?$')
        etag = whole.headers['ETag']
        self.assertEqual(head.headers['ETag'], etag)
        self.assertFalse(etag.startswith('W/'), 'If-Range needs a strong ETag')

        rest = self.download(job, Range='bytes=100-', If_Range=etag)
        self.assertEqual((rest.status_code, rest.content, rows()), (206, content[100:], 1))
        self.assertEqual(rest.headers['Content-Range'], f'bytes 100-{len(content) - 1}/{len(content)}')
        self.assertEqual(rest.headers['Content-Length'], str(len(content) - 100))
        self.assertEqual(rest.headers['Cache-Control'], 'private, no-store')
        start = self.download(job, Range='bytes=0-9')
        self.assertEqual((start.status_code, start.content, rows()), (206, content[:10], 2))
        changed = self.download(job, Range='bytes=100-', If_Range='"another"')
        self.assertEqual((changed.status_code, changed.content, rows()), (200, content, 3))
        ranged_head = self.download(job, 'HEAD', Range='bytes=100-')
        self.assertEqual((ranged_head.status_code, ranged_head.content, rows()), (206, b'', 3))
        beyond = self.download(job, Range=f'bytes={len(content)}-')
        self.assertEqual((beyond.status_code, beyond.json()['code'], rows()), (416, 'range_not_satisfiable', 3))
        self.assertEqual(beyond.headers['Content-Range'], f'bytes */{len(content)}')
        same = self.download(job, If_None_Match=etag)
        self.assertEqual((same.status_code, same.content, rows()), (304, b'', 3))

    def test_no_conditional_request_sends_a_byte_without_a_row(self):
        job = self.build()
        self.authenticate('export_admin', PASSWORD)
        content = job._liwan_zip().read_bytes()
        log = self.env['liwan.tenant.export.log']
        etag = f'"{job.archive_name}"'
        before = 'Mon, 01 Jan 2024 00:00:00 GMT'
        after = 'Fri, 01 Jan 2100 00:00:00 GMT'
        rest = {'Range': 'bytes=5-'}
        cases = (
            ({'If_Match': '"x"'}, 412, b''),
            ({'If_Match': '"x"', **rest}, 412, b''),
            ({'If_Match': f'W/{etag}'}, 412, b''),
            ({'If_Match': etag}, 200, content),
            ({'If_Match': '*'}, 200, content),
            ({'If_Match': etag, **rest}, 206, content[5:]),
            ({'If_None_Match': etag}, 304, b''),
            ({'If_None_Match': '*'}, 304, b''),
            ({'If_None_Match': '"x"'}, 200, content),
            ({'If_None_Match': etag, **rest}, 206, content[5:]),
            ({'If_Unmodified_Since': before}, 412, b''),
            ({'If_Unmodified_Since': before, **rest}, 412, b''),
            ({'If_Unmodified_Since': before, 'If_Match': etag}, 200, content),
            ({'If_Unmodified_Since': after}, 200, content),
            ({'If_Modified_Since': before}, 200, content),
            ({'If_Modified_Since': after}, 304, b''),
            ({'If_Modified_Since': after, **rest}, 206, content[5:]),
            ({'If_Range': before, **rest}, 200, content),
            ({'Range': 'bytes=0-1,5-9'}, 416, b''),
            ({'Range': 'bytes=5-1'}, 416, b''),
            ({'Range': 'items=0-5'}, 416, b''),
            ({'Range': 'bytes=-5'}, 206, content[-5:]),
        )
        for headers, status, body in cases:
            with self.subTest(headers=headers):
                log.search([('export_id', '=', job.id), ('kind', '=', 'download')]).with_user(SUPERUSER_ID).unlink()
                answer = self.download(job, **headers)
                self.assertEqual(answer.status_code, status)
                if status in (412, 416):
                    self.assertIn(answer.json()['code'], ('precondition_failed', 'range_not_satisfiable'))
                else:
                    self.assertEqual(answer.content, body)
                self.assertEqual(log.search_count([('export_id', '=', job.id), ('kind', '=', 'download')]), 1 if body else 0)

    def test_a_download_pauses_after_every_mebibyte(self):
        block = b'x' * 8192
        with patch.object(controller_module.time, 'sleep') as pause:
            self.assertEqual(list(controller_module.paced([block] * 300)), [block] * 300)
        self.assertEqual(pause.call_count, 300 * len(block) // (1 << 20))
        self.assertGreater(pause.call_args.args[0], 0, 'a zero pause may skip the event loop')

    def test_a_refused_download_sends_no_file_and_no_row(self):
        job = self.build()
        downloads = [('export_id', '=', job.id), ('kind', '=', 'download')]

        def refused(status):
            for method in ('GET', 'HEAD'):
                answer = self.download(job, method)
                self.assertEqual(answer.status_code, status, (method, answer.text[:200]))
                self.assertNotEqual(answer.headers['Content-Type'], 'application/zip')
            self.assertFalse(self.env['liwan.tenant.export.log'].search_count(downloads))

        self.authenticate('export_employee', PASSWORD)
        refused(403)
        self.authenticate('export_admin', PASSWORD)
        self.assertEqual(self.api('POST', '/api/v1/me/company', {'company_id': self.branch.id}).status_code, 200)
        refused(403)
        self.assertEqual(self.api('POST', '/api/v1/me/company', {'company_id': self.root.id}).status_code, 200)
        expires_at = job.expires_at
        job.with_user(SUPERUSER_ID).write({'expires_at': fields.Datetime.now() - datetime.timedelta(minutes=1)})
        refused(404)
        job.with_user(SUPERUSER_ID).write({'expires_at': expires_at, 'archive_name': '../../../etc'})
        refused(404)
        job.with_user(SUPERUSER_ID).write({'archive_name': f'{job.id}-0123456789abcdef'})
        refused(404)

    def test_the_total_is_the_real_count_and_a_failure_shows_only_a_fixed_message(self):
        self.authenticate('export_admin', PASSWORD)
        Export = self.env['liwan.tenant.export']
        for _ in range(12):
            Export.create({'requester_id': self.admin.id, 'state': 'failed', 'failure': 'build_failed'})
        body = self.api('GET', URL).json()
        self.assertEqual((len(body['items']), body['total']), (10, 12))
        self.assertEqual(body['items'][0]['failure'], {'code': 'build_failed', 'message': export_module.FAILURE_MESSAGES['build_failed']})
        self.assertNotIn('Traceback', json.dumps(body))
        self.assertEqual(body['cooldown_hours'], 24)


exempt_isolation_route(
    '/api/v1/admin/tenant-export/<int:export_id>/download',
    'the archive of the whole tenant, not a company record: it needs the root session of the system administrator (test_tenant_export)',
)
