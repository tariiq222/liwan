# Part of Odoo. See LICENSE file for full copyright and licensing details.
import re
from collections import defaultdict
from contextlib import closing, contextmanager

from psycopg2 import IntegrityError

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
from odoo.addons.liwan_finance.models.approval_control import lock
from odoo.addons.liwan_finance.models.bank_rule_engine import (
    HIDDEN_TAXES_MESSAGE,
    HiddenTaxesError,
    MatchBudget,
    MatchTimeSpentError,
    compile_rule,
    compute_lines,
    first_match,
    line_amounts,
    load_rules,
    reconcile_data_lines,
    withholding_refusal,
)
from odoo.addons.liwan_finance.models.finance_settings import RULES_WITH_REVIEW
from odoo.addons.liwan_finance.models.fx_basis import missing_config
from odoo.addons.liwan_finance.models.posting_gate import (
    PostingRefused,
    attempt,
    is_period_locked,
    require_open_period,
)
from odoo.addons.liwan_finance.models.vendor_withholding import (
    Booking,
    check_bank_booking,
    check_bank_match,
)
from odoo.addons.liwan_finance.serializers.bank import (
    dump_bank_line,
    dump_bank_lines,
    dump_bank_statement_detail,
    dump_bank_statements,
    dump_reconcile_preview,
    dump_reconcile_proposals,
    dump_rule_booking,
    parse_proposal_confirm,
    parse_proposal_reject,
    parse_proposals_confirm,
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
TIME_SPENT_MESSAGE = 'the time for matching rules in one request is spent; apply again for the lines left'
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
        if 'foreign_currency' in item:
            values.update(_foreign_amount(item, index, journal))
        lines.append(Command.create(values))
    values = {key: parsed[key] for key in ('date', 'name', 'balance_start', 'balance_end_real') if key in parsed}
    return {**values, 'line_ids': lines}


def _foreign_amount(item, index, journal):
    """The foreign currency and amount of a line paid in a currency other than its journal's (403 ``module_disabled`` while
    the multi-currency section of the company is off)."""
    company = request.env.company
    field = f'lines[{index}].foreign_currency'
    request.env['liwan.finance.settings']._liwan_require_currency(item['foreign_currency'], company)
    currency = request.env['res.currency'].search([('name', '=', item['foreign_currency'])], limit=1)
    if not currency or currency == (journal.currency_id or company.currency_id):
        raise ApiError(422, 'invalid', 'foreign_currency must be an active currency other than the journal currency', field=field)
    return {'foreign_currency_id': currency.id, 'amount_currency': item['amount_currency']}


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


def _require_fx_ready(line, items):
    """A line or item in a foreign currency needs the multi-currency section, and matching items the exchange accounts.

    403 ``module_disabled`` while the section is off, 422 ``exchange_config_missing`` (the field named) when the company
    has no exchange journal or gain and loss accounts for the rate difference the reconciliation books.
    """
    company = line.company_id
    currency = company.currency_id
    foreign_items = any(item.amount_currency and item.currency_id != currency for item in items)
    if not (line.currency_id != currency or line.foreign_currency_id or foreign_items):
        return
    request.env['liwan.finance.settings']._liwan_require_module('multi_currency', company)
    if items and (field := missing_config(company)):
        raise ApiError(422, 'exchange_config_missing', 'the exchange journal and accounts of the company are not set up', field=field)


class RuleNotClearingError(ApiError):
    """The rule's lines do not clear what the items leave, or the items leave nothing for it: a booking refuses the body,
    a preview answers it as not clearing the line."""


def _refuse_not_balanced(field='move_line_ids'):
    message = 'the selected items do not clear the statement line'
    error = RuleNotClearingError if field == 'reconcile_model_id' else ApiError
    raise error(422, 'not_balanced', message, field=field)


@contextmanager
def _within_match_time():
    """503 ``time_spent`` when the time the request has for running rule patterns is spent inside the block."""
    try:
        yield
    except MatchTimeSpentError:
        raise ApiError(503, 'time_spent', TIME_SPENT_MESSAGE) from None


def _book_rule(line, rule):
    """Books what the matched items leave over (the suspense line) with the lines of ``rule``; it must clear the line.

    422 ``invalid`` on ``reconcile_model_id`` when the rule's fixed amounts are not in the line's currency, 403
    ``forbidden`` on that field when the rule carries a tax the caller may not read (booked without it, the line would
    lose its VAT), 503 ``time_spent`` when the time of the request for the patterns of the rule is spent."""
    if not rule.usable_in(line_amounts(line)[0]):
        message = 'the rule books fixed amounts that are not in the currency of the line'
        raise ApiError(422, 'invalid', message, field='reconcile_model_id')
    data = line.reconcile_data_info
    suspense = next((item for item in data['data'] if item['kind'] == 'suspense'), None)
    if not suspense:
        raise RuleNotClearingError(422, 'invalid', 'the items leave nothing for the rule to book', field='reconcile_model_id')
    with _within_match_time():
        try:
            computation = compute_lines(line, rule, suspense['currency_amount'], suspense['amount'], {})
        except HiddenTaxesError:
            raise ApiError(403, 'forbidden', HIDDEN_TAXES_MESSAGE, field='reconcile_model_id') from None
    if not computation.balanced:
        _refuse_not_balanced('reconcile_model_id')
    kept = [item for item in data['data'] if item['kind'] != 'suspense']
    booked = reconcile_data_lines(line, computation, rule.record, data['reconcile_auxiliary_id'])
    line.reconcile_data_info = line._recompute_suspense_line(
        [*kept, *booked], data['reconcile_auxiliary_id'] + len(booked), line.manual_reference,
    )
    if any(item['kind'] == 'suspense' for item in line.reconcile_data_info['data']):
        _refuse_not_balanced('reconcile_model_id')


def _left_to_settle(line):
    """What the matched lines leave of ``line`` in its reconcile currency, the amount OCA caps the next item at
    (``_add_account_move_line``, counted with OCA's own ``_get_amount_currency``)."""
    currency = line._get_reconcile_currency()
    data = line.reconcile_data_info['data']
    return currency, currency.round(sum(line._get_amount_currency(entry, currency) for entry in data if entry['kind'] != 'suspense'))


def _match_items(line, items, rule=None):
    """Puts ``items`` in the reconciliation of ``line``, in their order: OCA caps each at what the earlier ones leave of the
    line and leaves the rest over (its suspense line).

    OCA reads nothing left (a cap of zero), or a leftover that has passed the line's sign, as no cap at all: it would take
    the next item whole, settle a document nobody paid and leave its amount over (on the partner's receivable or payable
    when the line has a partner). Such an item is refused instead: 422 ``invalid`` on ``move_line_ids`` with
    ``details.move_line_id``. A cent the last item leaves on the wrong side stays visible as the leftover, which needs an
    account to book. 422 ``period_locked`` when a lock date covers the line (the tax lock too when the rule books a tax), and
    the vendor withholding refusal the reconciliation of an item would meet (``check_bank_match``), so a preview answers it
    as the booking does; 422 ``parent_journal`` for an item of a document in a closed parent journal.
    """
    items.move_id._liwan_require_open_journal()
    _require_fx_ready(line, items)
    require_open_period(line.date, line.journal_id, has_tax=bool(rule and rule.has_tax), company=line.company_id)
    check_bank_match(line, items)
    line.reconcile_data_info = line._default_reconcile_data()
    for item in items:
        currency, left = _left_to_settle(line)
        # the cap is skipped as well when what is left has passed the line's sign, which the conversions of an item in a
        # third currency can leave by a cent; the line's amount always has the sign the leftover starts with
        if currency.is_zero(left) or (left > 0) != (line.amount > 0):
            raise ApiError(
                422, 'invalid', f'the items before item {item.id} already settle the line: nothing is left for it',
                field='move_line_ids', details={'move_line_id': item.id},
            )
        line._add_account_move_line(item)


def _book_leftover(line, account=None, label=None, rule=None):
    """Books what the matched items leave over on ``account`` or with the lines of ``rule``; nothing without either.

    422 ``withholding_bill_first`` (on the field that named the rule or the account) when what it books pays a
    non-resident vendor without a bill (``check_bank_booking``)."""
    if rule:
        _book_rule(line, rule)
    elif account:
        _suspense_to_account(line, account, label)
    else:
        return
    check_bank_booking(line, _booked_lines(line), 'reconcile_model_id' if rule else 'account_id')


def _booked_lines(line):
    """The lines the reconciliation of ``line`` books besides its liquidity line, the items it matches and their rate
    differences; OCA names a partner as ``[id, name]``, or ``(False, name)`` for a statement line's partner name with no
    partner."""
    Account, Partner = line.env['account.account'], line.env['res.partner']
    booked = []
    for item in line.reconcile_data_info['data']:
        if item['kind'] == 'other' and not (item.get('counterpart_line_ids') or item.get('is_exchange_counterpart')):
            partner_id = item['partner_id'] and item['partner_id'][0]
            booked.append(Booking(Account.browse(item['account_id'][0]), Partner.browse(partner_id or ()), item['amount']))
    return booked


def _reconcile_line(line, items, account=None, label=None, rule=None):
    """Matches ``line`` with ``items``; what they leave over is booked on ``account`` or with the lines of ``rule``.

    422 ``not_balanced`` when it does not clear, 422 ``period_locked`` when a lock date covers the line (the tax lock too
    when the rule books a tax).
    """
    _match_items(line, items, rule)
    _book_leftover(line, account, label, rule)
    if not line.reconcile_data_info.get('can_reconcile'):
        _refuse_not_balanced()
    line.reconcile_bank_line()


def _preview_line(line, items, account=None, label=None, rule=None):
    """What reconciling ``line`` with ``items`` (and ``account`` or ``rule``) would book, computed by the steps of
    ``_reconcile_line`` inside a savepoint that is always rolled back: nothing it computes stays behind.

    The refusals are the booking's, except that a choice that does not clear the line, including a rule whose lines do not
    clear the leftover or that has no leftover to book, is ``balanced`` false, not 422. It covers the matching and the
    leftover only: Odoo's own checks when the entry is posted run at the booking.
    """
    with closing(request.env.cr.savepoint()):
        _match_items(line, items, rule)
        answer = dump_reconcile_preview(line, items)
        try:
            _book_leftover(line, account, label, rule)
        except RuleNotClearingError:
            return {**answer, 'balanced': False}
        return {**answer, 'balanced': bool(line.reconcile_data_info.get('can_reconcile'))}


def _clear_pending(lines):
    """A line that is reconciled another way has no proposal left to wait for."""
    request.env['liwan.finance.bank.proposal'].search([('statement_line_id', 'in', lines.ids), ('state', '=', 'pending')]).unlink()


def _clear_stale_pending(lines):
    """The pending proposals of ``lines`` that no rule proposes for in this run (a line that has become ambiguous, or
    whose proposal a certain match or a failure overtook) are removed, the lines locked before them."""
    Proposal = request.env['liwan.finance.bank.proposal']
    pending = Proposal.search([('statement_line_id', 'in', lines.ids), ('state', '=', 'pending')])
    if pending:
        lock(pending.statement_line_id)
        Proposal.search([('statement_line_id', 'in', pending.statement_line_id.ids), ('state', '=', 'pending')]).unlink()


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


def _plan_chunk(chunk, rules, fiscal_positions, pending, rejected):
    """``(proposed, problems, kept, held, writes)`` of one chunk of open lines: what to answer and what ``_write_chunk``
    stores. ``held`` are the lines reported as problems whose pending proposal stays (a rule whose taxes the caller may
    not read).

    ``pending`` maps a line id to its pending proposal and ``rejected`` to the ids of the rules it rejected. A line the
    matching time ran out before is a ``problem`` (``failed``) when it has no pending proposal, and is ``kept`` with it
    otherwise: its proposal stays as it is for a later run to check. A line whose pending proposal is of another rule
    gets a new proposal and the old one is removed. Nothing is written here and no lock is taken, so a
    long computation never holds a row other requests need.
    """
    company = chunk[:1].company_id
    Proposal = request.env['liwan.finance.bank.proposal']
    proposed, problems, kept, held, creations, stale = [], {}, set(), set(), [], Proposal
    for line in chunk:
        current = pending.get(line.id)
        try:
            hit = first_match(line, rules, rejected[line.id], fiscal_positions)
        except MatchTimeSpentError:
            if current:
                kept.add(line.id)
            else:
                problems[line.id] = ('failed', {'candidates': [], 'message': TIME_SPENT_MESSAGE})
            continue
        except HiddenTaxesError:
            # the caller may not read the rule's taxes: the line is reported, and its proposal is not the caller's to drop
            problems[line.id] = ('failed', {'candidates': [], 'message': HIDDEN_TAXES_MESSAGE})
            if current:
                held.add(line.id)
            continue
        if not hit:
            stale |= current or Proposal
            continue
        rule, computation = hit
        refusal = withholding_refusal(line, computation, rule.budget)
        if not computation.balanced:
            problems[line.id] = ('rule_unbalanced', {'candidates': []})
        elif refusal:
            problems[line.id] = ('failed', {'candidates': [], 'message': str(refusal), 'code': refusal.code})
        elif is_period_locked(line.date, line.journal_id, computation.has_tax, company=company):
            problems[line.id] = ('failed', {'candidates': [], 'message': 'the accounting period is locked for this date'})
        else:
            if current and current.reconcile_model_id.id == rule.id:
                proposal_id = current.id
            else:
                # another rule is another proposal: the id a person saw for the old one is gone (409 on confirming it)
                proposal_id = None
                stale |= current or Proposal
                creations.append((len(proposed), {'statement_line_id': line.id, 'reconcile_model_id': rule.id}))
            proposed.append({'line_id': line.id, 'proposal_id': proposal_id, **dump_rule_booking(rule, computation)})
            continue
        stale |= current or Proposal
    return proposed, problems, kept, held, (creations, stale)


def _failed(line, candidates, error):
    """The review entry of a line a refusal left open: its message, and its code when it has one."""
    code = getattr(error, 'code', None)
    return {'line_id': line.id, 'reason': 'failed', 'candidates': candidates.ids, 'message': str(error), **({'code': code} if code else {})}


def _write_chunk(chunk, proposed, writes):
    """Stores one planned chunk, the lines locked first; a line reconciled meanwhile is left out of ``proposed``.

    409 ``conflict`` when another run wrote a pending proposal for one of the lines since this one planned."""
    creations, stale = writes
    Proposal = request.env['liwan.finance.bank.proposal']
    try:
        with request.env.cr.savepoint():
            lock(chunk)
            chunk.invalidate_recordset()
            gone = chunk.filtered('is_reconciled')
            stale.filtered(lambda item: item.statement_line_id not in gone).unlink()
            kept = [(index, values) for index, values in creations if values['statement_line_id'] not in gone.ids]
            created = Proposal.create([values for _index, values in kept])
            for (index, _values), proposal in zip(kept, created, strict=True):
                proposed[index]['proposal_id'] = proposal.id
            return gone
    except IntegrityError as error:
        if 'one_pending_per_line' not in (error.diag.constraint_name or ''):
            raise
        raise ApiError(409, 'conflict', 'another run proposed for these lines meanwhile; apply again') from error


def _propose_rules(lines, apply):
    """``(proposed, problems, kept, held)`` for the open ``lines`` of one company no certain item settles.

    ``proposed`` has an entry per line a rule fits and clears; ``problems`` maps a line id to ``(reason, extra)`` for a line
    whose rule does not clear it (``rule_unbalanced``), lies in a locked period, was not reached before the matching
    time of the request ran out or whose rule carries a tax the caller may not read (``failed``, with the message); ``kept``
    holds the ids of the lines not reached that already have a pending proposal, which stays as it is, and ``held`` those
    of a rule whose taxes the caller may not read that already have one, which stays too. With ``apply`` the proposals are written, a line keeping at most one
    pending proposal and never getting a rule it already rejected again.

    The lines without a pending proposal are matched first and the others after them, so that a statement too large for
    the time of one request is finished by the next runs: each run proposes for the lines the earlier ones did not reach
    and loses none of their proposals.

    The matching is computed first, without locks; the lines and then the settings row that answers for the company are
    locked only to write. The settings row is the one a switch of ``auto_match_scope`` locks, so a switch to
    ``certain_only`` either commits before the write (Odoo retries the request on its snapshot and it reads the new
    scope) or is refused as busy while it runs: no proposal is written behind a switch.
    """
    proposed, problems, kept, held = [], {}, set(), set()
    company = lines[:1].company_id
    rules = load_rules(company, MatchBudget()) if lines else []
    if not rules:
        return proposed, problems, kept, held
    history = request.env['liwan.finance.bank.proposal'].search_fetch(
        [('statement_line_id', 'in', lines.ids), ('state', 'in', ('pending', 'rejected'))],
        ['statement_line_id', 'reconcile_model_id', 'state'],
    )
    pending = {item.statement_line_id.id: item for item in history if item.state == 'pending'}
    rejected = defaultdict(set)
    for item in history.filtered(lambda row: row.state == 'rejected'):
        rejected[item.statement_line_id.id].add(item.reconcile_model_id.id)
    ordered = lines.browse(sorted(lines.ids, key=lambda line_id: line_id in pending))
    fiscal_positions, planned = {}, []
    for start in range(0, len(ordered), AUTO_MATCH_CHUNK):
        chunk = ordered[start:start + AUTO_MATCH_CHUNK]
        chunk_proposed, chunk_problems, chunk_kept, chunk_held, writes = _plan_chunk(chunk, rules, fiscal_positions, pending, rejected)
        proposed += chunk_proposed
        problems.update(chunk_problems)
        kept |= chunk_kept
        held |= chunk_held
        planned.append((chunk, chunk_proposed, writes))
    if apply:
        lock(request.env['liwan.finance.settings']._liwan_source_row(company))
        gone = request.env['account.bank.statement.line']
        for chunk, chunk_proposed, writes in planned:
            gone |= _write_chunk(chunk, chunk_proposed, writes)
        proposed = [item for item in proposed if item['line_id'] not in gone.ids]
        problems = {line_id: problem for line_id, problem in problems.items() if line_id not in gone.ids}
    position = {line_id: index for index, line_id in enumerate(lines.ids)}
    proposed.sort(key=lambda item: position[item['line_id']])
    return proposed, problems, kept, held


def _pending_proposal(line, proposal_id):
    """The pending proposal ``proposal_id`` of ``line``, locked; 409 ``conflict`` when the line has no such one (any more)."""
    proposal = request.env['liwan.finance.bank.proposal'].search([('statement_line_id', '=', line.id), ('state', '=', 'pending')])
    if proposal.id != proposal_id:
        raise ApiError(409, 'conflict', 'the proposal changed since it was read')
    lock(proposal)
    proposal.invalidate_recordset()
    if proposal.state != 'pending':
        raise ApiError(409, 'conflict', 'the proposal changed since it was read')
    return proposal


def _confirm_proposal(line, proposal_id, budget):
    """Books the rule of the pending proposal ``proposal_id`` for ``line`` and marks the proposal confirmed.

    The line is locked before the proposal, as everywhere. 422 ``rules_disabled`` when the company no longer matches with
    review, ``invalid_state`` for a reconciled line, ``rule_inactive`` for a rule archived, left without an account, with
    a pattern outside the safe subset, whose fixed amounts are not in the line's currency or whose conditions no longer
    fit the line, ``period_locked`` and ``not_balanced`` as for any reconciliation, 403 ``forbidden`` for a rule that carries
    a tax the caller may not read, 503 ``time_spent`` when the patterns of
    the rule find the ``budget`` of the request spent; the failed attempt leaves nothing behind.
    """
    if request.env['liwan.finance.settings']._liwan_choice('auto_match_scope', line.company_id) != RULES_WITH_REVIEW:
        raise ApiError(422, 'rules_disabled', 'this company matches bank lines with certain matches only')
    with request.env.cr.savepoint():
        lock(line)
        line.invalidate_recordset()
        if line.is_reconciled:
            raise ApiError(422, 'invalid_state', 'the statement line is already reconciled')
        proposal = _pending_proposal(line, proposal_id)
        record = proposal.reconcile_model_id
        if not (record.active and record._liwan_is_configured()):
            raise ApiError(422, 'rule_inactive', 'the proposed rule is archived or incomplete')
        rule = compile_rule(record, budget)
        with _within_match_time():
            fits = rule.usable_in(line_amounts(line)[0]) and rule.matches(line)
        if not fits:
            raise ApiError(422, 'rule_inactive', 'the proposed rule no longer fits the line')
        attempt(
            lambda: _reconcile_line(line, request.env['account.move.line'], rule=rule),
            day=line.date, journal=line.journal_id, has_tax=rule.has_tax, company=line.company_id,
        )
        proposal._liwan_decide('confirmed')
        request.env['liwan.finance.audit.event']._liwan_log('bank_proposal_confirmed', line)


def _reconcile_request(line_id, payload):
    """``(line, items, account, label, rule)`` of a reconcile body for an open line of the current companies, the items in
    the order the body names them.

    422 ``invalid_state`` for a reconciled line, ``invalid`` on the field that names an item, an account or a rule that
    may not be used.
    """
    line = _find_statement_line(line_id)
    parsed = parse_reconcile(payload)
    if line.is_reconciled:
        raise ApiError(422, 'invalid_state', 'the statement line is already reconciled')
    ids = parsed['move_line_ids']
    # the engine settles the items in turn, so they keep the body's order, not the order of the search
    items = company_records('account.move.line', ids, 'move_line_ids', _open_items_domain(line)).browse(ids)
    account = rule = None
    if 'account_id' in parsed:
        account = company_records(
            'account.account', [parsed['account_id']], 'account_id',
            [*request.env['account.account']._check_company_domain(line.company_id), ('account_type', 'not in', LEFTOVER_EXCLUDED_TYPES)],
        )
    if 'reconcile_model_id' in parsed:
        record = company_records(
            'account.reconcile.model', [parsed['reconcile_model_id']], 'reconcile_model_id',
            [('company_id', '=', line.company_id.id), ('active', '=', True)],
        )
        if not record._liwan_is_configured():
            raise ApiError(422, 'invalid', 'the rule has a line without an account or a pattern that is not supported', field='reconcile_model_id')
        rule = compile_rule(record, MatchBudget())
    return line, items, account, parsed.get('label'), rule


class FinanceBankController(http.Controller):
    """Bank statements and their reconciliation over stock statements and OCA account_reconcile_oca.

    CSV, OFX and CAMT files are imported by ``finance_bank_import``; the rules a line can be proposed are
    ``finance_reconcile_models``. Not covered: matching a line with several partners.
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
        """A bank statement with its lines, on a bank or cash journal of the current company."""
        values = _statement_values(parse_statement_create(payload))
        statement = attempt(lambda: request.env['account.bank.statement'].create(values))
        request.env['liwan.finance.audit.event']._liwan_log('bank_statement_created', statement, outcome=f'{len(statement.line_ids)} lines')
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
        """Matches the line with open items; what they leave over is booked on ``account_id`` or by ``reconcile_model_id``.

        When nothing is left over, ``account_id`` is not needed (and not used). Otherwise, without it, the
        items do not clear the line: 422 ``not_balanced``. ``account_id`` is a company account that is neither
        receivable, payable nor liquidity (else 422 ``invalid`` on that field). ``reconcile_model_id`` names an active
        rule of the company that books the leftover whole (422 ``not_balanced`` when its lines do not clear it).
        """
        require_capability('finance.bank.manage')
        line, items, account, label, rule = _reconcile_request(line_id, payload)
        attempt(
            lambda: _reconcile_line(line, items, account, label, rule),
            day=line.date, journal=line.journal_id, has_tax=bool(rule and rule.has_tax), company=line.company_id,
        )
        _clear_pending(line)
        request.env['liwan.finance.audit.event']._liwan_log('bank_line_reconciled', line)
        return dump_bank_line(line)

    @http.route(
        '/api/v1/finance/bank-statement-lines/<int:line_id>/reconcile-preview',
        type='json2', auth='user', methods=['POST'], readonly=False,
    )
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    def reconcile_preview(self, line_id, **payload):
        """What ``reconcile`` with the same body would book, writing nothing: what each item settles of the line and
        what stays open of it, what the items leave over for an account or a rule (in the line's currency and in the
        company's), and whether the body clears the line (``balanced``). Same rights, scope and refusals as ``reconcile``,
        except that a body that does not clear the line is answered with ``balanced`` false."""
        require_capability('finance.bank.manage')
        line, items, account, label, rule = _reconcile_request(line_id, payload)
        return attempt(
            lambda: _preview_line(line, items, account, label, rule),
            day=line.date, journal=line.journal_id, has_tax=bool(rule and rule.has_tax), company=line.company_id,
        )

    @http.route(
        '/api/v1/finance/bank-statement-lines/<int:line_id>/proposal/confirm',
        type='json2', auth='user', methods=['POST'], readonly=False,
    )
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    def confirm_proposal(self, line_id, **payload):
        """Books the rule proposed for the line. 409 ``conflict`` when the line has no such pending proposal any more."""
        require_capability('finance.bank.manage')
        line = _find_statement_line(line_id)
        _confirm_proposal(line, parse_proposal_confirm(payload), MatchBudget())
        return dump_bank_line(line)

    @http.route(
        '/api/v1/finance/bank-statement-lines/<int:line_id>/proposal/reject',
        type='json2', auth='user', methods=['POST'], readonly=False,
    )
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    def reject_proposal(self, line_id, **payload):
        """Turns the proposed rule down for this line: the rule is not proposed for it again. Books nothing."""
        require_capability('finance.bank.manage')
        line = _find_statement_line(line_id)
        proposal_id, reason = parse_proposal_reject(payload)
        with request.env.cr.savepoint():
            lock(line)
            line.invalidate_recordset()
            if line.is_reconciled:
                raise ApiError(422, 'invalid_state', 'the statement line is already reconciled')
            proposal = _pending_proposal(line, proposal_id)
            proposal._liwan_decide('rejected', reason)
            request.env['liwan.finance.audit.event']._liwan_log('bank_proposal_rejected', line)
        return dump_bank_line(line)

    @http.route(
        '/api/v1/finance/bank-statements/<int:statement_id>/proposals/confirm',
        type='json2', auth='user', methods=['POST'], readonly=False,
    )
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    def confirm_proposals(self, statement_id, **payload):
        """Confirms the proposals of ``proposal_ids`` one by one: each line settles or fails on its own (``failed``).

        The patterns of all the rules share the matching time of the request (``MATCH_SECONDS``): once it is spent, the
        remaining proposals whose rules run patterns are ``failed`` with code ``time_spent``, to confirm again; the others
        still confirm."""
        require_capability('finance.bank.manage')
        statement = _find_statement(statement_id)
        ids = parse_proposals_confirm(payload)
        proposals = request.env['liwan.finance.bank.proposal'].search([
            ('id', 'in', ids), ('statement_line_id.statement_id', '=', statement.id),
        ])
        if len(proposals) != len(ids):
            raise ApiError(422, 'invalid', 'proposal_ids must name proposals of this statement', field='proposal_ids')
        confirmed, failed, budget = request.env['account.bank.statement.line'], [], MatchBudget()
        for proposal in proposals.sorted(lambda item: item.statement_line_id.id):
            line = proposal.statement_line_id
            try:
                _confirm_proposal(line, proposal.id, budget)
            except (ApiError, UserError) as error:
                failed.append({
                    'proposal_id': proposal.id, 'line_id': line.id, 'code': getattr(error, 'code', 'invalid'),
                    'message': getattr(error, 'message', None) or str(error),
                })
            else:
                confirmed |= line
        if confirmed:
            request.env['liwan.finance.audit.event']._liwan_log(
                'bank_proposals_batch_confirmed', statement, outcome=f'{len(confirmed)} lines',
            )
        return {'confirmed': dump_bank_lines(confirmed), 'failed': failed}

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
        booked = line.move_id.line_ids
        attempt((booked.matched_debit_ids.debit_move_id | booked.matched_credit_ids.credit_move_id).move_id._liwan_require_open_journal)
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

        A company that matches with review (``auto_match_scope``) also tries the reconciliation rules on the lines no open
        item settles: the first rule that fits and clears the line becomes a pending proposal (``proposed``, written
        only with ``apply``), a rule whose lines do not clear it is ``rule_unbalanced`` in ``review``. A rule never
        reconciles a line: a person confirms or rejects its proposal. The patterns of the rules have ``MATCH_SECONDS`` for
        the request; a line not reached by then is ``failed`` in ``review`` (apply again), unless it already has a pending
        proposal, which stays and is left out of the answer. Two runs that apply at once: the later one is 409 ``conflict``.
        """
        require_capability('finance.bank.manage')
        reject_unknown(payload, {'apply'})
        apply = payload.get('apply', False)
        if not isinstance(apply, bool):
            raise ApiError(422, 'invalid', 'apply must be a boolean', field='apply')
        statement = _find_statement(statement_id)
        scope = request.env['liwan.finance.settings']._liwan_choice('auto_match_scope', statement.company_id)
        matched, review = [], []
        open_lines = statement.line_ids.filtered(lambda item: not item.is_reconciled and item.company_id == statement.company_id)
        found = _certain_matches(open_lines)
        # the entry and the account type of every candidate are read once here, not once per matched line
        every_candidate = request.env['account.move.line'].concat(*found.values())
        every_candidate.move_id.fetch(['name', 'company_id', 'journal_id', 'reversed_entry_id'])
        every_candidate.account_id.fetch(['account_type'])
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
                            if scope == RULES_WITH_REVIEW:
                                _clear_pending(line)
                            settled |= candidates
                except (ApiError, UserError) as error:
                    review.append(_failed(line, candidates, error))
                    continue
            if not apply and len(candidates) == 1:
                try:
                    candidates.move_id._liwan_require_open_journal()
                    check_bank_match(line, candidates)
                except PostingRefused as error:
                    review.append(_failed(line, candidates, error))
                    continue
            if len(candidates) == 1:
                matched.append({'line_id': line.id, 'move_line_id': candidates.id, 'entry': candidates.move_id.name})
            else:
                review.append({'line_id': line.id, 'reason': 'ambiguous' if candidates else 'no_match', 'candidates': candidates.ids})
        proposed = []
        if scope == RULES_WITH_REVIEW:
            unsettled = {item['line_id'] for item in review if item['reason'] == 'no_match'}
            proposed, problems, kept, held = _propose_rules(open_lines.filtered(lambda item: item.id in unsettled), apply)
            handled = {item['line_id'] for item in proposed} | kept
            if apply:
                _clear_stale_pending(open_lines.filtered(lambda item: item.id not in handled | held))
            review = [
                {**item, 'reason': problems[item['line_id']][0], **problems[item['line_id']][1]} if item['line_id'] in problems else item
                for item in review if item['line_id'] not in handled
            ]
        if apply and (matched or proposed):
            request.env['liwan.finance.audit.event']._liwan_log(
                'bank_statement_auto_reconciled', statement, outcome=f'{len(matched)} lines, {len(proposed)} proposed',
            )
        return {'applied': apply, 'scope': scope, 'matched': matched, 'proposed': proposed, 'review': review}
