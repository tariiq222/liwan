# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_api.serializers.common import ref
from odoo.addons.liwan_finance.serializers.parsing import parse_day, parse_id
from odoo.addons.liwan_hr.serializers.assets.common import reject_unknown
from odoo.addons.liwan_hr.serializers.warnings.warning import parse_revision


def _dump_line(env, line):
    analytic = env['account.analytic.account'].browse(int(next(iter(line.get('analytic_distribution', {})), 0)))
    account = env['account.account'].browse(line['account_id'])
    return {
        'account': {'id': account.id, 'code': account.code, 'name': account.name},
        'analytic_account': ref(analytic),
        'employee': ref(env['hr.employee'].browse(line.get('employee_id'))),
        'debit': line['debit'],
        'credit': line['credit'],
    }


def dump_posting_preview(claim, journal, lines, warnings):
    currency = claim.company_id.currency_id
    return {
        'date': claim.date.isoformat(),
        'journal': ref(journal),
        'funding': claim.funding,
        'lines': [_dump_line(claim.env, line) for line in lines],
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
    amount = payload.get('amount')
    if isinstance(amount, bool) or not isinstance(amount, int | float) or amount <= 0:
        raise ApiError(422, 'invalid', 'amount must be a positive amount', field='amount')
    note = payload.get('note')
    if note is not None and (not isinstance(note, str) or not note.strip()):
        raise ApiError(422, 'invalid', 'note must not be empty', field='note')
    return revision, journal_id, day, float(amount), note.strip() if note else None
