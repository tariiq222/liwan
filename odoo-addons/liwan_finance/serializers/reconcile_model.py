# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Shapes of the bank reconciliation rules (stock ``account.reconcile.model``) and their counterpart lines."""
from .analytic import distribution_shares, parse_distribution
from .common import dump_ref
from .parsing import (
    parse_id,
    parse_id_list,
    parse_number,
    parse_text,
    reject_unknown,
    require_keys,
    require_nonempty,
)
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_finance.models.safe_regex import (
    MAX_REGEX_LINES,
    check,
    compile_safe,
)

MATCH_AMOUNTS = ('lower', 'greater', 'between')
MATCH_LABELS = ('contains', 'not_contains', 'match_regex')
AMOUNT_TYPES = ('percentage', 'percentage_st_line', 'fixed', 'regex')
MAX_LINES = 20
RULE_FIELDS = frozenset({
    'name', 'sequence', 'match_journal_ids', 'match_partner_ids', 'match_amount', 'match_amount_min', 'match_amount_max',
    'match_label', 'match_label_param', 'lines',
})
LINE_FIELDS = frozenset({'sequence', 'account_id', 'partner_id', 'label', 'amount_type', 'amount_string', 'tax_ids', 'analytic_distribution'})


def dump_reconcile_model_line(line, shares):
    return {
        'id': line.id,
        'sequence': line.sequence,
        'account': dump_ref(line.account_id),
        'partner': dump_ref(line.partner_id),
        'label': line.label or '',
        'amount_type': line.amount_type,
        'amount_string': line.amount_string,
        'taxes': [dump_ref(tax) for tax in line.tax_ids],
        'analytic_distribution': shares[line],
    }


def dump_reconcile_model(rule):
    shares = distribution_shares(rule.line_ids)
    return {
        'id': rule.id,
        'name': rule.name,
        'active': rule.active,
        'sequence': rule.sequence,
        'configured': rule._liwan_is_configured(),
        'match_journals': [dump_ref(journal) for journal in rule.match_journal_ids],
        'match_partners': [dump_ref(partner) for partner in rule.match_partner_ids],
        'match_amount': rule.match_amount or None,
        'match_amount_min': rule.match_amount_min,
        'match_amount_max': rule.match_amount_max,
        'match_label': rule.match_label or None,
        'match_label_param': rule.match_label_param or '',
        'lines': [dump_reconcile_model_line(line, shares) for line in rule.line_ids],
    }


def dump_reconcile_models(rules):
    return [dump_reconcile_model(rule) for rule in rules]


def _parse_regex(value, field, *, needs_group):
    """A pattern inside the bounded subset of ``safe_regex`` (it runs on text from the bank), with a capture group when
    ``needs_group``; 422 ``invalid`` on ``field`` otherwise."""
    text = parse_text(value, field, required=True)
    if reason := check(text):
        raise ApiError(422, 'invalid', f'{field} {reason}', field=field)
    if needs_group and not compile_safe(text).groups:
        raise ApiError(422, 'invalid', f'{field} needs a capture group around the amount', field=field)
    return text


def _parse_amount_string(amount_type, value, field):
    """The amount of a counterpart line as text: a percentage of 0-100, a positive fixed amount, or a pattern."""
    if amount_type == 'regex':
        return _parse_regex(value, field, needs_group=True)
    if isinstance(value, str):
        try:
            value = float(value)
        except ValueError:
            raise ApiError(422, 'invalid', f'{field} must be a number', field=field) from None
    number = parse_number(value, field, minimum=0, exclusive_minimum=True, maximum=100 if amount_type != 'fixed' else None)
    return str(number)


def _parse_line(item, index):
    prefix = f'lines[{index}].'
    if not isinstance(item, dict):
        raise ApiError(422, 'invalid', f'lines[{index}] must be an object', field=f'lines[{index}]')
    reject_unknown(item, LINE_FIELDS, prefix)
    require_keys(item, ('account_id', 'amount_type', 'amount_string'), prefix)
    if item['amount_type'] not in AMOUNT_TYPES:
        raise ApiError(422, 'invalid', f'amount_type must be one of {", ".join(AMOUNT_TYPES)}', field=prefix + 'amount_type')
    parsed = {
        'account_id': parse_id(item['account_id'], prefix + 'account_id'),
        'amount_type': item['amount_type'],
        'amount_string': _parse_amount_string(item['amount_type'], item['amount_string'], prefix + 'amount_string'),
    }
    if 'sequence' in item:
        parsed['sequence'] = int(parse_number(item['sequence'], prefix + 'sequence', minimum=0))
    if item.get('partner_id') is not None:
        parsed['partner_id'] = parse_id(item['partner_id'], prefix + 'partner_id')
    if 'label' in item:
        parsed['label'] = parse_text(item['label'], prefix + 'label')
    if 'tax_ids' in item:
        parsed['tax_ids'] = parse_id_list(item['tax_ids'], prefix + 'tax_ids')
    if 'analytic_distribution' in item:
        parsed['analytic_distribution'] = parse_distribution(item['analytic_distribution'], prefix + 'analytic_distribution')
    return parsed


