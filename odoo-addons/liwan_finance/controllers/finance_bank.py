# Part of Odoo. See LICENSE file for full copyright and licensing details.
import re
from collections import defaultdict

from odoo import Command, http
from odoo.exceptions import MissingError, UserError
from odoo.fields import Domain
from odoo.http import request

from .common import filter_domain, list_page, require_capability
from .finance_partners import company_partners_domain
from .idempotency import idempotent
from .write_support import company_records
from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    parse_page,
    parse_positive_int,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_finance.models.posting_gate import (
    attempt,
    is_period_locked,
    require_open_period,
)
from odoo.addons.liwan_finance.serializers.bank import (
    dump_bank_line,
    dump_bank_statement_detail,
    dump_bank_statements,
    dump_reconcile_proposals,
    parse_reconcile,
    parse_statement_create,
    parse_statement_patch,
)
from odoo.addons.liwan_finance.serializers.parsing import reject_unknown

# The leftover of a reconciliation is never booked on a receivable or payable account (it would be an unmatched
# item without a document) or on a liquidity account (it would move cash without a statement line).
LEFTOVER_EXCLUDED_TYPES = ('asset_receivable', 'liability_payable', 'asset_cash', 'liability_credit_card')
# Statements are kept for bank journals and for cash boxes (a cash journal's statement is its count sheet).
STATEMENT_JOURNAL_TYPES = ('bank', 'cash')
# The proposals are ranked in Python (exact amount first), so at most this many open items are examined.
MAX_PROPOSAL_CANDIDATES = 1000
AUTO_MATCH_PAGE_SIZE = 256
# Statement lines whose candidates one search looks up together.
AUTO_MATCH_CHUNK = 200
ENTRY_TOKEN = re.compile(r'\w+(?:[./-]+\w+)*')


def _find_statement(statement_id):
    statement = request.env['account.bank.statement'].search(
        [('id', '=', statement_id), ('company_id', 'in', request.env.companies.ids)], limit=1,
    )
    if not statement:
        raise MissingError(request.env._('account.bank.statement %(id)s does not exist', id=statement_id))
    return statement


def _find_statement_line(line_id):
    line = request.env['account.bank.statement.line'].search(
        [('id', '=', line_id), ('company_id', 'in', request.env.companies.ids)], limit=1,
    )
    if not line:
        raise MissingError(request.env._('account.bank.statement.line %(id)s does not exist', id=line_id))
    return line


def _open_items_base_domain(company):
    """Posted items of the reconcilable accounts of ``company``."""
    return [('company_id', '=', company.id), ('parent_state', '=', 'posted'), ('account_id.reconcile', '=', True),
            ('liwan_fx_line_id', '=', False)]


def _open_items_domain(line):
    """Posted, unreconciled items of a reconcilable account, on the side of the line's money direction.

    This is the domain of the OCA reconciliation widget for counterparts (``statement_line_id`` excludes
    the statement lines' own journal items); money in clears debit balances, money out credit balances.
    """
    return [
        *_open_items_base_domain(line.company_id), ('statement_line_id', '!=', line.id),
        ('amount_residual', '>' if line.amount > 0 else '<', 0),
    ]


def _statement_values(parsed):
    journal = company_records(
        'account.journal', [parsed['journal_id']], 'journal_id',
        [('company_id', '=', request.env.company.id), ('type', 'in', STATEMENT_JOURNAL_TYPES)],
    )
    # A line in a locked period refuses the whole statement; ``details.rows`` names every such line: its ``row`` when the
    # caller carries one (an imported file), else its 1-based position.
    locked_rows = [
        item.get('row', index + 1) for index, item in enumerate(parsed['lines'])
        if is_period_locked(item['date'], journal, company=request.env.company)
    ]
    lines = []
    for index, item in enumerate(parsed['lines']):
        require_open_period(
            item['date'], journal, company=request.env.company, field=f'lines[{index}].date',
            details={'rows': locked_rows} if locked_rows else None,
        )
        values = {'journal_id': journal.id, 'date': item['date'], 'payment_ref': item['payment_ref'], 'amount': item['amount']}
        if 'unique_import_id' in item:
            values['unique_import_id'] = item['unique_import_id']
        if 'partner_id' in item:
            values['partner_id'] = company_records(
                'res.partner', [item['partner_id']], f'lines[{index}].partner_id', company_partners_domain(request.env.company),
            ).id
        lines.append(Command.create(values))
    values = {key: parsed[key] for key in ('date', 'name', 'balance_start', 'balance_end_real') if key in parsed}
    return {**values, 'line_ids': lines}


