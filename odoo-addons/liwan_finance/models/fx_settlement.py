# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Only the FX service may create or match carrying-value adjustments."""
import logging
from collections import defaultdict

from odoo import api, fields, models

from . import fx_basis as basis
from .approval_control import is_posting, lock
from .fx_revaluation import FX, LINE, authorized, fence, operation
from .posting_gate import PostingKind, PostingRefused
from .recurring_schedule import _SCHEDULE
from .setup_service import exchange_record
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_core.models.protected_write import is_marked_write

_logger = logging.getLogger(__name__)

MOVE_FIELDS = {'liwan_fx_role', 'liwan_fx_revaluation_id', 'liwan_fx_partial_id'}
# The only fields of a pending reversal that the scheduled-posting machinery may write, and only as the cron's root.
HOLD_FIELDS = {'auto_post', 'liwan_hold_reason', 'liwan_recurring_author_id'}
# A reversal that keeps failing to post is tried again after 1, 2, 4 and then every 7 days, not on every run.
RETRY_CAP_DAYS = 7


def refuse(env):
    raise PostingRefused(env._('Manage this entry through its currency revaluation.'), 'fx_revaluation_managed')


def guard(moves):
    if not authorized(moves.env) and any(move.liwan_fx_role and not is_posting(move) for move in moves):
        refuse(moves.env)


def is_system_hold(moves, vals):
    """The cron's own drop, hold or re-arm of a pending reversal: root, under the schedule marker, on these fields only."""
    env = moves.env
    return env.user == env.ref('base.user_root') and (
        vals == {'auto_post': 'no'} or is_marked_write(moves, _SCHEDULE, HOLD_FIELDS, vals)
    )


def match_positions(lines):
    for company, group in lines.grouped('company_id').items():
        items = group.liwan_fx_line_id.item_id
        if not items:
            continue
        open_lines = basis.outstanding(company, items.ids).filtered(lambda line: line.parent_state == 'posted' and not line.reconciled)
        for position in open_lines.grouped(lambda line: basis.key(line.liwan_fx_line_id)).values():
            if len(position) > 1 and company.currency_id.is_zero(sum(position.mapped('amount_residual'))):
                with operation(position.env):
                    position.with_context(no_exchange_difference=True, no_cash_basis=True).reconcile()


def partials(items):
    return items.matched_debit_ids | items.matched_credit_ids


def exchange_date(company, day):
    journal = exchange_record(company, 'currency_exchange_journal_id')
    return journal.with_context(move_date=day).accounting_date if journal else day


def sync_releases(items, *, replay=False, created=None):
    """Sync each partial separately so removing one settlement can undo just its share.

    A backdated run must catch up with partials already on the books. Replaying takes
    credit for any releases already made against an older basis for the same item.
    """
    created = created or items.env['account.partial.reconcile']
    for company, group in items.grouped('company_id').items():
        evidence = items.env[LINE].search([
            ('company_id', '=', company.id), ('item_id', 'in', group.ids), ('run_id.state', '=', 'posted'),
        ], order='id desc')
        if not evidence:
            continue
        rows = basis.outstanding(company, group.ids)
        lock(rows)
        by_item = rows.grouped(lambda line: line.liwan_fx_line_id.item_id.id)
        for item, history in evidence.grouped('item_id').items():
            last = history[0]
            if last.run_id.reversal != 'none':
                continue
            _sync_item(last, by_item.get(item.id, items.browse()), replay, created)


