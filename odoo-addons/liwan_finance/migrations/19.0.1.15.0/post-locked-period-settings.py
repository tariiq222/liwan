# Part of Odoo. See LICENSE file for full copyright and licensing details.
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Ensure every company has a finance settings record and set ``liwan_opening_date`` on existing assets that
    carry non-zero opening-entry depreciation lines to the latest such line date.
    """
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    settings = env['liwan.finance.settings']
    for company in env['res.company'].with_context(active_test=False).search([], order='parent_path'):
        settings._liwan_ensure(company)

    lines = env['account.asset.line'].search([
        ('type', '=', 'depreciate'),
        ('init_entry', '=', True),
        ('amount', '!=', 0),
    ])
    latest_by_asset = {}
    for line in lines:
        asset = line.asset_id
        if asset.currency_id.is_zero(line.amount):
            continue
        prev = latest_by_asset.get(asset)
        if prev is None or line.line_date > prev:
            latest_by_asset[asset] = line.line_date

    updated_ids = []
    for asset, opening_date in latest_by_asset.items():
        if not asset.liwan_opening_date:
            asset.liwan_opening_date = opening_date
            updated_ids.append(asset.id)
    if updated_ids:
        _logger.info(
            'liwan_finance 19.0.1.15.0: set liwan_opening_date on %d assets: %s',
            len(updated_ids),
            sorted(updated_ids),
        )