def _creation_outcome(statement):
    """What an audit row says about a new statement: its lines and how many Odoo matched on their payment reference."""
    reconciled = len(statement.line_ids.filtered('is_reconciled'))
    return f'{len(statement.line_ids)} lines, {reconciled} reconciled'


def _suspense_to_account(line, account, label):
    """Books what the matched items leave over (the suspense line, when there is one) on ``account``."""
    data = line.reconcile_data_info
    for item in data['data']:
        if item['kind'] == 'suspense':
            item.update({
                'kind': 'other', 'account_id': [account.id, account.display_name], 'name': label or item['name'],
            })
    line.reconcile_data_info = line._recompute_suspense_line(
        data['data'], data['reconcile_auxiliary_id'], line.manual_reference,
    )


def _reconcile_line(line, items, account=None, label=None):
    """Matches ``line`` with ``items``; what they leave over is booked on ``account``.

    422 ``not_balanced`` when it does not clear, 422 ``period_locked`` when a lock date covers the line.
    """
    require_open_period(line.date, line.journal_id, company=line.company_id)
    line.reconcile_data_info = line._default_reconcile_data()
    for item in items:
        line._add_account_move_line(item)
    if account:
        _suspense_to_account(line, account, label)
    if not line.reconcile_data_info.get('can_reconcile'):
        raise ApiError(422, 'not_balanced', 'the selected items do not clear the statement line', field='move_line_ids')
    line.reconcile_bank_line()


def _match_terms(line):
    """``(amount, partners, lower-case entry tokens)`` that tie open items to ``line``; None for a foreign-currency line."""
    currency = line.company_id.currency_id
    if line.currency_id != currency or line.foreign_currency_id:
        return None
    partners = set((line.partner_id | line.partner_id.commercial_partner_id).ids)
    return currency.round(line.amount), partners, {token.lower() for token in ENTRY_TOKEN.findall(line.payment_ref or '')}


def _certain_matches(lines, *, item_id=None):
    """``{line: candidate items}`` for statement lines of one company: the exact matches of each, or one previously
    proven item rechecked after locking it.

    The lines are matched ``AUTO_MATCH_CHUNK`` at a time with one search over the open items whose residual equals
    one of the amounts (a stored residual is rounded to the currency), so a statement costs a handful of
    searches however many lines it has; the partner, the entry token and the sign are checked per line.
    """
    items = lines.env['account.move.line']
    found = {line: items for line in lines}
    terms = {line: line_terms for line in lines if (line_terms := _match_terms(line))}
    if not terms:
        return found
    company = lines[:1].company_id
    currency = company.currency_id
    for start in range(0, len(terms), AUTO_MATCH_CHUNK):
        chunk = list(terms)[start:start + AUTO_MATCH_CHUNK]
        by_amount = defaultdict(list)
        for line in chunk:
            by_amount[terms[line][0]].append(line)
        partners = set().union(*(terms[line][1] for line in chunk))
        entry_tokens = set().union(*(terms[line][2] for line in chunk))
        identity = Domain('partner_id', 'in', partners) | Domain.OR(
            Domain('move_name', '=ilike', token.replace('_', r'\_')) for token in entry_tokens
        )
        # Give the ORM a conservative amount and reference filter. The exact checks below reject unaccented SQL
        # matches that are not the same token and items that belong to the line itself.
        domain = Domain([
            *_open_items_base_domain(company), ('reconciled', '=', False), ('amount_residual', 'in', list(by_amount)),
        ]) & identity
        if item_id is not None:
            domain &= Domain('id', '=', item_id)

        matches = defaultdict(list)
        last_id = 0
        while True:
            page = items.search_fetch(
                domain & Domain('id', '>', last_id),
                ['amount_residual', 'partner_id', 'move_name', 'statement_line_id', 'currency_id', 'move_id'],
                order='id', limit=AUTO_MATCH_PAGE_SIZE,
            )
            for item in page:
                residual = item.amount_residual
                for line in by_amount.get(currency.round(residual), ()):
                    _amount, line_partners, line_tokens = terms[line]
                    if (
                        (residual > 0 if line.amount > 0 else residual < 0)
                        and item.statement_line_id != line
                        and (item.partner_id.id in line_partners or (item.move_name or '').lower() in line_tokens)
                    ):
                        matches[line].append(item.id)
            if len(page) < AUTO_MATCH_PAGE_SIZE:
                break
            last_id = page[-1].id

        for line in chunk:
            candidates = items.browse(matches[line])
            # Foreign items still count toward ambiguity, but cannot be auto-reconciled on their own.
            found[line] = items.browse() if len(candidates) == 1 and candidates.currency_id != currency else candidates
    return found


