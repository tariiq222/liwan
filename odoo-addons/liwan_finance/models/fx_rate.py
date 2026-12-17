# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Root-company quotations. Never use CE's future/1:1 fallback for a missing FX rate."""
from .posting_gate import locked_through, period_locked
from .setup_service import exchange_record
from odoo.addons.liwan_api.controllers.common import ApiError


def effective_rates(company, currencies, day):
    """Last actual rate by currency, preferring the root's series over global rates, like CE."""
    # Rates live on the root company (CE res_currency.py:126-129); a branch session still reads root rates.
    rows = company.env['res.currency.rate'].sudo().search([
        ('company_id', 'in', [company.root_id.id, False]), ('currency_id', 'in', currencies.ids), ('name', '<=', day),
    ], order='company_id.id, name desc, id desc')
    chosen = {}
    for row in rows:
        chosen.setdefault(row.currency_id.id, row)
    return chosen


def require_foreign(company, currency):
    if currency == company.currency_id:
        raise ApiError(422, 'invalid', 'The company currency cannot be changed here.', field='code')


def require_rate_open(company, currency, day):
    require_foreign(company, currency)
    floor = locked_through(company, exchange_record(company, 'currency_exchange_journal_id'))
    if floor and day <= floor:
        raise period_locked(field='date')


def require_unused_currency(company, currency):
    require_foreign(company, currency)
    # Currency active status is shared across the root and all descendant branches; inspect existence only.
    env = company.sudo().env
    base = [('currency_id', '=', currency.id)]
    scope = [('company_id', 'child_of', company.ids), *base]
    if (env['res.company'].search_count(base, limit=1)
            or env['account.move.line'].search_count([
                *scope, '|', ('parent_state', '=', 'draft'),
                '&', '&', '&', ('parent_state', '=', 'posted'), ('reconciled', '=', False),
                ('account_id.reconcile', '=', True), ('amount_residual_currency', '!=', 0),
            ], limit=1)
            or env['account.move'].search_count([*scope, ('state', '=', 'draft')], limit=1)
            or env['account.journal'].search_count(scope, limit=1)
            or env['account.account'].search_count([*base, ('company_ids', 'child_of', company.ids)], limit=1)):
        raise ApiError(422, 'currency_in_use', 'Settle open items and remove currency references before deactivation.')
