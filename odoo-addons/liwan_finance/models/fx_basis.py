# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Reconstruct the historical residual without writing or reconciling the source item."""
import hashlib
import json
from collections import defaultdict

from .fx_rate import effective_rates
from .posting_gate import is_period_locked
from .setup_service import EXCHANGE_FIELDS


def fingerprint(values):
    return hashlib.sha256(json.dumps(values, sort_keys=True, default=str).encode()).hexdigest()


def money(currency, value):
    return currency.round(value) + 0.0


def residual_at(item, day):
    foreign, local = item.amount_residual_currency, item.amount_residual
    for partial in item.matched_credit_ids:
        if partial.max_date > day:
            foreign += partial.debit_amount_currency
            local += partial.amount
    for partial in item.matched_debit_ids:
        if partial.max_date > day:
            foreign -= partial.credit_amount_currency
            local -= partial.amount
    return money(item.currency_id, foreign), money(item.company_currency_id, local)


def source_lines(company, day, method):
    domain = [
        ('company_id', '=', company.id), ('parent_state', '=', 'posted'), ('date', '<=', day),
        ('currency_id', '!=', company.currency_id.id), ('move_id.liwan_fx_role', '=', False),
    ]
    fixed = [('account_id.currency_id', '!=', False), ('account_id.currency_id', '!=', company.currency_id.id)]
    if method == 'open_items':
        domain += ['|', ('account_id.reconcile', '=', True), '&', *fixed]
    else:
        domain += fixed
    return company.env['account.move.line'].search(domain, order='id')


def positions(company, items, day):
    rows = []
    balances = defaultdict(lambda: [0.0, 0.0])
    for item in items:
        if not item.account_id.reconcile:
            amounts = balances[item.account_id, item.currency_id]
            amounts[0] += item.amount_currency
            amounts[1] += item.balance
        elif item.amount_currency:
            foreign, local = residual_at(item, day)
            if foreign:
                rows.append({
                    'account_id': item.account_id.id, 'currency_id': item.currency_id.id,
                    'partner_id': item.partner_id.id, 'item_id': item.id, 'date_maturity': item.date_maturity,
                    'residual_currency': foreign, 'residual_company': local,
                })
    for (account, currency), (foreign, local) in balances.items():
        rows.append({
            'account_id': account.id, 'currency_id': currency.id, 'partner_id': False, 'item_id': False,
            'date_maturity': False, 'residual_currency': money(currency, foreign),
            'residual_company': money(company.currency_id, local),
        })
    return rows


def key(line):
    return line.item_id.id, line.account_id.id, line.currency_id.id


def outstanding(company, item_ids=None):
    domain = [
        ('company_id', '=', company.id), ('liwan_fx_line_id', '!=', False),
        '|', ('parent_state', '=', 'posted'), '&', ('parent_state', '=', 'draft'), ('move_id.liwan_fx_role', '=', 'reversal'),
    ]
    if item_ids is not None:
        domain.append(('liwan_fx_line_id.item_id', 'in', item_ids))
    return company.env['account.move.line'].search(domain)


def missing_config(company):
    for name in EXCHANGE_FIELDS:
        record = company[name]
        if not record or not record.active:
            return name
        if name == 'currency_exchange_journal_id' and (record.company_id != company or record.type != 'general'):
            return name
        if name == 'income_currency_exchange_account_id' and record.internal_group != 'income':
            return name
        if name == 'expense_currency_exchange_account_id' and record.account_type not in ('expense', 'expense_other'):
            return name
    return None


def cross_rates(company, currencies, day):
    """As-of-day conversion rates from each foreign currency into ``company.currency_id``.

    Rates live on ``company.root_id`` (CE res_currency.py:126-129). ``root.currency_id`` defaults to technical
    rate ``1.0`` when unquoted, while a branch with a different currency requires an explicit ``<= day`` rate
    for its own currency so no 1:1 or future fallback can corrupt carrying values.
    """
    if not currencies:
        return {}, []
    root_currency = company.root_id.currency_id
    company_currency = company.currency_id
    rows = effective_rates(company, currencies | company_currency | root_currency, day)
    missing = set()
    if company_currency == root_currency:
        company_row = rows.get(company_currency.id)
        company_rate = company_row.rate if company_row else 1.0
    elif company_currency.id in rows:
        company_row = rows[company_currency.id]
        company_rate = company_row.rate
    else:
        company_row = None
        company_rate = None
        missing.add(company_currency.name)
    quotes = {}
    for currency in sorted(currencies, key=lambda item: item.name):
        foreign_row = rows.get(currency.id)
        if foreign_row:
            foreign_rate = foreign_row.rate
        elif currency == root_currency:
            foreign_rate = 1.0
        else:
            missing.add(currency.name)
            continue
        if company_rate is None:
            continue
        dates = [row.name for row in (company_row, foreign_row) if row]
        quotes[currency.id] = {
            'currency': currency.name,
            'date': max(dates),
            'rate': company_rate / foreign_rate,
        }
    return quotes, sorted(missing)


def snapshot(company, day, method, reversal, *, run=None, sources=None):
    if sources is None:
        sources = source_lines(company, day, method)
    rows = positions(company, sources, day)
    previous = defaultdict(float)
    if run:
        # Later runs and releases do not retroactively change the amount carried INTO this run.
        previous.update({key(line): line.previous for line in run.line_ids})
    else:
        for aml in outstanding(company):
            previous[key(aml.liwan_fx_line_id)] += aml.balance
    currency = company.currency_id
    rows = [
        row for row in rows
        if row['item_id']
        or row['residual_currency']
        or row['residual_company']
        or money(currency, previous[row['item_id'], row['account_id'], row['currency_id']])
    ]
    currencies = company.env['res.currency'].browse(sorted({row['currency_id'] for row in rows}))
    rates, missing = cross_rates(company, currencies, day)
    quotes = list(rates.values())
    ready = []
    for row in rows:
        if row['currency_id'] not in rates:
            continue
        rate = rates[row['currency_id']]['rate']
        target = money(currency, money(currency, row['residual_currency'] * rate) - row['residual_company'])
        prior = money(currency, previous[row['item_id'], row['account_id'], row['currency_id']])
        ready.append({**row, 'rate': rate, 'target': target, 'previous': prior, 'adjustment': money(currency, target - prior)})
    digest = fingerprint([company.id, day, method, reversal, ready, quotes, missing])
    return {'date': day, 'method': method, 'reversal': reversal, 'rates': quotes, 'missing': missing,
            'basis_digest': digest, 'rate_digest': fingerprint(quotes), 'lines': ready}


def preview(company, day, *, sources=None):
    env = company.env
    settings = env['liwan.finance.settings']._liwan_choices(company)
    result = snapshot(company, day, settings['fx_revaluation_method'], settings['fx_reversal'], sources=sources)
    blockers = []
    latest = env['liwan.finance.fx.revaluation']._liwan_latest(company)
    if latest and latest.date >= day:
        blockers.append(('fx_revaluation_exists' if latest.date == day else 'fx_revaluation_later_exists', {}))
    if is_period_locked(day, company.currency_exchange_journal_id, company=company):
        blockers.append(('period_locked', {'field': 'date'}))
    if field := missing_config(company):
        blockers.append(('exchange_config_missing', {'field': field}))
    if result['missing']:
        blockers.append(('missing_exchange_rate', {'currencies': result['missing']}))
    return {**result, 'blockers': blockers}
