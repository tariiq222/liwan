# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models

from odoo.addons.liwan_finance.models.posting_gate import (
    is_period_locked,
    locked_through,
)


class AccountAsset(models.Model):
    _inherit = 'account.asset'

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
        """A depreciation line of a locked period is an opening balance entry, whichever lock covers it.

        The board marks as such only the lines up to the fiscal year lock; one of a hard lock would stay due
        and refused for ever.
        """
        for vals in vals_list:
            if vals.get('type', 'depreciate') != 'depreciate' or vals.get('init_entry'):
                continue
            asset = self.env['account.asset'].browse(vals['asset_id'])
            locked = locked_through(asset.company_id, asset.profile_id.journal_id)
            if locked and fields.Date.to_date(vals['line_date']) <= locked:
                vals['init_entry'] = True
        return super().create(vals_list)