def _sync_item(last, rows, replay, created):
    item, run, company = last.item_id, last.run_id, last.company_id
    currency = company.currency_id
    matches = partials(item).sorted(lambda p: (p.max_date, p.id))
    if not matches:
        return
    outstanding = sum(rows.mapped('balance'))
    later = matches.filtered(lambda p: p.max_date > run.date)
    added = matches & created
    if not later and replay:
        return
    # Include backdated settlements entered after the run; its changed basis also blocks locking.
    events = (later | added).sorted(lambda p: (p.max_date, p.id)) or matches[-1:]
    released = defaultdict(float)
    for row in rows:
        if row.move_id.liwan_fx_partial_id in events and row.move_id.liwan_fx_revaluation_id.state == 'posted':
            released[row.move_id.liwan_fx_partial_id.id] += row.balance
    outstanding -= sum(released.values())
    residual = item.amount_residual_currency
    targets = {}
    for partial in reversed(events):
        targets[partial.id] = basis.money(currency, last.target * residual / last.residual_currency)
        residual += partial.debit_amount_currency if partial.debit_move_id == item else -partial.credit_amount_currency
    for partial in events:
        outstanding += released[partial.id]
        change = basis.money(currency, targets[partial.id] - outstanding)
        if change:
            run._liwan_book('release', exchange_date(company, partial.max_date), [(last, change)], partial)
            outstanding += change


class FxMove(models.Model):
    _inherit = 'account.move'

    liwan_fx_role = fields.Selection([
        ('revaluation', 'Revaluation'), ('reversal', 'Reversal'), ('release', 'Release'), ('cancellation', 'Cancellation'),
    ], readonly=True, copy=False, index='btree_not_null')
    liwan_fx_revaluation_id = fields.Many2one(FX, readonly=True, copy=False, ondelete='restrict', index='btree_not_null')
    liwan_fx_partial_id = fields.Many2one('account.partial.reconcile', readonly=True, copy=False, ondelete='set null', index='btree_not_null')

    @api.model
    def _liwan_posting_kinds(self):
        return {**super()._liwan_posting_kinds(), 'fx_revaluation': PostingKind('fx_revaluation')}

    def _liwan_system_scheduled(self):
        # The service books the reversal; the user who ran the revaluation is not its accountable author.
        return bool(self.liwan_fx_role) or super()._liwan_system_scheduled()

    def _liwan_posting_kind(self):
        if self.env.context.get('liwan_posting_kind') is None and self.liwan_fx_role:
            return self._liwan_posting_kinds()['fx_revaluation']
        return super()._liwan_posting_kind()

    @api.model_create_multi
    def create(self, vals_list):
        if not authorized(self.env) and any(vals.get(k) or self.env.context.get(f'default_{k}') for vals in vals_list for k in MOVE_FIELDS):
            refuse(self.env)
        return super().create(vals_list)

    def write(self, vals):
        if MOVE_FIELDS.intersection(vals) and not authorized(self.env):
            refuse(self.env)
        if not is_system_hold(self, vals):
            guard(self)
        return super().write(vals)

    def unlink(self):
        guard(self)
        return super().unlink()

    def button_draft(self):
        guard(self)
        return super().button_draft()

    def button_cancel(self):
        guard(self)
        return super().button_cancel()

    def _reverse_moves(self, default_values_list=None, cancel=False):
        guard(self)
        return super()._reverse_moves(default_values_list=default_values_list, cancel=cancel)

    @api.model
    def _autopost_draft_entries(self, batch_size=100):
        self._liwan_rearm_held_reversals()
        return super()._autopost_draft_entries(batch_size)

    @api.model
    def _liwan_rearm_held_reversals(self):
        """Give a due reversal that the cron held another try once its cause is gone, with the system as its author.

        Nobody can post a generated entry by hand, so a held reversal would otherwise stay a pending draft for good and
        keep refusing the lock dates through ``fx_reversal_pending``.
        """
        today = fields.Date.context_today(self)
        held = self.search([
            ('liwan_fx_role', '=', 'reversal'), ('state', '=', 'draft'), ('auto_post', '=', 'no'),
            ('liwan_hold_reason', '!=', False), ('date', '<=', today),
        ], order='id')
        # One busy or failing reversal waits for the next run; it never stops the cron for the other documents.
        for move in held:
            try:
                with self.env.cr.savepoint():
                    move._liwan_rearm_reversal(today)
            except LiwanAccessRule as error:
                if error.code != 'conflict':
                    _logger.exception('Could not re-arm held reversal %s; trying again on the next run', move.id)
                else:
                    _logger.info('Held reversal %s is busy; trying again on the next run', move.id)
            except Exception:
                _logger.exception('Could not re-arm held reversal %s; trying again on the next run', move.id)

    def _liwan_rearm_reversal(self, today):
        verdict, reason = self._liwan_schedule_verdict()
        if verdict == 'hold' and reason != 'author_unauthorized':
            return
        previous = self.liwan_hold_reason
        if previous == 'posting_failed' and not self._liwan_retry_due(today):
            return
        with operation(self.env):
            self._liwan_schedule_write({'auto_post': 'at_date'})
        self.env['liwan.finance.audit.event']._liwan_log(
            'schedule_set', self, fields_written=('auto_post', 'liwan_hold_reason'), outcome=f'rearmed: {previous}',
        )

    def _liwan_retry_due(self, today):
        """The verdict cannot see why CE refused the post, so a repeated failure waits longer before the next try."""
        failures = self.env['liwan.finance.audit.event'].search([
            ('res_model', '=', self._name), ('res_id', '=', self.id), ('action', '=', 'recurring_held'),
            ('outcome', '=like', 'posting_failed%'),
        ])
        if not failures:
            return True
        wait = min(2 ** (len(failures) - 1), RETRY_CAP_DAYS)
        return (today - failures[0].create_date.date()).days >= wait

    def _post(self, soft=True):
        fx = self.filtered('liwan_fx_role')
        if not fx:
            return super()._post(soft)
        if not authorized(self.env) and (self.env.user != self.env.ref('base.user_root') or any(move.liwan_fx_role != 'reversal' for move in fx)):
            refuse(self.env)
        other = self - fx
        posted = super(FxMove, other)._post(soft) if other else self.browse()
        with operation(self.env):
            posted_fx = super(FxMove, fx)._post(soft)
            match_positions((posted_fx & fx).line_ids)
        combined = posted | posted_fx
        return self.filtered(lambda move: move in combined) | (combined - self)


