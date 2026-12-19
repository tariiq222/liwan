# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The wire shapes of the valuation state, the closing preview and the posted closing: field for field with
``packages/contracts/src/inventory/finance.ts``."""
from odoo import fields

from odoo.addons.liwan_inventory_finance.models.stock_closing import closing_digest


def _dump_line(line):
    """``{account {id, code, name}, debit, credit}`` of one preview or posted line ``(account, debit, credit)``."""
    account, debit, credit = line
    return {'account': {'id': account.id, 'code': account.code or '', 'name': account.name}, 'debit': debit, 'credit': credit}


def _dump_totals(lines):
    return {'debit': sum(line[1] for line in lines), 'credit': sum(line[2] for line in lines)}


def dump_valuation_state(company, in_use, deliveries_enabled, can_close):
    """The state the valuation page opens on: how stock is valued, whether real time is ready, what holds stock,
    whether sales already reduce it, and where this company's closing stands."""
    lines = company._liwan_closing_lines()
    last = company._get_last_closing_date()
    missing = company._liwan_stock_accounts_missing()
    return {
        'valuation': company.inventory_valuation,
        'cost_method': company.cost_method,
        'readiness': {'ready': not missing, 'missing': missing},
        'deliveries_enabled': deliveries_enabled,
        'in_use': in_use,
        'closing': {
            'last_date': fields.Date.to_date(last).isoformat() if last else None,
            'due': bool(lines),
            'lines': len(lines),
            'total_debit': sum(line[1] for line in lines),
        },
        'can_close': can_close,
    }


def dump_closing_preview(day, lines, blockers):
    """The lines the closing of ``day`` would post, their totals, the digest the post must repeat and why it is
    blocked (an empty list when it may run)."""
    return {
        'date': day.isoformat(),
        'lines': [_dump_line(line) for line in lines],
        'totals': _dump_totals(lines),
        'digest': closing_digest(lines),
        'blockers': blockers,
    }


def dump_closing_post(entry, lines):
    """The posted closing: its finance entry and the lines and totals it booked."""
    return {
        'entry': {'id': entry.id, 'name': entry.name, 'date': entry.date.isoformat()},
        'lines': [_dump_line(line) for line in lines],
        'totals': _dump_totals(lines),
    }
