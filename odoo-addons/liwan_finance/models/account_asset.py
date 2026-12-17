# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command, api, fields, models
from odoo.exceptions import AccessError

from odoo.addons.liwan_core.models.protected_write import marked
from odoo.addons.liwan_finance.models.posting_gate import (
    PostingRefused,
    is_period_locked,
    locked_through,
)
from odoo.addons.liwan_finance.serializers.common import dump_day


class AccountAsset(models.Model):
    _inherit = 'account.asset'

    liwan_opening_date = fields.Date(
        string='Opening balance date',
        help='Depreciation lines on or before this date are recorded as opening entries and never posted.',
    )

    def _liwan_locked_depreciation_mode(self):
        self.ensure_one()
        return self.env['liwan.finance.settings']._liwan_choice('locked_depreciation', self.company_id)

    def _liwan_is_bill_linked(self):
        """True when the asset's acquisition line is linked to a vendor bill move."""
        self.ensure_one()
        return bool(self.depreciation_line_ids.filtered(lambda line: line.type == 'create' and line.move_id))

    def _liwan_has_posted_entry_history(self):
        """True when ``self`` has any posted journal entry line (depreciation, reversal, disposal) in GL.

        Vendor bill acquisition lines (``move_type != 'entry'``) are excluded so a bill-linked draft asset with zero
        depreciation history can still be deleted or unlinked on bill reset-to-draft.
        """
        self.ensure_one()
        return bool(self.env['account.move.line'].search([
            ('asset_id', '=', self.id),
            ('parent_state', '=', 'posted'),
            ('move_id.move_type', '=', 'entry'),
        ], limit=1))

    def _liwan_posted_depreciate_lines(self):
        """Posted depreciation lines of ``self``, ordered oldest first (by date, then id)."""
        self.ensure_one()
        return self.depreciation_line_ids.filtered(
            lambda line: line.type == 'depreciate' and line.move_check,
        ).sorted(lambda line: (line.line_date, line.id))

    def _liwan_fixed_depreciate_lines(self):
        """Depreciation lines that a prospective correction never alters: posted lines, opening-date lines,
        and any earlier historical lines (such as zero carry-forward lines) on or before the last posted line."""
        self.ensure_one()
        opening = self.liwan_opening_date
        posted = self._liwan_posted_depreciate_lines()
        last_posted_date = posted[-1].line_date if posted else None
        return self.depreciation_line_ids.filtered(
            lambda line: line.type == 'depreciate'
            and (
                line.move_check
                or (line.init_entry and opening and line.line_date <= opening)
                or (last_posted_date and line.line_date <= last_posted_date)
            ),
        ).sorted(lambda line: (line.line_date, line.id))

    def _liwan_unposted_replaceable_lines(self, *, include_opening=False):
        """Unposted depreciation lines (including zero carry-forward lines) safe to unlink before recompute/reset."""
        self.ensure_one()
        fixed = self._liwan_posted_depreciate_lines() if include_opening else self._liwan_fixed_depreciate_lines()
        return self.depreciation_line_ids.filtered(
            lambda line: line.type == 'depreciate' and not line.move_id and line not in fixed,
        )

    def _liwan_sync_acquisition_line(self):
        """Keep the board's ``create`` line aligned with the asset's depreciation base and start date."""
        for asset in self:
            asset.depreciation_line_ids.filtered(lambda line: line.type == 'create').write({
                'amount': asset.depreciation_base, 'line_date': asset.date_start,
            })

    def _liwan_spread_group(self, lines, total):
        """Spread ``total`` across ``lines`` via cumulative rounded targets so no line is ever negative."""
        currency = self.company_id.currency_id
        total = max(0.0, currency.round(total) + 0.0)
        count = len(lines)
        if not count:
            return
        use_days = bool(self.days_calc) and sum(line['days'] for line in lines) > 0
        weights = [line['days'] for line in lines] if use_days else [1] * count
        total_weight = sum(weights)
        allocated = 0.0
        cum_weight = 0
        for index, (line, weight) in enumerate(zip(lines, weights)):
            cum_weight += weight
            if index == count - 1:
                target = total
            else:
                target = currency.round(total * cum_weight / total_weight) + 0.0
            target = min(total, max(allocated, target))
            amount = currency.round(target - allocated) + 0.0
            line['amount'] = amount
            allocated = currency.round(allocated + amount) + 0.0

    def _liwan_normalize_remaining_table(self, table, table_i_start, line_i_start, last_line):
        """Remove duplicate/stale entries OCA's catch-up hack appends when ``len(move_check_lines) == total_table_lines``."""
        last_date = last_line.line_date if last_line else None
        seen_dates = set()
        for idx, entry in enumerate(table[table_i_start:]):
            start = line_i_start if idx == 0 else 0
            prefix = entry['lines'][:start]
            cleaned = []
            prev_date = last_date if (idx == 0 and last_date) else (
                prefix[-1]['date'] if prefix else entry['date_start']
            )
            for line in entry['lines'][start:]:
                day = line['date']
                if (last_date and day <= last_date) or day in seen_dates:
                    continue
                seen_dates.add(day)
                item = dict(line)
                if item.get('days', 0) <= 0:
                    item['days'] = max(1, (day - prev_date).days)
                cleaned.append(item)
                prev_date = day
            entry['lines'] = prefix + cleaned

    def _liwan_spread_prospective_table(self, table, table_i_start, line_i_start, depreciated_value_posted):
        """Replace OCA's catch-up adjustment on remaining lines with IAS 8.36 / IAS 16.51 prospective spreading."""
        self.ensure_one()
        currency = self.company_id.currency_id
        target_base = self.depreciation_base - (
            self.salvage_value if self.method in ('linear-limit', 'degr-limit') else 0.0
        )
        remaining = max(0.0, currency.round(target_base - depreciated_value_posted) + 0.0)
        groups = []
        for idx, entry in enumerate(table[table_i_start:]):
            lines = entry['lines'][line_i_start if idx == 0 else 0:]
            if lines:
                groups.append((entry, lines))
        all_lines = [line for _entry, lines in groups for line in lines]
        if not all_lines:
            return
        if self.carry_forward_missed_depreciations and all(line.get('init') for line in all_lines):
            raise PostingRefused(
                self.env._('The accounting period is locked for %(date)s.', date=all_lines[0]['date']),
                'period_locked',
                'date_start',
                details={'lines': [{'asset_id': self.id, 'date': dump_day(line['date'])} for line in all_lines]},
            )
        if self.method in ('linear', 'linear-limit'):
            self._liwan_spread_group(all_lines, remaining)
            return
        fy_remaining = remaining
        total_groups = len(groups)
        for idx, (entry, lines) in enumerate(groups):
            if idx == total_groups - 1:
                fy_amount = fy_remaining
            else:
                degr = fy_remaining * self.method_progress_factor
                if self.method == 'degr-linear':
                    linear = fy_remaining / (total_groups - idx)
                    fy_base = min(max(degr, linear), fy_remaining)
                else:
                    fy_base = min(degr, fy_remaining)
                full_count = len(entry['lines'])
                if full_count and len(lines) < full_count:
                    fy_base = fy_base * len(lines) / full_count
                fy_amount = max(0.0, currency.round(min(fy_base, fy_remaining)) + 0.0)
            self._liwan_spread_group(lines, fy_amount)
            fy_remaining = max(0.0, currency.round(fy_remaining - sum(line['amount'] for line in lines)) + 0.0)

    def _liwan_apply_correction(self, values, *, recompute=False):
        """Apply metadata and/or prospective estimate changes on an ``open`` asset.

        Estimate changes validate carrying-amount and schedule-end invariants, unlink replaceable unposted lines
        (including AS0 zero-amount carry-forward lines), close the asset when remaining depreciable value hits zero
        (IAS 16.54), and otherwise recompute via OCA with IAS 8.36 / IAS 16.51 prospective spreading.
        """
        self.ensure_one()
        currency = self.company_id.currency_id
        if recompute:
            new_salvage = values.get('salvage_value', self.salvage_value)
            new_depreciable = currency.round(self.purchase_value - new_salvage) + 0.0
            already_depreciated = currency.round(self.value_depreciated) + 0.0
            if currency.compare_amounts(new_depreciable, already_depreciated) < 0:
                raise PostingRefused(
                    self.env._('Depreciation base cannot be less than the amount already depreciated.'),
                    'base_below_depreciated',
                    'salvage_value',
                )
        self.write(values)
        if not recompute:
            return
        self._liwan_sync_acquisition_line()
        self._liwan_unposted_replaceable_lines(include_opening=False).unlink()
        target_base = self.depreciation_base - (
            self.salvage_value if self.method in ('linear-limit', 'degr-limit') else 0.0
        )
        remaining = currency.round(target_base - self.value_depreciated) + 0.0
        if currency.is_zero(remaining):
            self.write({'state': 'close'})
            return
        fixed = self._liwan_fixed_depreciate_lines()
        if fixed:
            last_fixed_date = max(fixed.mapped('line_date'))
            table = self._compute_depreciation_table()
            if table:
                self._group_lines(table)
            last_table_date = table[-1]['lines'][-1]['date'] if table and table[-1].get('lines') else None
            if not last_table_date or last_table_date <= last_fixed_date:
                raise PostingRefused(
                    self.env._(
                        'Depreciation schedule must end after the last posted depreciation line (%(date)s).',
                        date=last_fixed_date,
                    ),
                    'duration_before_posted',
                    'method_number',
                )
        self.with_context(liwan_prospective_spread=True).compute_depreciation_board()

    def _liwan_reset_to_draft(self):
        """Unlink all unposted depreciation lines (including opening/carry-forward lines) and return to draft."""
        self.ensure_one()
        self._liwan_unposted_replaceable_lines(include_opening=True).unlink()
        self.set_to_draft()

    def _liwan_require_opening_date_access(self, company):
        if self.env.su:
            return
        if not self.env['liwan.access.service']._liwan_has_capability(
            self.env.user, 'finance.setup.manage', company=company,
        ):
            raise AccessError(self.env._('finance.setup.manage is required to set an asset opening date'))

    def _liwan_require_opening_date_covers_init_lines(self):
        """Refuse clearing or moving ``liwan_opening_date`` earlier than an existing non-zero ``init_entry`` line."""
        for asset in self:
            invalid = asset.depreciation_line_ids.filtered(
                lambda line: line.type == 'depreciate'
                and line.init_entry
                and not asset.currency_id.is_zero(line.amount)
                and (not asset.liwan_opening_date or line.line_date > asset.liwan_opening_date),
            )
            if invalid:
                raise PostingRefused(
                    self.env._(
                        'Cannot change opening date before existing opening depreciation line %(date)s.',
                        date=invalid[0].line_date,
                    ),
                    'period_locked',
                    'opening_date',
                    details={'lines': [{'asset_id': asset.id, 'date': dump_day(line.line_date)} for line in invalid]},
                )

    def _liwan_locked_table_lines(self):
        """The table lines of ``self`` (after OCA's grouping) covered by a lock date of its company and not yet posted."""
        self.ensure_one()
        if not self.date_start or not self.profile_id:
            return []
        locked = locked_through(self.company_id, self.profile_id.journal_id)
        if not locked:
            return []
        table = self._compute_depreciation_table()
        if not table:
            return []
        self._group_lines(table)
        posted = self.depreciation_line_ids.filtered(
            lambda line: line.type == 'depreciate' and (line.move_id.state == 'posted' or line.init_entry),
        )
        posted_until = max(posted.mapped('line_date')) if posted else None
        return [
            line for entry in table for line in entry['lines']
            if line['date'] <= locked and (not posted_until or line['date'] > posted_until)
        ]

    def _liwan_require_open_for_refuse(self, *, check_start=True):
        """In ``refuse`` mode, refuse an ordinary asset whose start date or unposted board falls in a locked period.

        Uses the company-wide lock (``locked_through``, ignoring per-user lock exceptions) so create, edit, validate
        and ``open_asset`` auto-validation always agree and report ``details.lines``.
        """
        for asset in self:
            if asset.liwan_opening_date or not asset.date_start or not asset.profile_id:
                continue
            if asset._liwan_locked_depreciation_mode() != 'refuse':
                continue
            locked = locked_through(asset.company_id, asset.profile_id.journal_id)
            if not locked:
                continue
            locked_lines = asset._liwan_locked_table_lines()
            if locked_lines:
                raise PostingRefused(
                    self.env._('The accounting period is locked for %(date)s.', date=locked_lines[0]['date']),
                    'period_locked',
                    'date_start',
                    details={'lines': [{'asset_id': asset.id, 'date': dump_day(line['date'])} for line in locked_lines]},
                )
            if check_start and asset.state == 'draft' and asset.date_start <= locked:
                raise PostingRefused(
                    self.env._('The accounting period is locked for %(date)s.', date=asset.date_start),
                    'period_locked',
                    'date_start',
                    details={'lines': [{'asset_id': asset.id, 'date': dump_day(asset.date_start)}]},
                )

    def _liwan_stale_board_lines(self):
        """Unposted depreciation lines that disagree with the current opening date or company lock."""
        self.ensure_one()
        stale = self.env['account.asset.line']
        if not self.profile_id:
            return stale
        for line in self.depreciation_line_ids:
            if line.type != 'depreciate' or line.move_id.state == 'posted':
                continue
            in_locked, is_opening, is_zero, expected_init = line._liwan_expected_init_entry()
            if (in_locked and not is_opening and not is_zero) or bool(line.init_entry) != expected_init:
                stale |= line
        return stale

    @api.model_create_multi
    def create(self, vals_list):
        assets = super().create(vals_list)
        for asset in assets:
            if asset.liwan_opening_date:
                asset._liwan_require_opening_date_access(asset.company_id)
        assets._liwan_require_open_for_refuse()
        return assets

    def write(self, vals):
        if 'liwan_opening_date' in vals or 'company_id' in vals:
            has_date = 'liwan_opening_date' in vals
            new_date = fields.Date.to_date(vals['liwan_opening_date']) if vals.get('liwan_opening_date') else False
            new_company = self.env['res.company'].browse(vals['company_id']) if vals.get('company_id') else None
            for asset in self:
                eff_date = new_date if has_date else asset.liwan_opening_date
                eff_company = new_company or asset.company_id
                if eff_date != asset.liwan_opening_date or (eff_date and eff_company != asset.company_id):
                    self._liwan_require_opening_date_access(eff_company)
                    if eff_company != asset.company_id and asset.liwan_opening_date:
                        self._liwan_require_opening_date_access(asset.company_id)
        res = super().write(vals)
        if 'liwan_opening_date' in vals:
            self._liwan_require_opening_date_covers_init_lines()
        if {'date_start', 'profile_id', 'liwan_opening_date', 'company_id'} & set(vals):
            self._liwan_require_open_for_refuse()
        return res

    def unlink(self):
        """Refuse deleting an asset with posted depreciation/disposal entry history so ``asset_id`` links survive."""
        for asset in self:
            if asset._liwan_has_posted_entry_history():
                raise PostingRefused(
                    self.env._('Cannot delete an asset that has posted depreciation or disposal entries in the ledger.'),
                    'has_posted_depreciation',
                )
        return super().unlink()

    def validate(self):
        self._liwan_require_open_for_refuse()
        for asset in self:
            stale = asset._liwan_stale_board_lines()
            if stale:
                # OCA retains lines with any linked move, even when that move is not posted.
                stale.filtered('move_id')._liwan_enforce_depreciate_policy()
                asset.compute_depreciation_board()
                asset._liwan_stale_board_lines()._liwan_enforce_depreciate_policy()
        return super().validate()

    def _compute_depreciation_table(self):
        table = super()._compute_depreciation_table()
        if not table or self.liwan_opening_date:
            return table
        locked = locked_through(self.company_id, self.profile_id.journal_id)
        for entry in table:
            for line in entry['lines']:
                line['init'] = bool(locked and line['date'] <= locked)
        return table

    def _compute_depreciation_line(
        self,
        depreciated_value_posted,
        table_i_start,
        line_i_start,
        table,
        last_line,
        posted_lines,
    ):
        if self.env.context.get('liwan_prospective_spread'):
            self._liwan_normalize_remaining_table(table, table_i_start, line_i_start, last_line)
            if posted_lines or (
                self.method in ('degressive', 'degr-linear', 'degr-limit') and self.method_time != 'year'
            ):
                self._liwan_spread_prospective_table(
                    table, table_i_start, line_i_start, depreciated_value_posted,
                )
            elif self.carry_forward_missed_depreciations:
                remaining_lines = [
                    line
                    for idx, entry in enumerate(table[table_i_start:])
                    for line in entry['lines'][line_i_start if idx == 0 else 0:]
                ]
                if remaining_lines and all(line.get('init') for line in remaining_lines):
                    raise PostingRefused(
                        self.env._('The accounting period is locked for %(date)s.', date=remaining_lines[0]['date']),
                        'period_locked',
                        'date_start',
                        details={'lines': [{'asset_id': self.id, 'date': dump_day(line['date'])} for line in remaining_lines]},
                    )
        return super()._compute_depreciation_line(
            depreciated_value_posted, table_i_start, line_i_start, table, last_line, posted_lines,
        )

    def compute_depreciation_board(self):
        self._liwan_require_open_for_refuse()
        for asset in self:
            carry = asset._liwan_locked_depreciation_mode() == 'carry_forward' and not asset.liwan_opening_date
            if asset.carry_forward_missed_depreciations != carry:
                asset.with_context(asset_validate_from_write=True).write({
                    'carry_forward_missed_depreciations': carry,
                })
        return super().compute_depreciation_board()

    @api.model
    def _liwan_locked_draft_count(self, company, day):
        """Draft ordinary assets of ``company`` and its branches with ``date_start <= day`` whose own company's
        ``locked_depreciation`` setting is ``refuse``.

        A lock date set on ``company`` binds every branch, whatever the caller can read; only the count leaves this
        method.
        """
        drafts = self.sudo().search([
            ('company_id', 'child_of', company.ids),
            ('state', '=', 'draft'),
            ('liwan_opening_date', '=', False),
            ('date_start', '<=', day),
        ])
        if not drafts:
            return 0
        settings = drafts.env['liwan.finance.settings']
        modes = {owner: settings._liwan_choice('locked_depreciation', owner) for owner in drafts.company_id}
        return sum(1 for asset in drafts if modes[asset.company_id] == 'refuse')

    def _liwan_locked_due_lines(self, day):
        """The depreciation lines due on ``day`` that no entry exists for and a lock date of their company covers.

        The gate refuses their entries, so they would stay due for good: a request that posts the due lines of
        several assets must name them instead of failing on the first.
        """
        due = self.env['account.asset.line'].search([
            ('asset_id', 'in', self.ids), ('type', '=', 'depreciate'), ('line_date', '<=', day),
            ('move_check', '=', False), ('init_entry', '=', False),
        ], order='asset_id, line_date')
        return due.filtered(lambda line: is_period_locked(
            line.line_date, line.asset_id.profile_id.journal_id, company=line.asset_id.company_id,
        ))


