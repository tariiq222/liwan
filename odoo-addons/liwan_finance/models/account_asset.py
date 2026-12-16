# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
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
