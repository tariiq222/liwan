# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The official riyal sign on Saudi customer invoices, without changing currency data."""
import base64
from functools import lru_cache

from markupsafe import Markup, escape

from odoo import api, models
from odoo.tools import file_open


@lru_cache(maxsize=1)
def _riyal_data_uri():
    with file_open('liwan_finance/static/src/img/riyal.svg', 'rb') as icon:
        return 'data:image/svg+xml;base64,' + base64.b64encode(icon.read()).decode('ascii')


class IrQwebFieldMonetary(models.AbstractModel):
    _inherit = 'ir.qweb.field.monetary'

    @api.model
    def _liwan_sa_riyal_data_uri(self):
        return _riyal_data_uri()

    @api.model
    def value_to_html(self, value, options):
        formatted = super().value_to_html(value, options)
        currency = options['display_currency']
        if not self.env.context.get('liwan_sa_invoice_money') or currency.name != 'SAR':
            return formatted
        # Only trim the native converter's exact escaped currency affix, preserving every numeric span and option.
        number = str(formatted)
        symbol = currency.symbol or ''
        if currency.position == 'before':
            affix = str(escape(symbol + '\N{NO-BREAK SPACE}'))
            if not number.startswith(affix):
                return formatted
            number = number[len(affix):]
        else:
            affix = str(escape('\N{NO-BREAK SPACE}' + symbol))
            if not number.endswith(affix):
                return formatted
            number = number[:-len(affix)]
        return Markup(
            '<span class="liwan-currency-amount" dir="ltr" data-currency="SAR">'
            '<img class="liwan-riyal-symbol" alt="ريال سعودي" src="{}"/>{}</span>',
        ).format(_riyal_data_uri(), Markup(number))
