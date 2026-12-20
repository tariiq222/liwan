# Part of Odoo. See LICENSE file for full copyright and licensing details.
from .common import dump_day, dump_number, dump_ref, mask_guarded_lines
from .parsing import (
    parse_day,
    parse_id,
    parse_id_list,
    parse_number,
    parse_text,
    reject_unknown,
    require_keys,
)
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_finance.models.bank_rule_engine import Previews, line_amounts
from odoo.addons.liwan_finance.models.finance_settings import RULES_WITH_REVIEW

STATEMENT_FIELDS = frozenset({'journal_id', 'date', 'name', 'balance_start', 'balance_end_real', 'lines'})
STATEMENT_LINE_FIELDS = frozenset({'date', 'payment_ref', 'partner_id', 'amount', 'foreign_currency', 'amount_currency'})
STATEMENT_PATCH_FIELDS = frozenset({'name', 'balance_start', 'balance_end_real'})
RECONCILE_FIELDS = frozenset({'move_line_ids', 'account_id', 'label', 'reconcile_model_id'})
PROPOSAL_FIELDS = frozenset({'proposal_id'})
PROPOSAL_REJECT_FIELDS = PROPOSAL_FIELDS | {'reason'}
PROPOSALS_CONFIRM_FIELDS = frozenset({'proposal_ids'})
MAX_BATCH_PROPOSALS = 200
MAX_STATEMENT_LINES = 500


def dump_rule_lines(computation):
    """The lines a rule books, signed like journal items (positive debit, negative credit)."""
    return [
        {
            'account': dump_ref(part['account']), 'partner': dump_ref(part['partner']), 'label': part['label'],
            'amount': part['amount'], 'company_amount': part['company_amount'],
            'taxes': [dump_ref(tax) for tax in part['taxes']], 'analytic_distribution': part['shares'],
        }
        for part in computation.lines
    ]


def dump_rule_booking(rule, computation):
    """The rule and what it books, the common part of a proposal and of an automatic-matching answer."""
    return {
        'rule': {'id': rule.id, 'name': rule.name},
        'lines': dump_rule_lines(computation),
        'total': computation.total,
        'company_total': computation.company_total,
        'balanced': computation.balanced,
    }


def dump_bank_line(line, proposal=None):
    """A statement line; ``proposal`` is its pending rule proposal as ``dump_rule_proposal`` gives it."""
    return {
        'id': line.id,
        'date': dump_day(line.date),
        'payment_ref': line.payment_ref or '',
        'partner': dump_ref(line.partner_id),
        'amount': line.amount,
        'foreign_currency': line.foreign_currency_id.name or None,
        'amount_currency': line.amount_currency if line.foreign_currency_id else None,
        'is_reconciled': line.is_reconciled,
        # Stock amount_residual is the suspense side, signed against the line, in the currency the line was paid in
        # (its foreign currency, else its journal's); the contract gives what is still to clear in the line's own sign,
        # which the open items it is matched with carry too (``amount_residual_line_currency`` in the same currency).
        'amount_residual': -line.amount_residual,
        'proposal': proposal,
    }


def dump_bank_lines(lines):
    """The statement lines in the order given; the pending proposals of all of them are read together.

    A proposal is shown only while its company matches with review (a leftover of a switch back to ``certain_only`` is
    never offered), and one whose rule can no longer propose, or whose patterns find the matching time of the request
    (``MATCH_SECONDS``, for all the lines together) spent, is shown as clearing nothing (``balanced`` false, no lines).
    """
    settings = lines.env['liwan.finance.settings']
    reviewing = lines.company_id.filtered(lambda company: settings._liwan_choice('auto_match_scope', company) == RULES_WITH_REVIEW)
    open_lines = lines.filtered(lambda line: line.company_id in reviewing and not line.is_reconciled)
    proposals = lines.env['liwan.finance.bank.proposal'].search([('statement_line_id', 'in', open_lines.ids), ('state', '=', 'pending')])
    previews = Previews(lines.env)
    by_line = {proposal.statement_line_id.id: proposal for proposal in proposals}
    return [
        dump_bank_line(line, dump_rule_proposal(by_line[line.id], *previews.of(line, by_line[line.id].reconcile_model_id)))
        if line.id in by_line else dump_bank_line(line)
        for line in lines
    ]


