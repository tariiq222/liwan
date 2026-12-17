# Part of Odoo. See LICENSE file for full copyright and licensing details.
from math import isfinite
from sys import float_info

from odoo import fields

from .common import dump_day
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_finance.models.fx_rate import effective_rates


def parse_rate(value, field='rate'):
    if (type(value) not in (int, float) or value <= 0 or value > float_info.max
            or not isfinite(value) or not isfinite(1 / value)):
        raise ApiError(422, 'invalid', 'The rate must be a positive finite number.', field=field)
    return value


def quote(row):
    return {'date': dump_day(row.name), 'rate': row.inverse_company_rate}


def dump_rate(row):
    return {'id': row.id, **quote(row), 'company_id': row.company_id.id or None}


def dump_currencies(company, currencies):
    rates = effective_rates(company, currencies, fields.Date.context_today(company))
    return [{
        'code': currency.name, 'name': currency.full_name or currency.name, 'symbol': currency.symbol or '',
        'active': currency.active, 'is_company_currency': currency == company.currency_id,
        'latest_rate': quote(rates[currency.id]) if currency.id in rates else None,
    } for currency in currencies]
