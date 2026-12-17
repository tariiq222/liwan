# Part of Odoo. See LICENSE file for full copyright and licensing details.
from collections import defaultdict
from datetime import timedelta

from .common import dump_day, dump_ref
from odoo.addons.liwan_finance.models.fx_basis import money

AMOUNTS = ('residual_currency', 'residual_company', 'rate', 'target', 'previous', 'adjustment')


def _summary(company, rows, limit, offset):
    currency = company.currency_id
    grouped = defaultdict(list)
    for row in rows:
        grouped[row['currency_id']].append(row['adjustment'])
    page = rows[offset:offset + limit]
    accounts = company.env['account.account'].browse([row['account_id'] for row in page])
    partners = company.env['res.partner'].browse([row['partner_id'] for row in page if row['partner_id']])
    names = {account.id: dump_ref(account) for account in accounts}
    parties = {partner.id: dump_ref(partner) for partner in partners}
    codes = {c.id: c.name for c in company.env['res.currency'].browse(list(grouped))}
    by_currency = []
    for currency_id, values in grouped.items():
        gain = money(currency, sum(value for value in values if value > 0))
        loss = money(currency, -sum(value for value in values if value < 0))
        by_currency.append({'currency': codes[currency_id], 'gain': gain, 'loss': loss, 'net': money(currency, gain - loss)})
    items = [{
        'currency': codes[row['currency_id']], 'account': names[row['account_id']], 'partner': parties.get(row['partner_id']),
        'item_id': row['item_id'] or None, 'date_maturity': dump_day(row['date_maturity']),
        **{key: row[key] for key in AMOUNTS},
    } for row in page]
    return {'by_currency': by_currency, 'lines': {'items': items, 'total': len(rows)}}


def _reversal_date(day, reversal):
    return dump_day(day + timedelta(days=1)) if reversal == 'next_day' else None


def dump_preview(company, data, limit, offset):
    report = _summary(company, data['lines'], limit, offset)
    totals = {key: money(company.currency_id, sum(row[key] for row in report['by_currency'])) for key in ('gain', 'loss', 'net')}
    return {
        **report, 'date': dump_day(data['date']), 'method': data['method'], 'reversal': data['reversal'],
        'reversal_date': _reversal_date(data['date'], data['reversal']), 'totals': totals,
        'rates': [{**rate, 'date': dump_day(rate['date'])} for rate in data['rates']], 'basis_digest': data['basis_digest'],
        'blockers': [{'code': code, 'details': details} for code, details in data['blockers']],
    }


def dump_run(run):
    gain, loss = run.line_ids._liwan_totals()
    return {
        'id': run.id, 'date': dump_day(run.date), 'state': run.state, 'method': run.method, 'reversal': run.reversal,
        'gain': gain, 'loss': loss, 'stale': run._liwan_stale(), 'move_id': run.move_id.id or None,
        'reversal_move_id': run.reversal_move_id.id or None,
    }


def dump_detail(run, limit, offset):
    rows = [{
        'account_id': row.account_id.id, 'partner_id': row.partner_id.id, 'item_id': row.item_id.id,
        'currency_id': row.currency_id.id, 'date_maturity': row.date_maturity, **{key: row[key] for key in AMOUNTS},
    } for row in run.line_ids]
    releases = run.env['account.move'].search([('liwan_fx_revaluation_id', '=', run.id), ('liwan_fx_role', '=', 'release')])
    return {
        **dump_run(run), **_summary(run.company_id, rows, limit, offset), 'revision': run.revision,
        'reversal_date': _reversal_date(run.date, run.reversal), 'basis_digest': run.basis_digest,
        'cancel_reason': run.cancel_reason or None, 'cancelled_by': dump_ref(run.cancelled_by_id),
        'cancel_move_ids': run.cancel_move_ids.ids, 'release_move_ids': releases.ids, 'can_cancel': run._liwan_can_cancel(),
    }