class AccountAssetLine(models.Model):
    _inherit = 'account.asset.line'

    def create_move(self):
        # OCA only writes the link to the depreciation line after posting its move.
        with marked(self.env, {'liwan.finance.depreciating': self.asset_id.ids}):
            return super().create_move()

    def _compute_values(self):
        """Keep running ``depreciated_value`` and ``remaining_value`` accurate on unposted lines after base changes.

        OCA derives the first new line's ``depreciated_value`` from ``depreciation_base - previous.remaining_value``,
        which becomes stale when ``salvage_value`` (and thus ``depreciation_base``) is revised prospectively while
        historical posted/opening lines retain their original ``remaining_value``. Recompute unposted lines in ``self``
        from the asset's current ``depreciation_base`` and chronological cumulative depreciation without modifying
        historical posted lines.
        """
        super()._compute_values()
        exclude_ids = set(self.env.context.get('no_compute_asset_line_ids') or ())
        dlines = self.filtered(
            lambda line: line.type == 'depreciate' and line.id not in exclude_ids and not line.move_check,
        )
        if not dlines:
            return
        for asset in dlines.asset_id:
            asset_dlines = dlines.filtered(lambda line, asset=asset: line.asset_id == asset)
            currency = asset.company_id.currency_id
            base = asset.depreciation_base
            all_lines = (asset.depreciation_line_ids | asset_dlines).filtered(
                lambda line: line.type == 'depreciate' and line.id not in exclude_ids,
            ).sorted(lambda line: (line.line_date, line._origin.id or 0))
            running = 0.0
            for line in all_lines:
                if line in asset_dlines:
                    line.depreciated_value = currency.round(running) + 0.0
                    line.remaining_value = currency.round(base - running - line.amount) + 0.0
                running = currency.round(running + line.amount) + 0.0

    def _liwan_reverse_move(self, reversal_date, reason=False):
        """Reverse this posted depreciation line's move via a balanced ``account.move.reversal`` entry.

        Never unlinks the original posted move. Posts the reversal through the posting gate and clears ``move_id`` on
        the depreciation line via OCA's ``update_asset_line_after_unlink_move()`` (reopening ``close`` to ``open``).
        """
        self.ensure_one()
        move = self.move_id
        with marked(self.env, {'liwan.finance.depreciating': self.asset_id.ids}):
            move_reversal = self.env['account.move.reversal'].with_company(self.company_id).with_context(
                active_model='account.move', active_ids=move.ids, active_id=move.id,
            ).create({
                'date': reversal_date,
                'reason': reason or False,
                'journal_id': move.journal_id.id,
            })
            reversal = move_reversal.with_context(allow_asset=True).reverse_moves()
            reverse_move = self.env['account.move'].browse(reversal['res_id'])
            reverse_move.filtered(lambda entry: entry.state == 'draft').action_post()
        self.with_context(unlink_from_asset=True).update_asset_line_after_unlink_move()
        return reverse_move

    def _liwan_expected_init_entry(self):
        """``(in_locked, is_opening, is_zero, expected_init)`` for one unposted depreciation line."""
        self.ensure_one()
        asset = self.asset_id
        locked = locked_through(asset.company_id, asset.profile_id.journal_id)
        in_locked = bool(locked and self.line_date <= locked)
        is_opening = bool(asset.liwan_opening_date and self.line_date <= asset.liwan_opening_date)
        is_zero = asset.currency_id.is_zero(self.amount)
        return in_locked, is_opening, is_zero, (is_opening or (is_zero and in_locked))

    def _liwan_enforce_depreciate_policy(self, *, normalize=False):
        """Enforce the locked-period and ``init_entry`` invariants on effective values of depreciation lines.

        An unjustified ``init_entry=True`` is refused even when ``move_id`` is set (no ordinary asset may ever hold
        a non-zero opening entry). Locked-period checks and two-way ``init_entry`` parity apply whenever the line has
        no posted move.
        """
        for line in self:
            if line.type != 'depreciate':
                continue
            in_locked, is_opening, is_zero, expected_init = line._liwan_expected_init_entry()
            if line.move_id.state == 'posted':
                if line.init_entry and not expected_init:
                    raise PostingRefused(
                        self.env._('Only lines covered by an asset opening date or zeroed locked lines may be opening entries.'),
                        'period_locked',
                        'date_start',
                        details={'lines': [{'asset_id': line.asset_id.id, 'date': dump_day(line.line_date)}]},
                    )
                continue
            if in_locked and not is_opening and not is_zero:
                raise PostingRefused(
                    self.env._('The accounting period is locked for %(date)s.', date=line.line_date),
                    'period_locked',
                    'date_start',
                    details={'lines': [{'asset_id': line.asset_id.id, 'date': dump_day(line.line_date)}]},
                )
            if normalize and not line.move_id:
                if line.init_entry != expected_init:
                    super(AccountAssetLine, line).write({'init_entry': expected_init})
            elif bool(line.init_entry) != expected_init:
                raise PostingRefused(
                    self.env._('Depreciation line opening-entry flag does not match the asset opening date and lock state.'),
                    'period_locked',
                    'opening_date' if is_opening else 'date_start',
                    details={'lines': [{'asset_id': line.asset_id.id, 'date': dump_day(line.line_date)}]},
                )

    @api.model
    def _liwan_unposted_depreciation_count(self, company, day):
        """The depreciation lines of the running assets of ``company`` and its branches up to ``day`` that no entry
        exists for and the board did not open as opening entries.

        A lock date up to ``day`` would leave them due for good: the gate refuses their entries and so every
        computation of depreciation. The count spans every branch, whatever the caller can read: a lock date binds
        them all, and only the number leaves this method.
        """
        return self.sudo().search_count([
            ('company_id', 'child_of', company.ids), ('asset_id.state', '=', 'open'), ('type', '=', 'depreciate'),
            ('move_check', '=', False), ('init_entry', '=', False), ('line_date', '<=', day),
        ])

    @api.model_create_multi
    def create(self, vals_list):
        """Only an explicit ``liwan_opening_date`` or a zeroed carried-forward line may become ``init_entry``.

        Effective values (including context defaults) are checked after creation; any incoming ``init_entry`` on a
        depreciation line is normalized, and a non-zero depreciation line in a locked period without a covering opening
        date is refused (including a whole-life-locked ordinary asset).
        """
        lines = super().create(vals_list)
        lines._liwan_enforce_depreciate_policy(normalize=True)
        return lines

    def write(self, vals):
        res = super().write(vals)
        if {'init_entry', 'amount', 'line_date', 'asset_id', 'type', 'move_id'} & set(vals):
            self._liwan_enforce_depreciate_policy(normalize=False)
        return res