def dump_rule_proposal(proposal, rule, computation):
    """A pending proposal; ``refusal`` names the code that keeps it from clearing the line (a vendor withholding refusal of
    the rule's lines), only when there is one."""
    refusal = {'refusal': computation.refusal} if computation.refusal else {}
    return {'id': proposal.id, 'state': proposal.state, **dump_rule_booking(rule, computation), **refusal}


def dump_bank_statement(statement):
    return {
        'id': statement.id,
        'name': statement.name or '',
        'date': dump_day(statement.date),
        'journal': dump_ref(statement.journal_id),
        'currency': statement.currency_id.name,
        'balance_start': statement.balance_start,
        'balance_end': statement.balance_end,
        'balance_end_real': statement.balance_end_real,
        'lines_count': len(statement.line_ids),
    }


def dump_bank_statements(statements):
    return [dump_bank_statement(statement) for statement in statements]


def dump_bank_statement_detail(statement):
    return {
        **dump_bank_statement(statement),
        'lines': dump_bank_lines(statement.line_ids.sorted(lambda line: (line.date, line.sequence, line.id))),
    }


def _estimated_exchange_difference(move_line, statement_line, amounts):
    """The gain (positive) or loss in the company currency of settling the item with the line at the rate the bank applied.

    Only an item in the currency the line was paid in, not the company's, has one; the settled share is what both can
    clear of that currency.
    """
    currency, amount, company_amount = amounts
    company_currency = move_line.company_currency_id
    if currency == company_currency or move_line.currency_id != currency or not amount or not move_line.amount_residual_currency:
        return 0.0
    settled = min(abs(move_line.amount_residual_currency), abs(amount))
    bank_value = abs(company_amount) * settled / abs(amount)
    item_value = abs(move_line.amount_residual) * settled / abs(move_line.amount_residual_currency)
    difference = bank_value - item_value if statement_line.amount > 0 else item_value - bank_value
    return company_currency.round(difference) + 0.0


def _residual_in_line_currency(move_line, statement_line, currency):
    """What is left of the item in ``currency``, the transaction currency of the line, as the booking counts it: its own
    residual in that currency when the item is in it, else its company-currency residual converted at the line's date."""
    if move_line.currency_id == currency:
        return move_line.amount_residual_currency
    company = statement_line.company_id
    return company.currency_id._convert(move_line.amount_residual, currency, company, statement_line.date)


def dump_reconcile_proposal(move_line, statement_line, amounts):
    """An open journal item the statement line could be matched with; ``exact`` when it clears the line to the cent.

    ``amounts`` is ``line_amounts(statement_line)``, read once for all the items."""
    company_currency = move_line.company_currency_id
    currency, amount, _company_amount = amounts
    if currency != company_currency and move_line.currency_id == currency:
        exact = currency.is_zero(abs(move_line.amount_residual_currency) - abs(amount))
    else:
        exact = statement_line.currency_id == company_currency and company_currency.is_zero(
            abs(move_line.amount_residual) - abs(statement_line.amount),
        )
    return {
        'id': move_line.id,
        'date': dump_day(move_line.date),
        'entry': dump_number(move_line.move_id.name),
        'label': move_line.name or '',
        'partner': dump_ref(move_line.partner_id),
        'account': dump_ref(move_line.account_id),
        'currency': move_line.currency_id.name,
        'amount_residual': move_line.amount_residual,
        'amount_residual_currency': move_line.amount_residual_currency,
        'amount_residual_line_currency': _residual_in_line_currency(move_line, statement_line, currency),
        'estimated_exchange_difference': _estimated_exchange_difference(move_line, statement_line, amounts),
        'exact': exact,
    }


def dump_reconcile_proposals(candidates, statement_line):
    """The open items ``candidates`` the caller may match ``statement_line`` with, the guarded ones under their label.

    A proposal is one matchable item: its id and its residual are what the reconcile call sends, so a guarded item
    keeps both and only loses its own text and the partner it names.
    """
    amounts = line_amounts(statement_line)
    return mask_guarded_lines(candidates, lambda item: dump_reconcile_proposal(item, statement_line, amounts), 'label')


