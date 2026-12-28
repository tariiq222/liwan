# Part of Odoo. See LICENSE file for full copyright and licensing details.
import logging

import psycopg2

from odoo import api, models
from odoo.exceptions import AccessError, MissingError
from odoo.fields import Domain

from . import storage_ledger
from .entitlement_service_seats import BRANCH_LIMIT, USER_LIMIT
from .read_only_guard import _owner_path
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

_logger = logging.getLogger(__name__)
STORAGE_LIMIT = 'storage.limit_mb'
BYTES_PER_MIB = 1048576
STORAGE_FLAG = 'liwan_over_storage_limit'
STORAGE_METADATA = ('file_size', 'type', 'res_model', 'res_field', 'res_id', 'url', 'public', 'mimetype', 'create_uid', STORAGE_FLAG)
PLAN_KEY = 'liwan_platform.storage_plan'
STORAGE_BATCH_SIZE = 250
NO_STORAGE_CHANGES = (frozenset(), frozenset(), frozenset(), 0)


class LiwanEntitlementStorage(models.AbstractModel):
    _inherit = 'liwan.entitlement.service'

    @api.model
    def _liwan_invalidate_storage_plan(self):
        self.env.cr.cache.pop(PLAN_KEY, None)

    @api.model
    def _liwan_storage_plan(self):
        """One allocation per transaction snapshot and effective storage limit.

        Files in the first element are counted above the limit; they stay readable and downloadable.
        """
        limit = self._liwan_limit_value(STORAGE_LIMIT)
        if limit is not None and (type(limit) is not int or limit < 0):
            msg = 'tenant_configuration_invalid'
            raise LiwanAccessRule(msg, 'tenant storage limit is invalid', status=503)
        cache = self.env.cr.cache
        cached = cache.get(PLAN_KEY)
        if cached is None or cached[0] != limit:
            cached = (limit, *self._liwan_scan_storage_plan(limit))
            cache[PLAN_KEY] = cached
        return cached[1:]

    @api.model
    def _liwan_storage_used(self):
        """Stored bytes as this transaction sees them: every committed change and its own."""
        return storage_ledger.total(self.env.cr)

    @api.model
    def _liwan_count_storage_bytes(self):
        """Bytes of every binary attachment, read from the attachment table. Claims and usage read ``_liwan_storage_used``."""
        self.env['ir.attachment'].flush_model(['type', 'file_size'])
        return storage_ledger.sums(self.env.cr)[1]

    @api.model
    def _liwan_record_storage(self, delta_bytes):
        """Record a change of the stored bytes with this transaction, without a limit check: freed bytes and generated assets."""
        storage_ledger.record(self.env.cr, delta_bytes)

    @api.model
    def _liwan_reserve_storage(self, delta_bytes, limit_bytes):
        """Hold ``delta_bytes`` for this transaction before the content is written.

        Returns the usage before the claim, or None when the claim does not fit. A total that refuses is recounted first:
        paths that bypass the attachment hooks (stock asset bundles delete the previous bundle by SQL) can leave it too high,
        and an upload that fits must not wait for the daily recount.
        """
        with storage_ledger.ledger_writer(self.env) as cr:
            own_cursor = cr is not self.env.cr
            owner_xid, own_bytes = storage_ledger.own_net(self.env.cr)
            used = own_bytes + storage_ledger.used_by_others(cr, owner_xid)
            if used + delta_bytes > limit_bytes:
                if own_cursor:
                    storage_ledger.recount(cr)
                else:
                    self._liwan_recount_storage()
                    owner_xid, own_bytes = storage_ledger.own_net(self.env.cr)
                used = own_bytes + storage_ledger.used_by_others(cr, owner_xid)
                if used + delta_bytes > limit_bytes:
                    return None
            if own_cursor:
                storage_ledger.reserve(cr, owner_xid, own_bytes + delta_bytes)
            return used

    @api.model
    def _liwan_recount_storage(self):
        """Correct the total from the attachment table inside this transaction and return ``(old, new)`` bytes.

        For an install, a migration and tests, where nothing else writes: two transactions correcting the same drift would
        both record it. A running server recounts through ``_liwan_recount_and_settle_storage`` or a refused claim, which
        take the ledger lock.
        """
        self.env['ir.attachment'].flush_model(['type', 'file_size'])
        self._liwan_invalidate_storage_plan()
        return storage_ledger.recount(self.env.cr)

    @api.model
    def _liwan_recount_and_settle_storage(self, *, fold=False):
        """Recount the committed attachments on a cursor of its own, then settle the over-limit flags on another.

        The settle writes attachment rows, so it starts after the ledger lock is released, on a snapshot that holds the
        recounted total. ``fold`` also merges the committed entries into one row.
        """
        with storage_ledger.ledger_writer(self.env) as cr:
            own_cursor = cr is not self.env.cr
            if own_cursor:
                storage_ledger.recount(cr)
                if fold:
                    storage_ledger.fold(cr)
        if not own_cursor:
            self._liwan_recount_storage()
            self._liwan_settle_storage()
            return
        with self.env.registry.cursor() as cr:
            self.with_env(self.env(cr=cr))._liwan_settle_storage()

    @api.model
    def _liwan_recount_after_commit(self):
        """The postcommit recount of a replaced asset bundle. The request is already committed, so a failure only leaves
        the total too high until a refused claim or the daily cron recounts it."""
        try:
            self._liwan_recount_and_settle_storage()
        except (psycopg2.Error, LiwanAccessRule) as error:
            _logger.warning('storage recount after an asset change failed: %s', type(error).__name__)

    @api.model
    def _liwan_storage_unchanged(self, limit, attachments_sudo):
        """True when no attachment flag can change, decided without reading attachments.

        The stored total fits the limit (or there is none) and no attachment is flagged, so the plan is empty.
        """
        if limit is not None and self._liwan_storage_used() > limit * BYTES_PER_MIB:
            return False
        return not attachments_sudo.search_fetch([(STORAGE_FLAG, '=', True)], ['id'], limit=1)

    @api.model
    def _liwan_scan_storage_plan(self, limit):
        # The global quota includes files hidden by parent or company rules. This search reads metadata only.
        attachments_sudo = self.env['ir.attachment'].sudo().with_context(skip_res_field_check=True)
        if self._liwan_storage_unchanged(limit, attachments_sudo):
            return NO_STORAGE_CHANGES
        flagged_domain = Domain(STORAGE_FLAG, '=', True)
        binary = Domain('type', '=', 'binary') & Domain('file_size', '>', 0)
        tracked = flagged_domain if limit is None else flagged_domain | binary
        company_partners = self.env['res.company']._liwan_company_partner_ids() if limit is not None else set()
        available = limit * BYTES_PER_MIB if limit is not None else 0
        candidates = []
        flagged = set()
        after = Domain.TRUE
        while True:
            rows = attachments_sudo.search_fetch(
                tracked & after, STORAGE_METADATA + ('create_date',),
                order='create_date, id', limit=STORAGE_BATCH_SIZE,
            )
            for row in rows:
                if row.liwan_over_storage_limit:
                    flagged.add(row.id)
                if limit is None or row.type != 'binary' or not row.file_size:
                    continue
                if row._liwan_storage_system_file(company_partners):
                    available -= row.file_size
                else:
                    candidates.append((row.id, row.file_size))
            if len(rows) < STORAGE_BATCH_SIZE:
                break
            last = rows[-1]
            same_date = Domain('create_date', '=', last.create_date) & Domain('id', '>', last.id)
            after = same_date
            if last.create_date:
                after |= Domain('create_date', '>', last.create_date) | Domain('create_date', '=', False)

        over_limit = set()
        over_limit_bytes = 0
        for row_id, size in candidates:
            available -= size
            if available < 0:
                over_limit.add(row_id)
                over_limit_bytes += size
        return frozenset(over_limit), frozenset(over_limit - flagged), frozenset(flagged - over_limit), over_limit_bytes

    @api.model
    def _liwan_storage_inventory(self, limit, offset, *, over_limit):
        """Return only attachments and owning records the current company can read."""
        company = self.env.company
        Attachment = self.env['ir.attachment'].with_context(allowed_company_ids=[company.id])
        domain = [
            ('company_id', '=', company.id), ('type', '=', 'binary'), ('file_size', '>', 0),
            # Keep native field-backed attachments out of the customer inventory. Their
            # owners may grant an attachment record read without exposing the underlying field.
            ('res_field', '=', False),
        ]
        projected = self._liwan_storage_plan()[0] if self._liwan_post_trial_due() else None
        if projected is None and over_limit is not None:
            domain.append((STORAGE_FLAG, '=', over_limit))
        company_partners = self.env['res.company']._liwan_company_partner_ids()
        visible = []
        total = 0
        batch_size = 200
        after_id = None
        while True:
            batch_domain = domain + [('id', '<', after_id)] if after_id is not None else domain
            batch = Attachment.search_fetch(
                batch_domain, STORAGE_METADATA + ('name', 'create_date'), limit=batch_size, order='id desc',
            )
            for row in batch:
                is_over_limit = row.liwan_over_storage_limit if projected is None else row.id in projected
                if over_limit is not None and is_over_limit != over_limit:
                    continue
                if not self._liwan_storage_inventory_visible(row, company, company_partners):
                    continue
                if offset <= total < offset + limit:
                    visible.append((row, is_over_limit))
                total += 1
            if len(batch) < batch_size:
                return visible, total
            after_id = batch[-1].id

    @api.model
    def _liwan_storage_inventory_visible(self, attachment, company, company_partners):
        try:
            if attachment._liwan_storage_system_file(company_partners):
                return False
            if not attachment.res_id:
                return attachment.create_uid == attachment.env.user and bool(attachment.read(['id']))
            if attachment.res_model not in attachment.env:
                return False
            parent = attachment.env[attachment.res_model].browse(attachment.res_id).exists()
            if not parent:
                return False
            parent.check_access('read')
            if parent._name == 'res.company':
                owner = parent
            else:
                path = _owner_path(parent)
                owner = parent.mapped(path) if path else False
            if owner and owner != company:
                return False
            # App-specific read overrides (notably canonical DMS file checks) still run.
            return bool(attachment.read(['id']))
        except (AccessError, MissingError):
            return False

    @api.model
    def _liwan_settle_storage(self):
        _over_limit, mark, clear, _bytes = self._liwan_storage_plan()
        Attachment = self.env['ir.attachment']
        self._liwan_write_flags(Attachment.browse(mark), {STORAGE_FLAG: True})
        self._liwan_write_flags(Attachment.browse(clear), {STORAGE_FLAG: False})
        return bool(mark or clear)

    @api.model
    def _liwan_excess_capabilities(self):
        return frozenset({USER_LIMIT, BRANCH_LIMIT, STORAGE_LIMIT})

    @api.model
    def _liwan_excess_is_settled(self):
        if self._liwan_post_trial_due() or any(
            limit is not None and (type(limit) is not int or limit < 0)
            for limit in (self._liwan_limit_value(key) for key in self._liwan_excess_capabilities())
        ):
            return False
        _over_limit, mark, clear, _bytes = self._liwan_storage_plan()
        users = self._liwan_user_flag_changes()
        branches = self._liwan_branch_flag_changes()
        return not (mark or clear or any(users) or any(branches))

    @api.model
    def _liwan_over_limit_storage_bytes(self):
        return self._liwan_storage_plan()[3]

    @api.model
    def _liwan_excess_counts(self):
        counts = super()._liwan_excess_counts()
        over_limit_bytes = self._liwan_over_limit_storage_bytes()
        return {**counts, STORAGE_LIMIT: -(-over_limit_bytes // BYTES_PER_MIB)}
