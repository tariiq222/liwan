# Part of Odoo. See LICENSE file for full copyright and licensing details.
import copy
import datetime
import logging
import re
import secrets
import shutil
import time
from pathlib import Path

from odoo import api, fields, models, release, tools
from odoo.modules import module

from . import tenant_export_archive as archive
from . import tenant_export_pack as pack
from .tenant_export_access import TENANT_EXPORT
from .tenant_export_log import KIND_BUILT, KIND_DOWNLOAD, KIND_REQUEST
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_platform.models.bigint import BigInteger

_logger = logging.getLogger(__name__)

STATE_REQUESTED = 'requested'
STATE_RUNNING = 'running'
STATE_DONE = 'done'
STATE_FAILED = 'failed'
STATE_EXPIRED = 'expired'
ACTIVE_STATES = (STATE_REQUESTED, STATE_RUNNING)
# A finished export is kept this long, then deleted; it sits outside the attachment store (and its storage count).
RETENTION = datetime.timedelta(days=7)
# One request per tenant per day: a build loads the whole tenant and copies its files onto the vendor's disk. A failed
# build does not use the allowance.
COOLDOWN = datetime.timedelta(hours=24)
# A job that is not finished this long after it was requested fails, so a build that cannot progress frees the slot.
MAX_AGE = datetime.timedelta(days=3)
# A step that raises is retried on the next run this many times before the job fails.
MAX_ATTEMPTS = 3
# A run starts no further step after this many seconds and asks for the next run at once. Odoo limits a cron worker to
# 60 s of processor time and 120 s of real time (``limit_time_cpu``, ``limit_time_real_cron``) for all the due jobs of a
# database together. The longest step, one part of the zip, compresses 512 MiB in about 25 s, so a run ends within 45 s.
# The time that ``ir.cron._commit_progress`` answers is not used: it is the rest of the 10 s Odoo gives each job as a
# minimum before it moves on, not of a limit.
RUN_BUDGET = 20
# A download that goes on this soon after the last logged one of the same account is part of it.
CONTINUATION = datetime.timedelta(hours=1)
EXPORT_DIR = 'tenant_exports'
ARCHIVE_NAME = re.compile(r'\d+-[0-9a-f]{16}')
# Disk guard: the build needs room for the files it copies, a share of the database size for the spreadsheets, one part of the
# zip (packed sources are deleted part by part, so only one part exists twice), and this margin, which also holds the
# directories of the zip; below that it fails before writing anything.
DISK_MARGIN = 1 << 30
DATABASE_SHARE = 2

FAIL_DISK = 'insufficient_disk'
FAIL_BUILD = 'build_failed'
FAIL_TIMEOUT = 'timeout'
FAIL_REQUESTER = 'requester_not_authorized'
FAILURE_MESSAGES = {
    FAIL_DISK: 'There is not enough free disk space to build the export now. Try again later.',
    FAIL_BUILD: 'The export could not be completed. Try again later, and contact support if it fails again.',
    FAIL_TIMEOUT: 'The export did not finish in time. Try again later.',
    FAIL_REQUESTER: 'The account that asked for the export no longer holds the permission to export.',
}


class InsufficientDisk(Exception):
    """The disk has no room for the next step."""


def refuse(code, message, status, details=None):
    """Raise the structured error of the export routes."""
    raise LiwanAccessRule(code, message, status=status, details=details)