class FxMoveLine(models.Model):
    _inherit = 'account.move.line'

    liwan_fx_line_id = fields.Many2one(LINE, readonly=True, copy=False, ondelete='restrict', index='btree_not_null')

    def _liwan_replay_releases(self):
        sync_releases(self, replay=True)

    @api.model_create_multi
    def create(self, vals_list):
        if not authorized(self.env) and any(v.get('liwan_fx_line_id') or self.env.context.get('default_liwan_fx_line_id') for v in vals_list):
            refuse(self.env)
        return super().create(vals_list)

    def _liwan_guard_parent(self, moves):
        guard(moves)
        return super()._liwan_guard_parent(moves)

    def write(self, vals):
        if 'liwan_fx_line_id' in vals and not authorized(self.env):
            refuse(self.env)
        return super().write(vals)

    def reconcile(self):
        if authorized(self.env):
            return super().reconcile()
        guard(self.move_id)
        foreign = self.filtered(lambda item: item.amount_currency and item.currency_id != item.company_currency_id)
        if not foreign:
            return super().reconcile()
        fence(foreign.company_id)
        lock(foreign)
        before = partials(foreign)
        result = super().reconcile()
        created = partials(foreign) - before
        if created:
            with operation(self.env):
                sync_releases(foreign & (created.debit_move_id | created.credit_move_id), created=created)
        return result


class FxPartialReconcile(models.Model):
    _inherit = 'account.partial.reconcile'

    def unlink(self):
        if not self or authorized(self.env):
            return super().unlink()
        items = self.debit_move_id | self.credit_move_id
        guard(items.move_id)
        foreign = items.filtered(lambda item: item.amount_currency and item.currency_id != item.company_currency_id)
        if not foreign:
            return super().unlink()
        fence(foreign.company_id)
        lock(foreign)
        releases = self.env['account.move'].search([
            ('liwan_fx_partial_id', 'in', self.ids), ('liwan_fx_role', '=', 'release'),
        ])
        if releases:
            with operation(self.env):
                for move in releases:
                    if move.liwan_fx_revaluation_id.state == 'posted':
                        move.liwan_fx_revaluation_id._liwan_offset(move, exchange_date(move.company_id, move.date))
        return super().unlink()
