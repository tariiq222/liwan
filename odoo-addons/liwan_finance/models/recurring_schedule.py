# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""CE owns both the recurrence calendar and the cron. Finance decides each due occurrence."""
import logging

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import html2plaintext

from . import approval_control as control
from .notification_types import DOCUMENTS, notify_hold
from .posting_gate import (
    PostingRefused,
    accounting_date,
    is_period_locked,
    zatca_blocks_posting,
)
from .posting_source import source_managed
from .vendor_withholding import mode_for, move_issue, move_missing
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_core.models.protected_write import is_marked_write, marked

_logger = logging.getLogger(__name__)
_RECURRING = 'liwan.finance.recurring'
_SCHEDULE = 'liwan.finance.schedule'
_SCHEDULED = object()
_ANCHORED = object()
_AUTHOR = 'liwan_recurring_author_id'
_ANCHOR = 'liwan_recurring_anchor_date'
_ORIGIN = 'auto_post_origin_id'
_HOLD = 'liwan_hold_reason'
_PROTECTED = {_AUTHOR, _ORIGIN, _HOLD, _ANCHOR}
PERIODIC = ('monthly', 'quarterly', 'yearly')
HOLD_REASONS = [
    ('period_locked', 'The period is locked.'), ('approval_required', 'Approval is required.'),
    ('approval_stale', 'The approval needs to be renewed.'), ('approved_invoice_too_old', 'The approved invoice is too old.'),
    ('poster_required', 'An independent poster is required.'), ('author_unauthorized', 'The scheduler no longer has posting rights.'),
    ('invoice_date_past', 'Check the invoice issue date.'), ('zatca_not_onboarded', 'Complete ZATCA onboarding.'),
    ('supplier_invoice_required', 'Check the supplier tax invoice.'), ('feature_not_included', 'Finance is unavailable.'),
    ('module_disabled', 'Recurring entries are disabled.'), ('posting_failed', 'Automatic posting failed.'),
    ('missing_exchange_rate', 'Enter the exchange rate for the document date.'),
    ('withholding_invalid', 'Correct the withholding tax of the bill lines.'),
    ('withholding_required', 'Add the withholding tax to the service lines.'),
]


