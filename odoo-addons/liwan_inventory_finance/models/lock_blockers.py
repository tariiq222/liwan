# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

FINANCE = 'finance.enabled'
INVENTORY = 'inventory.enabled'


class LiwanFinanceFxRevaluation(models.Model):
    """The year-end close and the fiscal-lock route already ask this model for what blocks a lock (``_liwan_lock_blockers``);
    the stock closing joins them here, so neither finance controller changes."""
    _inherit = 'liwan.finance.fx.revaluation'

    @api.model
    def _liwan_lock_blockers(self, company, day):
        """Add ``stock_closing_pending`` while a company of ``company``'s subtree that values stock at the closing (periodic)
        would still post lines on ``day``; ``details.count`` is the number of such companies, never a name. A tenant that
        values stock as it moves (real time) is not blocked."""
        blockers = super()._liwan_lock_blockers(company, day)
        service = self.env['liwan.entitlement.service']
        if company.inventory_valuation != 'periodic' or not (service._liwan_feature_read(INVENTORY) and service._liwan_feature_read(FINANCE)):
            return blockers
        pending = sum(1 for lines in company._liwan_stock_closing_gaps(day).values() if lines)
        if pending:
            blockers = [*blockers, ('stock_closing_pending', 'Post the stock closing first.', {'count': pending})]
        return blockers
