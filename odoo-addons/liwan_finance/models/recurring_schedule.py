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
            if not (self._liwan_schedule_metadata_write(vals) or is_marked_write(self, _SCHEDULE, {_HOLD, _ANCHOR, _AUTHOR}, vals)):
                raise AccessError(self.env._('Schedule metadata is managed by Finance.'))
        if vals.get('auto_post', 'no') != 'no':
            control.lock_documents(self)
            for move in self:
                control.check_schedule(move, vals['auto_post'])
            # Changing the interval of a running series must not replace its accountable author.
            starting = self.filtered(lambda move: move.auto_post == 'no')
            if starting:
                starting._liwan_schedule_write({_AUTHOR: self.env.uid})
            return {**vals, _HOLD: False}
        return vals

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

    def _copy_recurring_entries(self):
        # CE sets the source's own origin and carries it to the new draft. Only this operation may do so.
        with marked(self.env, {_RECURRING: self.ids}):
            for move in self:
                first = not move.auto_post_origin_id
                origin_date = move.date
                super(AccountMove, move)._copy_recurring_entries()
                if first and move.auto_post_origin_id == move and not move.liwan_recurring_anchor_date:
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
            if not self.currency_id.is_zero(self.amount_tax):
                return 'hold', 'supplier_invoice_required'
            if locked or target > fields.Date.context_today(self) or (target != self.date and self.liwan_approval_request_id):
                return 'hold', 'period_locked'
            if target != self.date:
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

    def _liwan_hold_schedule(self, reason, detail='', *, copy=True):
        control.lock(self)
        if copy and self.auto_post in PERIODIC and self.env['liwan.finance.settings']._liwan_module_enabled('recurring', self.company_id):
            self._copy_recurring_entries()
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
        posted = self.with_context(skip_recurring_copy=True, _liwan_anchor=_ANCHORED, _liwan_scheduled_date=old)._post()
        if self not in posted:
            raise PostingRefused(self.env._('Review the scheduled posting.'), 'period_locked')
        if self.date != old:
            self.env['liwan.finance.audit.event']._liwan_log('recurring_redated', self, outcome=f'{old}>{self.date}')
        return posted

    def _liwan_remember_anchor(self):
        # Inside the checked post, not a further exception to the approval freeze.
        if (self.env.context.get('_liwan_anchor') is _ANCHORED and self.auto_post_origin_id == self
                and not self.liwan_recurring_anchor_date):
            self._liwan_schedule_write({_ANCHOR: self.env.context['_liwan_scheduled_date']})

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
        for move in self.with_context(_liwan_scheduled=None):
            detail = html2plaintext(move.message_ids[:1].body or '').strip()[:200]
            try:
                with self.env.cr.savepoint():
                    control.lock_documents(move)
                    verdict, reason = move._liwan_schedule_verdict()
                    move._liwan_hold_schedule(reason if verdict == 'hold' else 'posting_failed', detail)
            except Exception:
                _logger.exception('Could not continue recurring document %s after a posting failure', move.id)
                try:
                    with self.env.cr.savepoint():
                        move._liwan_hold_schedule('posting_failed', detail, copy=False)
                except Exception:
                    _logger.exception('Fallback hold failed for recurring document %s; marking held directly', move.id)
                    move._liwan_schedule_write({'auto_post': 'no', _HOLD: 'posting_failed'})
        return True