class AccountAssetRemove(models.TransientModel):
    _inherit = 'account.asset.remove'

    def _get_removal_data(self, asset, residual_value):
        """Clear full gross cost ``purchase_value`` and compute gain/loss from actual carrying value.

        OCA credits ``account_asset_id`` for ``depreciation_base`` only, stranding non-zero ``salvage_value`` on the
        fixed asset account whenever ``purchase_value > depreciation_base``. Adjust the lines returned by ``super()``
        so the fixed asset account clears to zero and gain/loss reflects ``sale_value - (purchase_value - depreciated)``.
        """
        move_lines = super()._get_removal_data(asset, residual_value)
        currency = asset.company_id.currency_id
        salvage_gap = currency.round(asset.purchase_value - asset.depreciation_base) + 0.0
        if currency.is_zero(salvage_gap):
            return move_lines
        profile = asset.profile_id
        carrying_value = currency.round(residual_value + salvage_gap) + 0.0
        last_index = len(move_lines) - 1
        adjusted = []
        has_residual_line = False
        asset_cost_adjusted = False
        for index, command in enumerate(move_lines):
            vals = dict(command[2])
            signed_credit = currency.round(vals.get('credit', 0.0) - vals.get('debit', 0.0)) + 0.0
            if (
                not asset_cost_adjusted
                and vals.get('account_id') == profile.account_asset_id.id
                and currency.compare_amounts(signed_credit, asset.depreciation_base) == 0
            ):
                asset_cost_adjusted = True
                gross = currency.round(asset.purchase_value) + 0.0
                comp = currency.compare_amounts(gross, 0)
                vals['debit'] = -gross if comp < 0 else 0.0
                vals['credit'] = gross if comp > 0 else 0.0
            elif self.posting_regime == 'residual_value' and vals.get('account_id') == self.account_residual_value_id.id:
                has_residual_line = True
                comp = currency.compare_amounts(carrying_value, 0)
                vals['debit'] = carrying_value if comp > 0 else 0.0
                vals['credit'] = -carrying_value if comp < 0 else 0.0
            elif self.posting_regime == 'gain_loss_on_sale' and index == last_index:
                balance = currency.round(self.sale_value - carrying_value) + 0.0
                if currency.is_zero(balance):
                    continue
                comp = currency.compare_amounts(balance, 0)
                vals['account_id'] = self.account_plus_value_id.id if comp > 0 else self.account_min_value_id.id
                vals['debit'] = -balance if comp < 0 else 0.0
                vals['credit'] = balance if comp > 0 else 0.0
            adjusted.append(Command.create(vals))
        if self.posting_regime == 'residual_value' and not has_residual_line and not currency.is_zero(carrying_value):
            comp = currency.compare_amounts(carrying_value, 0)
            adjusted.append(Command.create({
                'name': asset.name,
                'account_id': self.account_residual_value_id.id,
                'analytic_distribution': asset.analytic_distribution,
                'debit': carrying_value if comp > 0 else 0.0,
                'credit': -carrying_value if comp < 0 else 0.0,
                'partner_id': asset.partner_id.id or False,
                'asset_id': asset.id,
            }))
        return adjusted
