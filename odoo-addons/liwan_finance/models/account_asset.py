# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import AccessError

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
            lambda line: line.type == 'depreciate' and (line.move_check or line.init_entry),
        )
        posted_until = max(posted.mapped('line_date')) if posted else None
        return [
            line for entry in table for line in entry['lines']
            if line['date'] <= locked and (not posted_until or line['date'] > posted_until)
        ]

    def _liwan_require_no_locked_lines(self):
        """In ``refuse`` mode, refuse an ordinary asset whose board would place a depreciation line in a locked period."""
        for asset in self:
            if asset.liwan_opening_date or asset._liwan_locked_depreciation_mode() != 'refuse':
                continue
            locked_lines = asset._liwan_locked_table_lines()
            if locked_lines:
                raise PostingRefused(
                    self.env._('The accounting period is locked for %(date)s.', date=locked_lines[0]['date']),
                    'period_locked',
                    'date_start',
                    details={'lines': [{'asset_id': asset.id, 'date': dump_day(line['date'])} for line in locked_lines]},
                )

    def _liwan_require_open_start(self):
        """In ``refuse`` mode, refuse creating or moving an ordinary draft asset's start date into a locked period."""
        for asset in self:
            if asset.state != 'draft' or asset.liwan_opening_date or not asset.date_start or not asset.profile_id:
                continue
            if asset._liwan_locked_depreciation_mode() != 'refuse':
                continue
            if is_period_locked(asset.date_start, asset.profile_id.journal_id, company=asset.company_id):
                locked_lines = asset._liwan_locked_table_lines()
                details = (
                    {'lines': [{'asset_id': asset.id, 'date': dump_day(line['date'])} for line in locked_lines]}
                    if locked_lines else None
                )
                raise PostingRefused(
                    self.env._('The accounting period is locked for %(date)s.', date=asset.date_start),
                    'period_locked',
                    'date_start',
                    details=details,
                )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('liwan_opening_date'):
                company = self.env['res.company'].browse(vals['company_id']) if vals.get('company_id') else self.env.company
                self._liwan_require_opening_date_access(company)
        assets = super().create(vals_list)
        assets._liwan_require_open_start()
        return assets

    def write(self, vals):
        if 'liwan_opening_date' in vals:
            new_date = fields.Date.to_date(vals['liwan_opening_date']) if vals['liwan_opening_date'] else False
            for asset in self:
                if asset.liwan_opening_date != new_date:
                    self._liwan_require_opening_date_access(asset.company_id)
        res = super().write(vals)
        if {'date_start', 'profile_id', 'liwan_opening_date'} & set(vals):
            self._liwan_require_open_start()
        return res

    def validate(self):
        self._liwan_require_no_locked_lines()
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
        self._liwan_require_no_locked_lines()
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

        Any incoming ``init_entry`` on a depreciation line is ignored, and a non-zero depreciation line in a locked
        period without a covering opening date is refused (including a whole-life-locked ordinary asset).
        """
        for vals in vals_list:
            if vals.get('type', 'depreciate') != 'depreciate':
                continue
            asset = self.env['account.asset'].browse(vals['asset_id'])
            line_date = fields.Date.to_date(vals['line_date'])
            locked = locked_through(asset.company_id, asset.profile_id.journal_id)
            in_locked = bool(locked and line_date <= locked)
            is_opening = bool(asset.liwan_opening_date and line_date <= asset.liwan_opening_date)
            is_zero = asset.currency_id.is_zero(vals.get('amount', 0.0))
            if in_locked and not is_opening and not is_zero:
                raise PostingRefused(
                    self.env._('The accounting period is locked for %(date)s.', date=line_date),
                    'period_locked',
                    'date_start',
                    details={'lines': [{'asset_id': asset.id, 'date': dump_day(line_date)}]},
                )
            vals['init_entry'] = is_opening or (is_zero and in_locked)
        return super().create(vals_list)