class FinanceBankController(http.Controller):
    """Bank statements and their reconciliation over stock statements and OCA account_reconcile_oca.

    CSV, OFX and CAMT files are imported by ``finance_bank_import``. Not covered: reconcile models and rules, matching a line
    with several partners and foreign-currency exchange differences.
    """

    @http.route('/api/v1/finance/bank-statements', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('finance.enabled', operation='read')
    def list_bank_statements(self, **_):
        """Bank statements, filtered by ``journal_id`` and ``date_from``/``date_to``."""
        require_capability('finance.bank.read')
        args = request.httprequest.args
        domain = [('company_id', 'in', request.env.companies.ids), *filter_domain(args, 'date')]
        if args.get('journal_id'):
            domain.append(('journal_id', '=', parse_positive_int(args['journal_id'], 'journal_id')))
        return list_page('account.bank.statement', domain, dump_bank_statements)

    @http.route('/api/v1/finance/bank-statements/<int:statement_id>', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('finance.enabled', operation='read')
    def get_bank_statement(self, statement_id, **_):
        """A bank statement with its lines."""
        require_capability('finance.bank.read')
        return dump_bank_statement_detail(_find_statement(statement_id))

    @http.route('/api/v1/finance/bank-statements', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    @requires_capability('finance.bank.manage')
    @idempotent
    def create_bank_statement(self, **payload):
        """A bank statement with its lines, on a bank journal of the current company."""
        values = _statement_values(parse_statement_create(payload))
        statement = attempt(lambda: request.env['account.bank.statement'].create(values))
        request.env['liwan.finance.audit.event']._liwan_log('bank_statement_created', statement, outcome=_creation_outcome(statement))
        return request.make_json_response(dump_bank_statement_detail(statement), status=201)

    @http.route(
        '/api/v1/finance/bank-statement-lines/<int:line_id>/reconcile-proposals',
        type='json2', auth='user', methods=['GET'], readonly=True,
    )
    @api_handler
    @requires_feature('finance.enabled', operation='read')
    def reconcile_proposals(self, line_id, **_):
        """Open items to match, the exact-amount ones first, then the newest; the line's partner narrows them."""
        require_capability('finance.bank.read')
        line = _find_statement_line(line_id)
        domain = _open_items_domain(line)
        if line.partner_id:
            domain.append(('partner_id', 'in', (line.partner_id | line.partner_id.commercial_partner_id).ids))
        candidates = request.env['account.move.line'].search(domain, order='date desc, id desc', limit=MAX_PROPOSAL_CANDIDATES)
        proposals = dump_reconcile_proposals(candidates, line)
        proposals.sort(key=lambda proposal: not proposal['exact'])
        limit, offset = parse_page(request.httprequest.args)
        return {'items': proposals[offset:offset + limit], 'total': len(proposals)}

    @http.route(
        '/api/v1/finance/bank-statement-lines/<int:line_id>/reconcile',
        type='json2', auth='user', methods=['POST'], readonly=False,
    )
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    def reconcile(self, line_id, **payload):
        """Matches the line with open items; what they leave over is booked on ``account_id``.

        When nothing is left over, ``account_id`` is not needed (and not used). Otherwise, without it, the
        items do not clear the line: 422 ``not_balanced``. ``account_id`` is a company account that is neither
        receivable, payable nor liquidity (else 422 ``invalid`` on that field).
        """
        require_capability('finance.bank.manage')
        line = _find_statement_line(line_id)
        parsed = parse_reconcile(payload)
        if line.is_reconciled:
            raise ApiError(422, 'invalid_state', 'the statement line is already reconciled')
        items = company_records('account.move.line', parsed['move_line_ids'], 'move_line_ids', _open_items_domain(line))
        account = None
        if 'account_id' in parsed:
            account = company_records(
                'account.account', [parsed['account_id']], 'account_id',
                [*request.env['account.account']._check_company_domain(line.company_id), ('account_type', 'not in', LEFTOVER_EXCLUDED_TYPES)],
            )

        attempt(lambda: _reconcile_line(line, items, account, parsed.get('label')), day=line.date, journal=line.journal_id, company=line.company_id)
        request.env['liwan.finance.audit.event']._liwan_log('bank_line_reconciled', line)
        return dump_bank_line(line)

    @http.route('/api/v1/finance/bank-statements/<int:statement_id>', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    def patch_bank_statement(self, statement_id, **payload):
        """Corrects the name and the opening and closing balances of a statement."""
        require_capability('finance.bank.manage')
        statement = _find_statement(statement_id)
        values = parse_statement_patch(payload)
        attempt(lambda: statement.write(values), day=statement.date, journal=statement.journal_id, company=statement.company_id)
        request.env['liwan.finance.audit.event']._liwan_log('bank_statement_changed', statement, fields_written=values)
        return dump_bank_statement_detail(statement)

    @http.route('/api/v1/finance/bank-statements/<int:statement_id>', type='json2', auth='user', methods=['DELETE'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    def delete_bank_statement(self, statement_id, **_):
        """Removes a statement none of whose lines is reconciled: undo the reconciliations first (422 ``has_reconciliations``)."""
        require_capability('finance.bank.manage')
        statement = _find_statement(statement_id)
        reconciled = statement.line_ids.filtered('is_reconciled')
        if reconciled:
            raise ApiError(422, 'has_reconciliations', 'undo the reconciliation of its lines first', details={'line_ids': reconciled.ids})
        journal, day = statement.journal_id, statement.date
        attempt(statement.unlink, day=day, journal=journal, company=statement.company_id)
        # The statement is gone, so the event names its journal.
        request.env['liwan.finance.audit.event']._liwan_log('bank_statement_deleted', journal, outcome=f'statement {statement_id}')
        return request.make_json_response('', status=204)

    @http.route(
        '/api/v1/finance/bank-statement-lines/<int:line_id>/unreconcile',
        type='json2', auth='user', methods=['POST'], readonly=False,
    )
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    def unreconcile(self, line_id, **_):
        """Undoes a reconciliation. The journal's reconcile mode decides how: ``edit`` removes the matching and the
        entries made for it, ``keep`` leaves them and reverses the matched entries."""
        require_capability('finance.bank.manage')
        line = _find_statement_line(line_id)
        if not line.is_reconciled:
            raise ApiError(422, 'invalid_state', 'the statement line is not reconciled')
        attempt(line.unreconcile_bank_line, day=line.date, journal=line.journal_id, company=line.company_id)
        request.env['liwan.finance.audit.event']._liwan_log('bank_line_unreconciled', line)
        return dump_bank_line(line)

    @http.route('/api/v1/finance/bank-statements/<int:statement_id>/auto-reconcile', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    def auto_reconcile(self, statement_id, **payload):
        """Matches the statement's open lines that have exactly one certain item; everything else is left for review.

        A line is certain when one open item clears it to the cent and is tied to it by the same partner or by its entry
        number in the line reference. Without ``apply: true`` nothing is written and the answer is what would happen.
        A line that is ambiguous (several candidates), unmatched (none) or refused by Odoo (``failed``) is listed in
        ``review`` with its reason, never guessed.
        """
        require_capability('finance.bank.manage')
        reject_unknown(payload, {'apply'})
        apply = payload.get('apply', False)
        if not isinstance(apply, bool):
            raise ApiError(422, 'invalid', 'apply must be a boolean', field='apply')
        statement = _find_statement(statement_id)
        matched, review = [], []
        open_lines = statement.line_ids.filtered(lambda item: not item.is_reconciled and item.company_id == statement.company_id)
        found = _certain_matches(open_lines)
        # the entry of every candidate is read once here, not once per matched line
        request.env['account.move.line'].concat(*found.values()).move_id.fetch(['name'])
        settled = request.env['account.move.line']
        for line in open_lines:
            # an item this run reconciled for an earlier line is no longer a candidate
            candidates = found[line] - settled
            if apply and len(candidates) == 1:
                try:
                    with request.env.cr.savepoint():
                        # A busy row is a refusal, not evidence that a candidate disappeared. If a writer
                        # already committed, Odoo retries a stale snapshot on serialization failure.
                        line.lock_for_update()
                        line.invalidate_recordset()
                        if line.is_reconciled:
                            continue
                        if line.statement_id != statement or line.company_id != statement.company_id:
                            raise MissingError(request.env._('The statement line is no longer available.'))
                        candidates.lock_for_update()
                        candidates.invalidate_recordset()
                        candidates = _certain_matches(line, item_id=candidates.id)[line]
                        if candidates:
                            _reconcile_line(line, candidates)
                            settled |= candidates
                except (ApiError, UserError) as error:
                    review.append({'line_id': line.id, 'reason': 'failed', 'candidates': candidates.ids, 'message': str(error)})
                    continue
            if len(candidates) == 1:
                matched.append({'line_id': line.id, 'move_line_id': candidates.id, 'entry': candidates.move_id.name})
            else:
                review.append({'line_id': line.id, 'reason': 'ambiguous' if candidates else 'no_match', 'candidates': candidates.ids})
        if apply and matched:
            request.env['liwan.finance.audit.event']._liwan_log('bank_statement_auto_reconciled', statement, outcome=f'{len(matched)} lines')
        return {'applied': apply, 'matched': matched, 'review': review}
