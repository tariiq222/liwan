# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.addons.liwan_api.serializers.common import ref
from odoo.addons.liwan_finance.serializers.account import dump_booking_line
from odoo.addons.liwan_finance.serializers.parsing import parse_day, parse_id
from odoo.addons.liwan_hr.serializers.assets.common import reject_unknown
from odoo.addons.liwan_hr.serializers.expenses.custody import parse_amount, parse_note
from odoo.addons.liwan_hr.serializers.warnings.warning import parse_revision


def dump_posting_preview(claim, journal, lines, warnings):
    currency = claim.company_id.currency_id
    return {
        'date': claim.date.isoformat(),
        'journal': ref(journal),
        'funding': claim.funding,
        'lines': [{**dump_booking_line(claim.env, line), 'employee': ref(claim.env['hr.employee'].browse(line.get('employee_id')))} for line in lines],
        'debit': currency.round(sum(line['debit'] for line in lines)),
        'credit': currency.round(sum(line['credit'] for line in lines)),
        'warnings': warnings,
    }


def parse_booking(payload, extra=()):
    """``(revision, journal_id, day)`` of the body of a payment, an issue or a return; ``extra`` names the keys a return adds."""
    reject_unknown(payload, ('revision', 'journal_id', 'date', *extra))
    return parse_revision(payload), parse_id(payload.get('journal_id'), 'journal_id'), parse_day(payload.get('date'), 'date')


def parse_return(payload):
    """The checked body of a custody return: the booking fields, a positive amount and an optional note."""
    revision, journal_id, day = parse_booking(payload, ('amount', 'note'))
    return revision, journal_id, day, parse_amount(payload.get('amount')), parse_note(payload.get('note'))
