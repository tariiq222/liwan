# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """Give every existing company, archived ones included, its finance settings record, parents before branches.

    A branch copies its parent's values (``liwan.finance.settings._liwan_ensure``); a root company takes the defaults,
    which keep Finance as it was before the switches existed (assets, budgets, analytic and multi-currency open).
    A company that already has a record is left as it is.
    """
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    settings = env['liwan.finance.settings']
    for company in env['res.company'].with_context(active_test=False).search([], order='parent_path'):
        settings._liwan_ensure(company)
