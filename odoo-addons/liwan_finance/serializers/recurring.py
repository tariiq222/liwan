# Part of Odoo. See LICENSE file for full copyright and licensing details.
from .analytic import distribution_shares, parse_distribution
from .common import dump_day, dump_ref
from .parsing import (
    parse_day,
    parse_id,
    parse_number,
    parse_text,
    reject_unknown,
    require_keys,
    require_nonempty,
)
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_finance.models.recurring_schedule import PERIODIC
from odoo.addons.liwan_finance.models.recurring_template import valid_formula


def dump_schedule(move):
    return {
        'auto_post': move.auto_post, 'until': dump_day(move.auto_post_until), 'origin_id': move.auto_post_origin_id.id or None,
        'author': dump_ref(move.liwan_recurring_author_id),
        'held': {'reason': move.liwan_hold_reason} if move.state == 'draft' and move.liwan_hold_reason else None,
    }


def dump_template(template):
    return {'id': template.id, 'name': template.name, 'journal': dump_ref(template.journal_id), 'ref': template.ref or ''}


def dump_template_detail(template):
    shares = distribution_shares(template.line_ids)
    return {**dump_template(template), 'lines': [{
        'id': line.id, 'sequence': line.sequence, 'name': line.name or '', 'direction': 'debit' if line.move_line_type == 'dr' else 'credit',
        'account': dump_ref(line.account_id), 'partner': dump_ref(line.partner_id), 'analytic_distribution': shares[line],
        'kind': line.type, 'formula': line.python_code if line.type == 'computed' else None,
    } for line in template.line_ids]}


def _invalid(field):
    return ApiError(422, 'invalid', f'Invalid {field}', field=field)


def parse_schedule(payload, day):
    if not isinstance(payload, dict):
        raise _invalid(field='schedule')
    keys = ('auto_post', 'until')
    require_keys(payload, keys)
    reject_unknown(payload, keys)
    frequency = payload['auto_post']
    if frequency not in ('at_date', *PERIODIC):
        raise _invalid(field='auto_post')
    end = parse_day(payload['until'], 'until') if payload['until'] is not None else False
    if end and (frequency == 'at_date' or end < day):
        raise _invalid(field='until')
    return {'auto_post': frequency, 'auto_post_until': end}


def _rows(rows, field):
    if not isinstance(rows, list):
        raise _invalid(field)
    sequences = set()
    for index, row in enumerate(rows):
        prefix = f'{field}[{index}].'
        if not isinstance(row, dict):
            raise _invalid(field)
        n = row.get('sequence')
        if type(n) is not int or not 0 < n <= 2147483647:
            raise _invalid(f'{prefix}sequence')
        if n in sequences:
            if field == 'amounts':
                raise ApiError(422, 'template_amounts_mismatch', 'Duplicate amount', field=field)
            raise _invalid(f'{prefix}sequence')
        sequences.add(n)
        yield prefix, row


def _lines(rows):
    items = list(_rows(rows, 'lines'))
    if len(items) < 2:
        raise _invalid(field='lines')
    sequences = {row['sequence'] for _, row in items}
    result = []
    for prefix, row in items:
        required = ('sequence', 'name', 'account_id', 'kind', 'direction')
        require_keys(row, required, prefix)
        reject_unknown(row, (*required, 'partner_id', 'analytic_distribution', 'formula'), prefix)
        if row['kind'] not in ('input', 'computed'):
            raise _invalid(prefix + 'kind')
        if row['direction'] not in ('debit', 'credit'):
            raise _invalid(prefix + 'direction')
        formula = row.get('formula')
        if isinstance(formula, str):
            formula = formula.strip()
        if ((row['kind'] == 'input' and 'formula' in row)
                or (row['kind'] == 'computed' and not valid_formula(formula, row['sequence'], sequences))):
            raise ApiError(422, 'template_formula_invalid', 'Invalid formula', field=prefix + 'formula')
        line = {'name': parse_text(row['name'], prefix + 'name', required=True), 'sequence': row['sequence'],
                'account_id': parse_id(row['account_id'], prefix + 'account_id'), 'type': row['kind'],
                'python_code': formula or False, 'move_line_type': 'dr' if row['direction'] == 'debit' else 'cr'}
        if row.get('partner_id') is not None:
            line['partner_id'] = parse_id(row['partner_id'], prefix + 'partner_id')
        if 'analytic_distribution' in row:
            line['analytic_distribution'] = parse_distribution(row['analytic_distribution'], prefix + 'analytic_distribution')
        result.append(line)
    return result


def parse_template(payload, *, patch):
    required = ('name', 'journal_id', 'lines')
    reject_unknown(payload, (*required, 'ref'))
    if patch:
        require_nonempty(payload)
    else:
        require_keys(payload, required)
    parsed = {}
    if 'name' in payload:
        parsed['name'] = parse_text(payload['name'], 'name', required=True)
    if 'journal_id' in payload:
        parsed['journal_id'] = parse_id(payload['journal_id'], 'journal_id')
    if 'ref' in payload:
        parsed['ref'] = parse_text(payload['ref'], 'ref')
    if 'lines' in payload:
        parsed['lines'] = _lines(payload['lines'])
    return parsed


def parse_generation(payload):
    reject_unknown(payload, ('date', 'ref', 'partner_id', 'amounts', 'schedule'))
    require_keys(payload, ('date', 'amounts'))
    day = parse_day(payload['date'], 'date')
    amounts = {}
    for prefix, row in _rows(payload['amounts'], 'amounts'):
        reject_unknown(row, ('sequence', 'amount'), prefix)
        amounts[row['sequence']] = parse_number(row.get('amount'), prefix + 'amount', minimum=0)
    return {
        'day': day, 'amounts': amounts, 'ref': parse_text(payload['ref'], 'ref') if 'ref' in payload else None,
        'partner_id': parse_id(payload['partner_id'], 'partner_id') if payload.get('partner_id') is not None else None,
        'schedule': parse_schedule(payload['schedule'], day) if 'schedule' in payload else None,
    }
