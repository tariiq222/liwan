# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

from odoo.addons.liwan_finance.models.posting_gate import PostingKind, PostingRefused


class AccountMove(models.Model):
    _inherit = 'account.move'

    @api.model
    def _liwan_posting_kinds(self):
        """The two origins of a stock entry. Neither carries a policy, so neither is controlled: a tenant's approval policy
        for plain entries never refuses a stock adjustment, a scrap or a closing, which no user chooses to post."""
        return {
            **super()._liwan_posting_kinds(),
            'stock_valuation': PostingKind('stock_valuation'), 'stock_closing': PostingKind('stock_closing'),
        }

    def _liwan_posting_kind(self):
        """An entry stock made for a stock move (``stock_move_ids`` is stock's own marker) is a ``stock_valuation`` entry.
        The closing is marked by its route (``_liwan_as_posting_kind('stock_closing')``) and has no stock move."""
        self.ensure_one()
        if self.env.context.get('liwan_posting_kind') is None and self.move_type == 'entry' and self.stock_move_ids:
            return self._liwan_posting_kinds()['stock_valuation']
        return super()._liwan_posting_kind()

    def button_draft(self):
        """A valuation entry follows its stock move; resetting it to draft would leave the move valued by nothing (a reversal
        stays possible)."""
        if self.stock_move_ids:
            raise PostingRefused(self.env._('A stock valuation entry follows its stock move and cannot be reset to draft.'), 'stock_managed')
        return super().button_draft()