class AccountMove(models.Model):
    _inherit = 'account.move'

    liwan_recurring_author_id = fields.Many2one('res.users', readonly=True, copy=False, index='btree_not_null')
    liwan_hold_reason = fields.Selection(HOLD_REASONS, readonly=True, copy=False, index='btree_not_null')
    # Only on a series origin whose actual posting date can diverge from the scheduled date.
    liwan_recurring_anchor_date = fields.Date(readonly=True, copy=False)

    def _liwan_schedulable(self):
        self.ensure_one()
        if self.move_type not in DOCUMENTS or self._liwan_posting_kind().name != DOCUMENTS[self.move_type]:
            return False
        if self.debit_origin_id or self.reversed_entry_id or source_managed(self):
            return False
        return self.move_type != 'entry' or not (
            self.statement_line_id or self.tax_cash_basis_origin_move_id or self.exchange_diff_partial_ids
            or self._liwan_is_asset_linked_entry()
        )

    def _liwan_require_schedulable(self):
        if not self._liwan_schedulable():
            raise PostingRefused(self.env._('This document cannot be scheduled.'), 'not_schedulable')

    def _liwan_recurring_copy(self):
        return bool(self.env.cr.precommit.data.get(_RECURRING) and self.auto_post_origin_id and self.auto_post_origin_id != self)

    def _liwan_prepare_schedule_create(self, vals):
        context = self.env.context
        copying = self.env.cr.precommit.data.get(_RECURRING)
        if (any('default_' + field in context for field in _PROTECTED)
                or (_PROTECTED - ({_ORIGIN, _AUTHOR} if copying else set())) & vals.keys()):
            raise AccessError(self.env._('Schedule metadata is managed by Finance.'))
        if not copying and vals.get('auto_post', context.get('default_auto_post', 'no')) != 'no':
            vals[_AUTHOR] = self.env.uid

    def _liwan_has_recurring_copies(self):
        if not self.ids:
            return False
        return bool(self.env['account.move'].search_count([
            ('auto_post_origin_id', 'in', self.ids), ('id', 'not in', self.ids),
        ], limit=1))

    def _liwan_schedule_metadata_write(self, vals):
        return (is_marked_write(self, _RECURRING, {_ORIGIN, _ANCHOR}, vals)
                or (vals.get('auto_post') == 'no' and is_marked_write(self, _SCHEDULE, {'auto_post', _HOLD}, vals)))

    def _liwan_prepare_schedule_write(self, vals):
        if _PROTECTED & vals.keys():
            if not (self._liwan_schedule_metadata_write(vals) or is_marked_write(self, _SCHEDULE, {_HOLD, _AUTHOR}, vals)):
                raise AccessError(self.env._('Schedule metadata is managed by Finance.'))
        if vals.get('auto_post', 'no') != 'no':
            control.lock_documents(self)
            for move in self:
                control.check_schedule(move, vals['auto_post'])
            # Changing the interval of a running series must not replace its accountable author.
            starting = self.filtered(lambda move: move.auto_post == 'no')
            system = starting.filtered(lambda move: move._liwan_system_scheduled())
            if starting - system:
                (starting - system)._liwan_schedule_write({_AUTHOR: self.env.uid})
            if system:
                system._liwan_schedule_write({_AUTHOR: self.env.ref('base.user_root').id})
            return {**vals, _HOLD: False}
        return vals

    def _liwan_system_scheduled(self):
        """Whether the system, not the user whose action led to it, schedules this document (an addon adds its own)."""
        self.ensure_one()
        return False

    def _liwan_schedule_write(self, values):
        with marked(self.env, {_SCHEDULE: self.ids}):
            self.write(values)

    def _liwan_clear_hold(self):
        if self:
            self._liwan_schedule_write({_HOLD: False})

    def _liwan_stop_schedule(self, outcome):
        self.ensure_one()
        if self.auto_post != 'no':
            self._liwan_schedule_write({'auto_post': 'no'})
            self.env['liwan.finance.audit.event']._liwan_log('schedule_cleared', self, fields_written=('auto_post',), outcome=outcome)

    def _liwan_newest_occurrences(self):
        """The scheduled drafts of a running series with no later occurrence. Their origin is removed with them (this
        includes an origin itself, with or without occurrences) or they belong to no series: nothing continues."""
        return self.filtered(lambda move: (
            move.state == 'draft' and move.auto_post in PERIODIC and move.auto_post_origin_id
            and move.auto_post_origin_id not in self and move._liwan_schedulable()
            and not self.search_count([
                ('auto_post_origin_id', '=', move.auto_post_origin_id.id), ('date', '>', move.date), ('id', '!=', move.id),
            ], limit=1)
        ))

    def _liwan_skip_occurrences(self):
        """Removing the newest scheduled draft skips that occurrence: the next one is created first, on the same calendar
        and with the same author. Only stopping the schedule ends a series."""
        for move in self:
            with marked(self.env, {_RECURRING: move.ids}):
                day = move._apply_delta_recurring_entries(move.date, move.auto_post_origin_id.date, move.auto_post)
            if move.auto_post_until and day > move.auto_post_until:
                continue  # the series ends with this occurrence anyway
            control.lock_documents(move)  # a concurrent removal of the same draft gets 409 conflict
            try:
                with self.env.cr.savepoint():
                    move._copy_recurring_entries()
            except UserError as error:
                if isinstance(error, LiwanAccessRule) and error.code == 'conflict':
                    raise
                raise PostingRefused(self.env._('Stop the schedule before removing its latest occurrence.'),
                                     'schedule_stop_required', 'auto_post') from error
            following = self.search([('auto_post_origin_id', '=', move.auto_post_origin_id.id), ('date', '=', day)], limit=1)
            if not following:
                raise PostingRefused(self.env._('Stop the schedule before removing its latest occurrence.'),
                                     'schedule_stop_required', 'auto_post')
            self.env['liwan.finance.audit.event']._liwan_log(
                'recurring_skipped', move, fields_written=('auto_post',), outcome=f'next:{following.id}',
            )

    def unlink(self):
        newest = self._liwan_newest_occurrences()
        if not newest:
            return super().unlink()
        with self.env.cr.savepoint():
            newest._liwan_skip_occurrences()
            return super().unlink()

    def button_cancel(self):
        newest = self._liwan_newest_occurrences()
        if not newest:
            return super().button_cancel()
        with self.env.cr.savepoint():
            newest._liwan_skip_occurrences()
            return super().button_cancel()

    def _liwan_kept_series(self):
        return self.filtered(lambda move: move.auto_post_origin_id and move._liwan_schedulable())

    def _unlink_next_draft_auto_post_moves(self):
        # CE deletes the next draft of the series when an occurrence is reset. That draft may be held, frozen under an
        # approval or already due, and deleting it ends the series silently. Finance keeps it; ``button_draft`` stops the
        # reset occurrence instead, so posting it again neither copies again nor computes a date from a re-dated post.
        return super(AccountMove, self - self._liwan_kept_series())._unlink_next_draft_auto_post_moves()

    def button_draft(self):
        kept = self._liwan_kept_series().filtered(lambda move: move.auto_post in PERIODIC)
        result = super().button_draft()
        for move in kept:
            move._liwan_stop_schedule('reset_to_draft')
        return result

    def _copy_recurring_entries(self):
        # CE sets the source's own origin and carries it to the new draft. Only this operation may do so.
        with marked(self.env, {_RECURRING: self.ids}):
            for move in self:
                origin_date = move.date
                super(AccountMove, move)._copy_recurring_entries()
                if move.auto_post_origin_id == move and not move.liwan_recurring_anchor_date:
                    move.write({_ANCHOR: origin_date})

    def _get_fields_to_copy_recurring_entries(self, values):
        values = super()._get_fields_to_copy_recurring_entries(values)
        values[_AUTHOR] = self.liwan_recurring_author_id.id
        return values

    @api.model
    def _apply_delta_recurring_entries(self, date, date_origin, period):
        # CE consults the origin again on *every* subsequent copy, including for invoice_date.
        if self and self.env.cr.precommit.data.get(_RECURRING):
            origin = self.auto_post_origin_id
            if origin.liwan_recurring_anchor_date and (date_origin == origin.date or self.move_type == 'out_invoice'):
                date_origin = origin.liwan_recurring_anchor_date
        return super()._apply_delta_recurring_entries(date, date_origin, period)

    def _liwan_author_allowed(self, kind):
        author = self.liwan_recurring_author_id
        if author == self.env.ref('base.user_root'):
            return True  # base.user_root is deliberately inactive.
        if not author or not author.active:
            return False
        if not kind.policy:
            return True
        try:
            control.check_post_right(self.with_user(author).with_company(self.company_id), kind.family)
        except (AccessError, LiwanAccessRule):
            return False
        return True

    def _liwan_rate_missing(self):
        """Whether no rate exists on or before the date CE converts at (the invoice date, else the date).

        Without one CE converts at the earliest later rate, and only without any rate at 1.0: neither is the rate of
        the document's own date.
        """
        company = self.company_id
        if self.currency_id == company.currency_id:
            return False
        return not self.env['res.currency.rate'].search_count([
            ('currency_id', '=', self.currency_id.id), ('company_id', 'in', (False, company.root_id.id)),
            ('name', '<=', self.invoice_date or self.date), ('rate', '>', 0),
        ], limit=1)

    def _liwan_schedule_verdict(self):
        self.ensure_one()
        company = self.company_id
        settings = self.env['liwan.finance.settings']
        if not self.env['liwan.entitlement.service'].with_company(company)._liwan_feature_write('finance.enabled'):
            return 'hold', 'feature_not_included'
        if self.auto_post in PERIODIC and not settings._liwan_module_enabled('recurring', company):
            return 'hold', 'module_disabled'
        kind = self._liwan_posting_kind()
        if not self._liwan_author_allowed(kind):
            return 'hold', 'author_unauthorized'
        if kind.policy:
            try:
                policy = control.policy(self)
                if control.enabled(self):
                    if policy.segregation != 'off':
                        return 'hold', 'poster_required'
                    reason = control.post_block(self)
                    if reason:
                        return 'hold', reason
            except PostingRefused:
                return 'hold', 'approval_required'
        if self._liwan_rate_missing():
            return 'hold', 'missing_exchange_rate'
        tax = self._affect_tax_report()
        target = accounting_date(self)
        locked = is_period_locked(target, self.journal_id, tax, company=company)
        if self.move_type == 'out_invoice':
            if locked or is_period_locked(self.date, self.journal_id, tax, company=company) or (
                control.rewrite_date(self) and is_period_locked(control.posting_day(self), self.journal_id, tax, company=company)
            ):
                return 'hold', 'period_locked'
            if self.invoice_date != control.posting_day(self) and not control.rewrite_date(self):
                return 'hold', 'invoice_date_past'
            if zatca_blocks_posting(self):
                return 'hold', 'zatca_not_onboarded'
            if self.invoice_date != control.posting_day(self):
                return 'post_anchored', None
        elif self.move_type == 'in_invoice':
            # Rechecked when it posts, not when it was scheduled: a wrong selection would be refused, and under enforce a
            # service line of a vendor flagged non-resident since then could not be paid once the bill is posted.
            if move_issue(self):
                return 'hold', 'withholding_invalid'
            if mode_for(company) == 'enforce' and move_missing(self):
                return 'hold', 'withholding_required'
            # Self-assessed (reverse charge) VAT nets to zero yet still claims input VAT, which needs the supplier's evidence.
            if not self.currency_id.is_zero(self.amount_tax) or self.line_ids.filtered('tax_line_id'):
                return 'hold', 'supplier_invoice_required'
            date_locked = is_period_locked(self.date, self.journal_id, tax, company=company)
            if locked or (date_locked and (
                settings._liwan_choice('locked_bill_date', company) != 'first_open_period'
                or target > fields.Date.context_today(self)
                or self.liwan_approval_request_id
            )):
                return 'hold', 'period_locked'
            if date_locked:
                return 'post_anchored', None
        elif locked and not kind.system:
            if (kind.name == 'entry' and not self.liwan_approval_request_id
                    and settings._liwan_choice('recurring_on_lock', company) == 'next_open_day'):
                day = self._get_accounting_date(self.date, tax)
                if day <= fields.Date.context_today(self) and not is_period_locked(day, self.journal_id, tax, company=company):
                    return 'post_anchored', day
            return 'hold', 'period_locked'
        return 'post', None

    def _liwan_require_unattended(self):
        verdict, reason = self._liwan_schedule_verdict()
        if verdict == 'post' or (verdict == 'post_anchored' and self.env.context.get('_liwan_anchor') is _ANCHORED):
            return
        raise PostingRefused(self.env._('Review the scheduled posting.'), reason if verdict == 'hold' else 'period_locked', 'auto_post')

    def _liwan_log_scheduled_post(self):
        self.env['liwan.finance.audit.event']._liwan_log('scheduled_posted', self, outcome=f'author:{self.liwan_recurring_author_id.id}')

    def _liwan_pin_series(self):
        """Record the series and its calendar day without copying, so a later reschedule resumes on that calendar."""
        origin = self.auto_post_origin_id or self
        with marked(self.env, {_RECURRING: (self | origin).ids}):
            if not self.auto_post_origin_id:
                self.write({_ORIGIN: self.id})
            if not origin.liwan_recurring_anchor_date:
                origin.write({_ANCHOR: origin.date})

    def _liwan_hold_schedule(self, reason, detail='', *, copy=True):
        control.lock(self)
        if self.auto_post in PERIODIC:
            if copy and self.env['liwan.finance.settings']._liwan_module_enabled('recurring', self.company_id):
                self._copy_recurring_entries()
            else:
                self._liwan_pin_series()
        self._liwan_schedule_write({'auto_post': 'no', _HOLD: reason})
        self.env['liwan.finance.audit.event']._liwan_log(
            'recurring_held', self, fields_written=('auto_post', _HOLD), outcome=f'{reason}: {detail[:200]}' if detail else reason,
        )
        try:
            with self.env.cr.savepoint():
                notify_hold(self, detail)
        except (UserError, LiwanAccessRule):
            _logger.exception('Could not notify recipients about held document %s', self.id)

    def _liwan_post_anchored(self, day):
        old = self.date
        if self.auto_post in PERIODIC:
            self._copy_recurring_entries()
        if day:
            self.write({'date': day})
        posted = self.with_context(skip_recurring_copy=True, _liwan_anchor=_ANCHORED)._post()
        if self not in posted:
            raise PostingRefused(self.env._('Review the scheduled posting.'), 'period_locked')
        if self.date != old:
            self.env['liwan.finance.audit.event']._liwan_log('recurring_redated', self, outcome=f'{old}>{self.date}')
        return posted

    def _autopost_draft_entries(self, batch_size=100):
        return super(AccountMove, self.with_context(_liwan_scheduled=_SCHEDULED))._autopost_draft_entries(batch_size)

    def _liwan_scheduled_batch(self):
        return self.env.context.get('_liwan_scheduled') is _SCHEDULED

    def _liwan_post_scheduled_batch(self):
        # Partition CE's actual selection, not another search: overdue copies must wait until the next run.
        batch = self.with_context(_liwan_scheduled=None)
        today = fields.Date.context_today(self)
        posted = ready = batch.browse()
        try:
            with self.env.cr.savepoint():
                for move in batch.sorted('id'):
                    try:
                        control.lock_policies(move.company_id)
                        if not move.try_lock_for_update() or move.state != 'draft' or move.auto_post == 'no' or move.date > today:
                            continue
                        control.lock_documents(move)
                    except LiwanAccessRule as error:
                        if error.code == 'conflict':
                            continue
                        raise
                    verdict, value = move._liwan_schedule_verdict()
                    if verdict == 'hold':
                        move._liwan_hold_schedule(value)
                    elif verdict == 'post_anchored':
                        posted |= move._liwan_post_anchored(value)
                    else:
                        ready |= move
                if ready:
                    posted |= ready._post()
        except LiwanAccessRule as error:
            raise UserError(str(error)) from error
        return posted.with_env(self.env)

    def _liwan_cron_drop(self, vals):
        return (self._liwan_scheduled_batch() and vals == {'auto_post': 'no'} and self
                and all(m.state == 'draft' and m.auto_post != 'no' for m in self))

    def _liwan_recover_schedule(self):
        # CE's single-record fallback has rolled back the failed post and just logged its error.
        # A busy row keeps its schedule for the next run. Any other failure to continue the series still holds the
        # document visibly (without the next occurrence); only when even that fails does it stay scheduled.
        for move in self.with_context(_liwan_scheduled=None):
            detail = html2plaintext(move.message_ids[:1].body or '').strip()[:200]
            try:
                with self.env.cr.savepoint():
                    control.lock_documents(move)
                    verdict, reason = move._liwan_schedule_verdict()
                    move._liwan_hold_schedule(reason if verdict == 'hold' else 'posting_failed', detail)
            except LiwanAccessRule as error:
                if error.code == 'conflict':
                    _logger.info('Recurring document %s is busy; it stays scheduled for the next run', move.id)
                    continue
                _logger.exception('Could not continue recurring document %s; holding it without its next occurrence', move.id)
                move._liwan_hold_without_copy(detail)
            except Exception:
                _logger.exception('Could not continue recurring document %s; holding it without its next occurrence', move.id)
                move._liwan_hold_without_copy(detail)
        return True

    def _liwan_hold_without_copy(self, detail):
        try:
            with self.env.cr.savepoint():
                self._liwan_hold_schedule('posting_failed', detail, copy=False)
        except Exception:
            _logger.exception('Could not hold recurring document %s; it stays scheduled for the next run', self.id)