def _suspense_of(data):
    """The suspense line of OCA reconcile lines: what they leave over, signed against the statement line; None when none."""
    return next((entry for entry in data if entry['kind'] == 'suspense'), None)


def _cleared(line, entries):
    """``(transaction currency, company currency)`` that ``entries`` (OCA reconcile lines of one item) clear of ``line``,
    in the line's sign, counted the way OCA's suspense line counts them (its own ``_recompute_suspense_line``)."""
    if not entries:
        return 0.0, 0.0
    suspense = _suspense_of(line._recompute_suspense_line([dict(entry) for entry in entries], 0, False)['data'])
    return (suspense['currency_amount'], suspense['amount']) if suspense else (0.0, 0.0)


def dump_reconcile_preview(line, items):
    """What the reconciliation of ``line`` OCA holds now (its ``reconcile_data_info`` after ``items`` were added, in their
    order) settles: per item, what it clears of the line (``settled``, in the line's transaction currency, and
    ``settled_company``), what stays open of it in its own currency (``open_residual``) and the exchange gain (positive) or
    loss it books in the company currency; and what is left of the line for an account or a rule (``left``,
    ``left_company``), all in the line's sign."""
    currency = line_amounts(line)[0]
    company_currency = line.company_id.currency_id
    data = line.reconcile_data_info['data']
    answer_items = []
    for item in items:
        entries = [entry for entry in data if item.id in entry.get('counterpart_line_ids', [])]
        exchange = [entry for entry in data if entry.get('is_exchange_counterpart') and entry.get('original_exchange_line_id') == item.id]
        settled, settled_company = _cleared(line, entries)
        answer_items.append({
            'id': item.id,
            'currency': item.currency_id.name,
            'settled': currency.round(settled) + 0.0,
            'settled_company': company_currency.round(settled_company) + 0.0,
            'open_residual': item.currency_id.round(item.amount_residual_currency + sum(entry['currency_amount'] for entry in entries)) + 0.0,
            'exchange_difference': company_currency.round(-sum(entry['amount'] for entry in exchange)) + 0.0,
        })
    suspense = _suspense_of(data)
    return {
        'currency': currency.name,
        'company_currency': company_currency.name,
        'items': answer_items,
        'left': currency.round(-suspense['currency_amount']) + 0.0 if suspense else 0.0,
        'left_company': company_currency.round(-suspense['amount']) + 0.0 if suspense else 0.0,
    }


def _parse_statement_line(item, index):
    prefix = f'lines[{index}].'
    if not isinstance(item, dict):
        raise ApiError(422, 'invalid', f'lines[{index}] must be an object', field=f'lines[{index}]')
    reject_unknown(item, STATEMENT_LINE_FIELDS, prefix)
    require_keys(item, ('date', 'payment_ref', 'amount'), prefix)
    amount = parse_number(item['amount'], prefix + 'amount')
    if not amount:
        raise ApiError(422, 'invalid', f'{prefix}amount must not be zero', field=prefix + 'amount')
    parsed = {
        'date': parse_day(item['date'], prefix + 'date'),
        'payment_ref': parse_text(item['payment_ref'], prefix + 'payment_ref', required=True),
        'amount': amount,
    }
    if item.get('partner_id') is not None:
        parsed['partner_id'] = parse_id(item['partner_id'], prefix + 'partner_id')
    if ('foreign_currency' in item) != ('amount_currency' in item):
        raise ApiError(422, 'invalid', 'foreign_currency and amount_currency go together', field=prefix + 'amount_currency')
    if 'foreign_currency' in item:
        parsed['foreign_currency'] = parse_text(item['foreign_currency'], prefix + 'foreign_currency', required=True)
        parsed['amount_currency'] = parse_number(item['amount_currency'], prefix + 'amount_currency')
        if not parsed['amount_currency'] or (parsed['amount_currency'] > 0) != (amount > 0):
            raise ApiError(
                422, 'invalid', f'{prefix}amount_currency must be nonzero and have the sign of the amount', field=prefix + 'amount_currency',
            )
    return parsed