class LiwanTenantExport(models.Model):
    """One run of the tenant data export: requested by the system administrator of the root company, built by a cron in
    resumable steps into a directory of the filestore, served as one zip file while it is downloadable.

    The files live in ``<filestore>/tenant_exports/<name>``, never in the attachment store, so they do not count against
    the tenant's storage and the next export cannot include them. The requester is kept as an id with no foreign key, so
    removing the account is never blocked.
    """
    _name = 'liwan.tenant.export'
    _description = 'LiwanOS tenant data export'
    _order = 'id desc'
    _liwan_scope = 'tenant'

    requester_id = fields.Integer(required=True, readonly=True, default=lambda self: self.env.user.id)
    state = fields.Selection(
        [(STATE_REQUESTED, 'Requested'), (STATE_RUNNING, 'Running'), (STATE_DONE, 'Done'),
         (STATE_FAILED, 'Failed'), (STATE_EXPIRED, 'Expired')],
        required=True, default=STATE_REQUESTED, readonly=True, index=True,
    )
    started_at = fields.Datetime(readonly=True)
    finished_at = fields.Datetime(readonly=True)
    expires_at = fields.Datetime(readonly=True)
    failure = fields.Char(readonly=True, help='A fixed failure code; the exception text is only in the server log.')
    archive_name = fields.Char(readonly=True)
    size_bytes = BigInteger(readonly=True)
    counts = fields.Json(readonly=True)
    progress = fields.Json(readonly=True)
    steps_done = fields.Integer(readonly=True)
    steps_total = fields.Integer(readonly=True)
    attempts = fields.Integer(readonly=True)

    _liwan_one_active = models.UniqueIndex("((1)) WHERE state IN ('requested', 'running')")

    # ---- the request ----

    @api.model
    def _liwan_assert_may_export(self):
        """Only the system administrator of the root company: the capability is held in, and the session works in, the root.

        The export covers every company of the tenant, because the worker reads as the superuser identity of the cron.
        """
        service = self.env['liwan.entitlement.service']
        if self.env.company != service._liwan_profile().root_company_id:
            refuse('forbidden', 'only the root company can export the tenant', 403)
        if not self.env['liwan.access.service']._liwan_has_capability(self.env.user, TENANT_EXPORT):
            refuse('forbidden', 'the tenant.export capability is required', 403)

    @api.model
    def _liwan_next_request_at(self):
        """When the next request is possible, or ``None`` now: one day after the last export that did not fail.

        A last export that expired before its time was withdrawn by an upgrade, not used up: it does not count.
        """
        now = fields.Datetime.now()
        last = self.search([('state', '!=', STATE_FAILED)], limit=1)
        if not last or (last.state == STATE_EXPIRED and last.expires_at > now):
            return None
        return last.create_date + COOLDOWN if last.create_date + COOLDOWN > now else None

    @api.model
    def _liwan_request(self):
        """Queue an export for the caller: 409 while one runs, 429 ``export_cooldown`` within a day of the last one."""
        self._liwan_assert_may_export()
        # The profile row serialises two requests; the unique index is the backstop.
        self.env['liwan.entitlement.service']._liwan_profile()._liwan_lock()
        if self.search_count([('state', 'in', ACTIVE_STATES)]):
            refuse('export_in_progress', 'an export of this tenant is already running', 409)
        next_at = self._liwan_next_request_at()
        if next_at:
            refuse('export_cooldown', 'an export was requested in the last day', 429, {'next_request_at': next_at.isoformat() + 'Z'})
        export = self.create({})
        self._liwan_log(export, KIND_REQUEST)
        return export

    @api.model
    def _liwan_listing(self, limit=10):
        """``(latest exports, how many exist, when the next request is possible)``."""
        self._liwan_assert_may_export()
        return self.search([], limit=limit), self.search_count([]), self._liwan_next_request_at()

    @api.model
    def _liwan_log(self, export, kind, counts=None):
        return self.env['liwan.tenant.export.log'].create({'export_id': export.id, 'kind': kind, 'counts': counts})

    def _liwan_is_expired(self):
        self.ensure_one()
        return self.state == STATE_EXPIRED or (self.state == STATE_DONE and bool(self.expires_at) and self.expires_at < fields.Datetime.now())

    # ---- the files ----

    @api.model
    def _liwan_dir(self):
        return Path(tools.config.filestore(self.env.cr.dbname)) / EXPORT_DIR

    def _liwan_path(self):
        """The directory of this export, from its row and this database's filestore only."""
        self.ensure_one()
        if not self.archive_name or not ARCHIVE_NAME.fullmatch(self.archive_name):
            return None
        return self._liwan_dir() / self.archive_name

    def _liwan_delete_files(self):
        for export in self:
            path = export._liwan_path()
            if path:
                shutil.rmtree(path, ignore_errors=True)

    def _liwan_zip(self):
        path = self._liwan_path()
        return path / pack.ZIP_NAME if path else None

    def _liwan_archive_size(self):
        """The size of the zip on the disk, or ``None`` when it is not there."""
        path = self._liwan_zip()
        return path.stat().st_size if path and path.is_file() else None

    @api.model
    def _liwan_download(self, export_id):
        """The downloadable export ``export_id`` for the caller; 404 ``not_found`` otherwise.

        An export past ``expires_at`` is refused even when the expiry cron has not run yet, and so is one whose zip is gone
        or is not the size that was published.
        """
        self._liwan_assert_may_export()
        export = self.browse(export_id).exists()
        if (
            not export or export.state != STATE_DONE or export._liwan_is_expired()
            or export._liwan_archive_size() != export.size_bytes
        ):
            refuse('not_found', 'the export is not available', 404)
        return export

    def _liwan_file_name(self):
        self.ensure_one()
        return f'liwan-export-{fields.Date.to_string(self.finished_at)}.zip'

    def _liwan_log_download(self, first_byte):
        """Log that the caller was granted the zip from ``first_byte`` on.

        A download that starts at the beginning is always a row. One that starts later is a row too, unless this account has
        one for this export from the last hour (``CONTINUATION``): then it continues that download. So skipping the first
        bytes never avoids the log, for an account that never downloaded or that did it long ago.
        """
        self.ensure_one()
        if first_byte and self.env['liwan.tenant.export.log'].search_count([
            ('export_id', '=', self.id), ('kind', '=', KIND_DOWNLOAD), ('actor_id', '=', self.env.user.id),
            ('create_date', '>', fields.Datetime.now() - CONTINUATION),
        ], limit=1):
            return
        self._liwan_log(self, KIND_DOWNLOAD, self.counts)

    def unlink(self):
        self._liwan_delete_files()
        return super().unlink()

    # ---- the cron: expiry ----

    @api.model
    def _liwan_cron_expire(self):
        """Delete the files of expired exports and what a killed build left: any directory no export refers to, and the
        sources of a published zip.

        It is a cron of its own, so a failing build can never stop an archive from being deleted.
        """
        self.search([('state', '=', STATE_DONE), ('expires_at', '<', fields.Datetime.now())]).write({
            'state': STATE_EXPIRED, 'archive_name': False,
        })
        # The commit ends the view of the database this run started with. The directories are listed before the next query
        # opens a new view, so that view knows the export of every directory listed: a build commits its name before it
        # creates the directory (``_liwan_begin``).
        self._liwan_checkpoint()
        directory = self._liwan_dir()
        paths = list(directory.iterdir()) if directory.is_dir() else []
        for path in paths:
            if not self.search_count([('archive_name', '=', path.name)]):
                shutil.rmtree(path, ignore_errors=True)
        for export in self.search([('state', '=', STATE_DONE)]):
            if path := export._liwan_path():
                pack.delete_work(path)

    # ---- the cron: the build ----

    @api.model
    def _liwan_cron_build(self):
        """Continue the oldest unfinished export for a bounded time; the next run continues from the committed progress."""
        export = self.search([('state', 'in', ACTIVE_STATES)], order='id', limit=1)
        if export:
            export._liwan_advance(time.monotonic())

    def _liwan_requester(self):
        self.ensure_one()
        return self.env['res.users'].with_context(active_test=False).browse(self.requester_id).exists()

    def _liwan_requester_may_export(self):
        """The account that asked is still active and still holds the capability in the root company."""
        user = self._liwan_requester()
        root = self.env['liwan.entitlement.service']._liwan_profile().root_company_id
        keys = self.env['liwan.access.service']._liwan_capability_keys(user, company=root) if user.active else ()
        return TENANT_EXPORT in keys

    def _liwan_advance(self, started):
        self.ensure_one()
        if self.create_date + MAX_AGE < fields.Datetime.now():
            return self._liwan_fail(FAIL_TIMEOUT)
        if not self._liwan_requester_may_export():
            return self._liwan_fail(FAIL_REQUESTER)
        if self.state == STATE_REQUESTED and not self._liwan_begin():
            return None
        datasets = {item['key']: item for item in archive.validated(self.env['liwan.tenant.export.hooks']._liwan_export_datasets())}
        path = self._liwan_path()
        while True:
            progress = copy.deepcopy(self.progress)
            try:
                with self.env.cr.savepoint():
                    finished = self._liwan_step(path, progress, datasets)
                    self.write({
                        'progress': progress, 'steps_done': archive.steps_done(progress),
                        'steps_total': archive.steps_total(progress), 'attempts': 0,
                    })
                    # In the same savepoint, so a finish that fails takes back the progress above and counts as an attempt.
                    replaced = self._liwan_finish(progress) if finished else []
            except InsufficientDisk:
                return self._liwan_fail(FAIL_DISK)
            except Exception:
                _logger.exception('tenant export %s: a step failed', self.id)
                self.attempts += 1
                if self.attempts >= MAX_ATTEMPTS:
                    return self._liwan_fail(FAIL_BUILD)
                self._liwan_checkpoint()
                return None
            if finished:
                self._liwan_notify_safely()
                self._liwan_checkpoint()
                # What survives this (a crash, a failed delete) is removed by the expiry cron.
                pack.delete_work(path)
                for old in replaced:
                    shutil.rmtree(old, ignore_errors=True)
                return None
            self._liwan_checkpoint()
            if time.monotonic() - started > RUN_BUDGET:
                # Work is left: the trigger wakes a cron worker as soon as this run is committed, not at the next interval.
                self.env.ref('liwan_api.ir_cron_tenant_export')._trigger()
                return None

    def _liwan_step(self, path, progress, datasets):
        """Do one step: a chunk of a dataset (after the last one also the manifest), then the plan of the zip, then a part.

        True once the zip is complete.
        """
        tree = path / pack.TREE
        if not progress['pack']:
            if not archive.run_step(self.env, tree, progress, datasets):
                archive.finalize(self.env, tree, progress, datasets, self._liwan_tenant_name(), self._liwan_software_version())
                progress['pack'] = pack.new_state()
        elif not progress['pack']['planned']:
            if not pack.run_plan_step(path, progress['pack']):
                archive.verify_complete(tree, progress)
        else:
            # The packed sources go first: the space they free belongs to this step.
            pack.delete_packed(path, progress['pack'])
            if self._liwan_free_bytes(path) < pack.needed_bytes(progress['pack']):
                raise InsufficientDisk
            return not pack.run_step(path, progress['pack'])
        return False

    def _liwan_begin(self):
        """First run of a job: check the disk, make the work directory, plan the steps. False when the job failed."""
        needed = self._liwan_data_size() + pack.STEP_BYTES + DISK_MARGIN
        directory = self._liwan_dir()
        directory.mkdir(parents=True, exist_ok=True)
        if self._liwan_free_bytes(directory) < needed:
            self._liwan_fail(FAIL_DISK)
            return False
        name = f'{self.id}-{secrets.token_hex(8)}'
        datasets = archive.validated(self.env['liwan.tenant.export.hooks']._liwan_export_datasets())
        progress = archive.new_progress(datasets)
        self.write({
            'state': STATE_RUNNING, 'started_at': fields.Datetime.now(), 'archive_name': name, 'progress': progress,
            'steps_done': 0, 'steps_total': archive.steps_total(progress),
        })
        # The name is committed before the directory exists, so the expiry cron never sees a directory without its job.
        self._liwan_checkpoint()
        (directory / name / pack.TREE).mkdir(parents=True)
        return True

    @api.model
    def _liwan_data_size(self):
        """What the build has to write: every stored file, plus a share of the database for the spreadsheets."""
        self.env.cr.execute('SELECT pg_database_size(current_database())')
        stored = self.env['liwan.entitlement.service']._liwan_profile().storage_used_bytes
        return stored + self.env.cr.fetchone()[0] // DATABASE_SHARE

    @api.model
    def _liwan_free_bytes(self, directory):
        return shutil.disk_usage(directory).free

    def _liwan_checkpoint(self):
        """Commit the progress made so far through the cron's own progress call.

        A test runs in one transaction that forbids a commit, so there it does nothing.
        """
        if not module.current_test:
            self.env['ir.cron']._commit_progress(1)

    def _liwan_finish(self, progress):
        """Publish this export and expire the previous one; the answer is the directories to delete once that is committed."""
        finished = fields.Datetime.now()
        previous = self.search([('state', '=', STATE_DONE), ('id', '!=', self.id)])
        replaced = [path for export in previous if (path := export._liwan_path())]
        previous.write({'state': STATE_EXPIRED, 'archive_name': False})
        counts = {
            'rows': dict(progress['rows']), 'files': sum(progress['files'].values()),
            'file_bytes': sum(progress['files_bytes'].values()), 'overflow_cells': sum(progress['overflow'].values()),
        }
        self.write({
            'state': STATE_DONE, 'finished_at': finished, 'expires_at': finished + RETENTION,
            'size_bytes': self._liwan_archive_size(), 'counts': counts,
        })
        self._liwan_log(self, KIND_BUILT, counts)
        return replaced

    def _liwan_fail(self, code):
        """End the job with a fixed failure code, delete what it wrote and tell the requester."""
        self._liwan_delete_files()
        self.write({'state': STATE_FAILED, 'failure': code, 'archive_name': False, 'finished_at': fields.Datetime.now()})
        self._liwan_notify_safely()
        self._liwan_checkpoint()

    def _liwan_notify_safely(self):
        """The bell is a courtesy: if it fails the job keeps its state and the failure is logged."""
        try:
            with self.env.cr.savepoint():
                self._liwan_notify_outcome()
        except Exception:
            _logger.exception('tenant export %s: the notification could not be sent', self.id)

    @api.model
    def _liwan_tenant_name(self):
        return self.env['liwan.entitlement.service']._liwan_profile().root_company_id.name

    @api.model
    def _liwan_software_version(self):
        module_row = self.env['ir.module.module'].search([('name', '=', 'liwan_api')], limit=1)
        return {'odoo': release.version, 'liwan': module_row.latest_version or ''}

    def _liwan_notify_outcome(self):
        """Tell the requester how the export ended; the notification service (a shared service above this addon) implements it."""