def _parse_conditions(payload):
    """The condition keys present in ``payload``; a mode clears the parameters it does not use."""
    parsed = {}
    for field in ('match_journal_ids', 'match_partner_ids'):
        if field in payload:
            parsed[field] = parse_id_list(payload[field], field)
    if 'match_amount' in payload:
        mode = payload['match_amount']
        if mode is not None and mode not in MATCH_AMOUNTS:
            raise ApiError(422, 'invalid', f'match_amount must be one of {", ".join(MATCH_AMOUNTS)} or null', field='match_amount')
        parsed['match_amount'] = mode
    for field in ('match_amount_min', 'match_amount_max'):
        if field in payload:
            parsed[field] = parse_number(payload[field], field)
    if 'match_label' in payload:
        mode = payload['match_label']
        if mode is not None and mode not in MATCH_LABELS:
            raise ApiError(422, 'invalid', f'match_label must be one of {", ".join(MATCH_LABELS)} or null', field='match_label')
        parsed['match_label'] = mode
    if 'match_label_param' in payload:
        parsed['match_label_param'] = parse_text(payload['match_label_param'], 'match_label_param')
    return parsed


def _require_few_regex_lines(lines):
    """422 ``invalid`` on the ``amount_type`` of the first line past ``MAX_REGEX_LINES`` that reads its amount from the label."""
    regex_indexes = [index for index, line in enumerate(lines) if line['amount_type'] == 'regex']
    if len(regex_indexes) > MAX_REGEX_LINES:
        raise ApiError(
            422, 'invalid', f'a rule may read the amount of at most {MAX_REGEX_LINES} lines from the label',
            field=f'lines[{regex_indexes[MAX_REGEX_LINES]}].amount_type',
        )


def _parse_rule_fields(payload):
    parsed = _parse_conditions(payload)
    if 'name' in payload:
        parsed['name'] = parse_text(payload['name'], 'name', required=True)
    if 'sequence' in payload:
        parsed['sequence'] = int(parse_number(payload['sequence'], 'sequence', minimum=0))
    if 'lines' in payload:
        lines = payload['lines']
        if not isinstance(lines, list) or not 1 <= len(lines) <= MAX_LINES:
            raise ApiError(422, 'invalid', f'lines must have 1 to {MAX_LINES} items', field='lines')
        parsed['lines'] = [_parse_line(item, index) for index, item in enumerate(lines)]
        _require_few_regex_lines(parsed['lines'])
    return parsed


def parse_rule_create(payload):
    reject_unknown(payload, RULE_FIELDS)
    require_keys(payload, ('name', 'lines'))
    return _parse_rule_fields(payload)


def parse_rule_patch(payload):
    reject_unknown(payload, RULE_FIELDS)
    require_nonempty(payload)
    return _parse_rule_fields(payload)


def validate_conditions(state):
    """422 unless ``state`` (the conditions the rule will hold) names one, with the parameters its modes need.

    ``state`` holds ``match_journal_ids``, ``match_partner_ids``, ``match_amount``, ``match_amount_min``,
    ``match_amount_max``, ``match_label`` and ``match_label_param``.
    """
    if not (state['match_partner_ids'] or state['match_amount'] or state['match_label']):
        raise ApiError(422, 'invalid', 'a rule needs a condition: partners, an amount or a label', field='match_label')
    mode = state['match_amount']
    if mode == 'between' and state['match_amount_min'] > state['match_amount_max']:
        raise ApiError(422, 'invalid', 'match_amount_min must not exceed match_amount_max', field='match_amount_min')
    if state['match_label']:
        if not state['match_label_param'].strip():
            raise ApiError(422, 'invalid', 'match_label_param is required with match_label', field='match_label_param')
        if state['match_label'] == 'match_regex':
            _parse_regex(state['match_label_param'], 'match_label_param', needs_group=False)


def normalized_conditions(parsed, current):
    """The condition values a write stores: ``parsed`` over ``current``, the parameters a mode does not use cleared."""
    state = {**current, **{key: value for key, value in parsed.items() if key in current}}
    if not state['match_amount']:
        state['match_amount_min'] = state['match_amount_max'] = 0.0
    elif state['match_amount'] == 'lower':
        state['match_amount_min'] = 0.0
    elif state['match_amount'] == 'greater':
        state['match_amount_max'] = 0.0
    if not state['match_label']:
        state['match_label_param'] = ''
    return state


def current_conditions(rule):
    return {
        'match_journal_ids': rule.match_journal_ids.ids, 'match_partner_ids': rule.match_partner_ids.ids,
        'match_amount': rule.match_amount or None, 'match_amount_min': rule.match_amount_min, 'match_amount_max': rule.match_amount_max,
        'match_label': rule.match_label or None, 'match_label_param': rule.match_label_param or '',
    }