def parse_statement_create(payload):
    """Validate a bank statement body (shape only; the journal and partners are resolved by the route)."""
    reject_unknown(payload, STATEMENT_FIELDS)
    require_keys(payload, ('journal_id', 'date', 'lines'))
    lines = payload['lines']
    if not isinstance(lines, list) or not lines:
        raise ApiError(422, 'invalid', 'lines must be a non-empty list', field='lines')
    if len(lines) > MAX_STATEMENT_LINES:
        raise ApiError(422, 'invalid', f'lines must have at most {MAX_STATEMENT_LINES} items', field='lines')
    parsed = {
        'journal_id': parse_id(payload['journal_id'], 'journal_id'),
        'date': parse_day(payload['date'], 'date'),
        'lines': [_parse_statement_line(item, index) for index, item in enumerate(lines)],
    }
    if 'name' in payload:
        parsed['name'] = parse_text(payload['name'], 'name', required=True)
    for field in ('balance_start', 'balance_end_real'):
        if field in payload:
            parsed[field] = parse_number(payload[field], field)
    return parsed


def parse_reconcile(payload):
    """Validate a reconciliation body: journal items to match and/or the account for the remainder."""
    reject_unknown(payload, RECONCILE_FIELDS)
    parsed = {
        'move_line_ids': parse_id_list(payload['move_line_ids'], 'move_line_ids') if 'move_line_ids' in payload else [],
    }
    if payload.get('account_id') is not None:
        parsed['account_id'] = parse_id(payload['account_id'], 'account_id')
    if 'label' in payload:
        parsed['label'] = parse_text(payload['label'], 'label', required=True)
    if payload.get('reconcile_model_id') is not None:
        parsed['reconcile_model_id'] = parse_id(payload['reconcile_model_id'], 'reconcile_model_id')
    if not parsed['move_line_ids'] and 'account_id' not in parsed and 'reconcile_model_id' not in parsed:
        raise ApiError(422, 'invalid', 'move_line_ids, account_id or reconcile_model_id is required', field='move_line_ids')
    if 'label' in parsed and 'account_id' not in parsed:
        raise ApiError(422, 'invalid', 'label needs account_id', field='label')
    if 'reconcile_model_id' in parsed and ('account_id' in parsed or 'label' in parsed):
        raise ApiError(422, 'invalid', 'reconcile_model_id excludes account_id and label', field='reconcile_model_id')
    return parsed


def parse_proposal_confirm(payload):
    reject_unknown(payload, PROPOSAL_FIELDS)
    require_keys(payload, ('proposal_id',))
    return parse_id(payload['proposal_id'], 'proposal_id')


def parse_proposal_reject(payload):
    """``(proposal id, reason)`` of a rejection; the reason is optional."""
    reject_unknown(payload, PROPOSAL_REJECT_FIELDS)
    require_keys(payload, ('proposal_id',))
    reason = parse_text(payload['reason'], 'reason') if payload.get('reason') is not None else ''
    return parse_id(payload['proposal_id'], 'proposal_id'), reason or False


def parse_proposals_confirm(payload):
    reject_unknown(payload, PROPOSALS_CONFIRM_FIELDS)
    require_keys(payload, ('proposal_ids',))
    ids = parse_id_list(payload['proposal_ids'], 'proposal_ids')
    if not 1 <= len(ids) <= MAX_BATCH_PROPOSALS:
        raise ApiError(422, 'invalid', f'proposal_ids must have 1 to {MAX_BATCH_PROPOSALS} ids', field='proposal_ids')
    return ids


def parse_statement_patch(payload):
    """The header of a statement can be corrected: its name and its opening and closing balances."""
    reject_unknown(payload, STATEMENT_PATCH_FIELDS)
    if not payload:
        raise ApiError(422, 'invalid', 'no fields to update')
    parsed = {}
    if 'name' in payload:
        parsed['name'] = parse_text(payload['name'], 'name', required=True)
    for field in ('balance_start', 'balance_end_real'):
        if field in payload:
            parsed[field] = parse_number(payload[field], field)
    return parsed
