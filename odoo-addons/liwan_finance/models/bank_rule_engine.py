# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The reconciliation rules of a company matched in Python over its bank statement lines, and the lines each one books.

Stock and OCA decide a rule in SQL (with a swapped ``between`` range, unescaped ``ILIKE`` wildcards and a regular
expression dialect that is not Python's) and book its lines through a conversion that applies the rate twice on a line in a
foreign currency. Nothing here reads Odoo tables by SQL: the rules are loaded once per company with their relations, a rule
is decided over a line's own fields, and the lines it books are computed in the currency of the bank transaction (the
statement line's foreign currency, else its journal's) and carried to the company currency at the rate the bank itself
applied to the line, so a rule that clears a line clears it in both currencies.

A booked line is a signed amount like a journal item (positive debit, negative credit). ``compute_lines`` is the one place
that turns a rule and a statement line into them; it is used to preview a proposal and to book it.
"""
import re
from dataclasses import dataclass, field
from time import monotonic

from odoo import Command, fields
from odoo.fields import Domain
from odoo.tools import html2plaintext

from .safe_regex import compile_safe, search
from .vendor_withholding import Booking, bank_booking_refusal, unbilled_bank_payees
from odoo.addons.liwan_finance.serializers.analytic import distribution_shares

PERCENTAGE_TYPES = ('percentage', 'percentage_st_line')
# The time one request may spend running rule patterns on statement lines (matching a statement, showing its proposals,
# confirming a batch); the patterns are bounded one by one (``safe_regex``), this bounds their sum.
MATCH_SECONDS = 5.0
# Digits and separators of Arabic and Persian labels read as the ASCII ones a number is parsed from.
ASCII_DIGITS = str.maketrans({
    **{chr(0x0660 + digit): str(digit) for digit in range(10)}, **{chr(0x06F0 + digit): str(digit) for digit in range(10)},
    '\u066b': '.', '\u066c': ',', '\u060c': ',',
})
AMOUNT_TEXT = re.compile(r'[0-9][0-9.,]*')
FIRST_GROUP = re.compile(r'[1-9][0-9]{0,2}')
GROUP = re.compile(r'[0-9]{3}')


class MatchTimeSpentError(Exception):
    """The request has used its ``MATCH_SECONDS`` of rule matching."""


class HiddenTaxesError(Exception):
    """The rule books taxes the caller may not read: computed without them it would book no tax line, so it books nothing."""


HIDDEN_TAXES_MESSAGE = 'the rule books taxes you may not read'


class MatchBudget:
    """The time left for running rule patterns in one request, checked before every rule and before every pattern.

    It also keeps, for that request, what the vendor withholding guard reads of each company (``withholding``, for
    ``unbilled_bank_payees``) and the refusal built for each set of parties (``refusals``), so many lines of non-resident
    parties do not repeat them."""

    def __init__(self):
        self.deadline = monotonic() + MATCH_SECONDS
        self.withholding = {}
        self.refusals = {}

    def spend_check(self):
        """``MatchTimeSpentError`` once the time is used up."""
        if monotonic() > self.deadline:
            raise MatchTimeSpentError


def line_amounts(line):
    """``(transaction currency, transaction amount, company amount)`` of an open statement line.

    The same facts stock books on the liquidity item: the amount is in the journal currency; a line with a foreign
    currency was paid in that one, and the company amount is the journal amount converted at the line's date unless one
    of the two currencies is the company's own.
    """
    company_currency = line.company_id.currency_id
    journal_currency = line.currency_id
    transaction_currency = line.foreign_currency_id or journal_currency
    transaction_amount = line.amount_currency if line.foreign_currency_id else line.amount
    if journal_currency == company_currency:
        company_amount = line.amount
    elif transaction_currency == company_currency:
        company_amount = transaction_amount
    else:
        company_amount = journal_currency._convert(line.amount, company_currency, line.company_id, line.date)
    return transaction_currency, transaction_amount, company_amount


def _label_test(mode, parameter, budget):
    """``text -> bool`` for a label condition: a case-insensitive substring, or a regular expression searched in the text
    (``MatchTimeSpentError`` when ``budget`` is spent before it runs)."""
    if mode == 'match_regex':
        pattern = compile_safe(parameter or '', re.IGNORECASE)

        def regex_found(text):
            budget.spend_check()
            return bool(search(pattern, text))

        return regex_found
    needle = (parameter or '').lower()
    return lambda text: needle in text.lower()


def _grouped(text, separator):
    """The digits of ``text`` when ``separator`` only groups its thousands (``1,250,000``), else None."""
    groups = text.split(separator)
    if FIRST_GROUP.fullmatch(groups[0]) and all(GROUP.fullmatch(group) for group in groups[1:]):
        return ''.join(groups)
    return None


def parse_amount(text, decimals):
    """The number written in ``text``, or None when it can be read two ways or is not a number.

    The last separator is the decimal mark when both ``.`` and ``,`` appear (the other only groups thousands); a
    separator that repeats groups thousands. A single ``,`` before exactly three digits groups thousands in a currency of
    at most two decimals (``1,250`` is 1250) and is ambiguous in one of three; a single ``.`` before exactly three digits
    is the decimal mark in a currency of three decimals (``2.500`` is 2.5) and ambiguous in any other (``12.500`` is 12.5
    or 12500); any other single separator is the decimal mark. Digits and separators of Arabic labels (including the
    Arabic comma and thousands separator) are read as ASCII ones.
    """
    text = text.translate(ASCII_DIGITS).strip()
    if not AMOUNT_TEXT.fullmatch(text):
        return None
    marks = {char for char in text if char in '.,'}
    if not marks:
        return float(text)
    if len(marks) == 2:
        mark = text[max(text.rfind('.'), text.rfind(',')):][0]
        integer, _mark, fraction = text.rpartition(mark)
        grouped = _grouped(integer, ',' if mark == '.' else '.') if mark not in integer else None
        return float(f'{grouped}.{fraction or 0}') if grouped else None
    mark = marks.pop()
    if text.count(mark) > 1:
        grouped = _grouped(text, mark)
        return float(grouped) if grouped else None
    integer, fraction = text.split(mark)
    if len(fraction) == 3 and FIRST_GROUP.fullmatch(integer):
        if mark == ',':
            return float(integer + fraction) if decimals < 3 else None
        if decimals != 3:
            return None
    return float(f'{integer}.{fraction or 0}')


def _extract_amount(pattern, texts, decimals, budget):
    """The amount a ``regex`` rule line reads from the first text it matches: 0.0 when no text matches, None when the
    match is not a number ``parse_amount`` can read without guessing (the rule then books nothing for that line, and a
    later rule may still propose). ``MatchTimeSpentError`` when ``budget`` is spent before a text is searched.

    Two capture groups are the integer and the decimal part; otherwise the match is a number as ``parse_amount`` reads it.
    """
    for text in texts:
        budget.spend_check()
        found = search(pattern, text)
        if not found:
            continue
        groups = found.groups() or (found.group(0),)
        if len(groups) > 1:
            integer, decimal = (re.sub(r'\D', '', (part or '').translate(ASCII_DIGITS)) for part in groups[:2])
            return float(f'{integer or 0}.{decimal or 0}')
        return parse_amount(groups[0] or '', decimals)
    return 0.0


@dataclass
class Rule:
    """One loaded rule: its conditions in a form a statement line is tested against without touching the database.

    A rule belongs to one request and carries the ``budget`` of that request: every pattern it runs checks it first."""

    record: object
    journals: frozenset
    partners: frozenset
    amount: tuple | None
    label: object
    patterns: dict
    budget: MatchBudget
    shares: dict = field(default_factory=dict)
    hidden_taxes: bool = False

    @property
    def id(self):
        return self.record.id

    @property
    def name(self):
        return self.record.name

    @property
    def has_tax(self):
        return self.hidden_taxes or bool(self.record.line_ids.tax_ids)

    def usable_in(self, currency):
        """Whether the rule may book a line in ``currency``.

        A fixed amount, or one read from the label, is in the currency of the rule's journals, so a rule applies to a
        line in another currency than the company's only when its journals are pinned to that currency.
        """
        company_currency = self.record.company_id.currency_id
        if currency == company_currency or all(line.amount_type in PERCENTAGE_TYPES for line in self.record.line_ids):
            return True
        journals = self.record.match_journal_ids
        return bool(journals) and all((journal.currency_id or company_currency) == currency for journal in journals)

    def matches(self, line):
        """Whether the conditions of the rule hold for ``line``: journal, partner, amount and label (``MatchTimeSpentError``
        when its budget is spent before the label pattern runs)."""
        if self.journals and line.journal_id.id not in self.journals:
            return False
        if self.partners and not self.partners & {line.partner_id.id, line.partner_id.commercial_partner_id.id}:
            return False
        if self.amount:
            mode, minimum, maximum = self.amount
            amount = line.currency_id.round(line.amount)
            if (mode == 'lower' and amount > maximum) or (mode == 'greater' and amount < minimum) or (
                mode == 'between' and not minimum <= amount <= maximum
            ):
                return False
        if self.label:
            found = any(self.label(text) for text in _texts(line))
            if found == (self.record.match_label == 'not_contains'):
                return False
        return True


def _texts(line):
    """The texts of a statement line a label condition reads: its reference and its note."""
    return [text for text in (line.payment_ref, html2plaintext(line.narration) if line.narration else '') if text]


def _hides_taxes(record):
    """Whether a line of ``record`` carries a tax the caller may not read (reading ``tax_ids`` leaves such a tax out).

    ``any!`` tests the relation without the record rules of the taxes and tells only that one exists, never which."""
    readable = record.line_ids.tax_ids
    # ``any!`` skips the record rules of the taxes, so it sees the ones reading ``tax_ids`` drops; it only answers whether
    # one exists, never which tax or what it holds, and no ``sudo()`` is needed for that.
    hidden = Domain('model_id', '=', record.id) & Domain('tax_ids', 'any!', Domain('id', 'not in', readable.ids))
    return bool(record.env['account.reconcile.model.line'].search_count(hidden, limit=1))


def compile_rule(record, budget):
    """The loaded form of ``record`` (one rule) for a request that spends ``budget``, with its analytic shares read once."""
    lines = record.line_ids
    return Rule(
        record=record,
        journals=frozenset(record.match_journal_ids.ids),
        partners=frozenset(record.match_partner_ids.ids),
        amount=(record.match_amount, record.match_amount_min, record.match_amount_max) if record.match_amount else None,
        label=_label_test(record.match_label, record.match_label_param, budget) if record.match_label else None,
        patterns={line.id: compile_safe(line.amount_string) for line in lines if line.amount_type == 'regex'},
        budget=budget,
        shares=distribution_shares(lines),
        hidden_taxes=_hides_taxes(record),
    )


def load_rules(company, budget):
    """The active rules of ``company`` that can propose, in the order they are tried, for a request that spends ``budget``.

    A rule proposes when every counterpart line names its account and it states a condition (the rules stock seeds with
    no account, and a rule that would match every line, never do).
    """
    records = company.env['account.reconcile.model'].search([('company_id', '=', company.id), ('active', '=', True)], order='sequence, id')
    return [
        compile_rule(record, budget) for record in records
        if record._liwan_is_configured() and (record.match_label or record.match_amount or record.match_partner_ids)
    ]


@dataclass
class Computation:
    """What a rule books for a statement line: ``lines`` (signed, debit positive) and whether they clear it; ``refusal`` is
    the code of the refusal that keeps it from booking anything (a vendor withholding one), else None."""

    lines: list
    total: float
    company_total: float
    balanced: bool
    has_tax: bool
    refusal: str | None = None


def no_booking(has_tax=False, refusal=None):
    """What a rule that books nothing and clears nothing computes, and the code of the refusal that keeps it from booking."""
    return Computation(lines=[], total=0.0, company_total=0.0, balanced=False, has_tax=has_tax, refusal=refusal)


def _fiscal_position(cache, partner):
    """The fiscal position of ``partner`` (one lookup per partner and run)."""
    if partner.id not in cache:
        cache[partner.id] = partner.env['account.fiscal.position']._get_fiscal_position(partner)
    return cache[partner.id]


def _rule_line_amount(rule_line, pattern, remaining, line_amount, texts, currency, budget):
    """What ``rule_line`` books of ``remaining`` (signed; the amount it must clear), in the transaction currency; None for
    an amount read from the label that cannot be read without guessing."""
    sign = 1 if remaining > 0 else -1
    if rule_line.amount_type == 'percentage':
        return currency.round(remaining * rule_line.amount / 100.0)
    if rule_line.amount_type == 'percentage_st_line':
        return currency.round(abs(line_amount) * rule_line.amount / 100.0 * sign)
    if rule_line.amount_type == 'fixed':
        return currency.round(rule_line.amount * sign)
    amount = _extract_amount(pattern, texts, currency.decimal_places, budget)
    return None if amount is None else currency.round(amount * sign)


def compute_lines(line, rule, residual, residual_company, fiscal_positions):
    """The lines ``rule`` books to clear ``residual`` of ``line`` (``residual_company`` in the company currency).

    ``residual`` and ``residual_company`` are what is left to clear in the transaction and in the company currency,
    signed as a journal item (a bank fee leaves a debit to book). A line is computed in the transaction currency,
    taxes included, and each amount reaches the company currency at the rate ``residual_company / residual``, the one the
    bank applied; when the lines clear the transaction the rounding of the company currency is settled on the largest
    one, so both currencies clear together. A rule that reads an amount from the label and cannot read it without guessing
    books nothing for the line. ``MatchTimeSpentError`` when the budget of ``rule`` is spent before a pattern runs,
    ``HiddenTaxesError`` when the rule carries a tax the caller may not read.
    """
    if rule.hidden_taxes:
        raise HiddenTaxesError
    currency, line_amount, _company_amount = line_amounts(line)
    company_currency = line.company_id.currency_id
    texts = _texts(line)
    remaining = residual
    parts = []
    for rule_line in rule.record.line_ids:
        if currency.is_zero(remaining):
            break
        amount = _rule_line_amount(rule_line, rule.patterns.get(rule_line.id), remaining, line_amount, texts, currency, rule.budget)
        if amount is None:
            return no_booking(rule.has_tax)
        if currency.is_zero(amount):
            continue
        sign = 1 if amount > 0 else -1
        partner = rule_line.partner_id or line.partner_id
        shares = rule.shares[rule_line]
        distribution = {str(share['account']['id']): share['percent'] for share in shares} or False
        base, taxes = amount, rule_line.tax_ids
        tax_parts = []
        if taxes:
            position = _fiscal_position(fiscal_positions, line.partner_id)
            taxes = position.map_tax(taxes) if position else taxes
            refund = (taxes[:1].type_tax_use == 'sale' and amount > 0) or (taxes[:1].type_tax_use == 'purchase' and amount < 0)
            computed = taxes.compute_all(abs(amount), currency=currency, is_refund=refund, partner=line.partner_id)
            base = sign * computed['total_excluded']
            tax_parts = [{
                'account': line.env['account.account'].browse(tax['account_id'] or rule_line.account_id.id),
                'partner': partner, 'label': ' '.join(filter(None, [rule_line.label or line.payment_ref, tax['name']])),
                'amount': sign * tax['amount'], 'taxes': line.env['account.tax'],
                'analytic_distribution': distribution if tax['analytic'] else False, 'shares': shares if tax['analytic'] else [],
                'tax_ids': tax['tax_ids'], 'tag_ids': tax['tag_ids'], 'repartition_id': tax['tax_repartition_line_id'],
                'group_id': tax['group'].id if tax['group'] else False,
            } for tax in computed['taxes']]
            base_tags = computed['base_tags']
        else:
            base_tags = []
        parts.append({
            'account': rule_line.account_id, 'partner': partner, 'label': rule_line.label or line.payment_ref, 'amount': base,
            'taxes': taxes, 'analytic_distribution': distribution, 'shares': shares, 'tax_ids': taxes.ids, 'tag_ids': base_tags,
            'repartition_id': False, 'group_id': False,
        })
        parts += tax_parts
        remaining = currency.round(remaining - base - sum(part['amount'] for part in tax_parts))
    total = currency.round(sum(part['amount'] for part in parts))
    cleared = bool(parts) and currency.is_zero(residual - total)
    rate = residual_company / residual if residual else 1.0
    for part in parts:
        part['company_amount'] = company_currency.round(part['amount'] * rate)
    if cleared:
        difference = residual_company - sum(part['company_amount'] for part in parts)
        if not company_currency.is_zero(difference):
            max(parts, key=lambda part: abs(part['company_amount']))['company_amount'] += difference
    company_total = company_currency.round(sum(part['company_amount'] for part in parts))
    return Computation(
        lines=parts, total=total, company_total=company_total,
        balanced=cleared and company_currency.is_zero(residual_company - company_total), has_tax=rule.has_tax,
    )


def bookings(computation):
    """The lines ``computation`` books, as the withholding guard of a bank line reads them."""
    return [Booking(part['account'], part['partner'], part['company_amount']) for part in computation.lines]


def withholding_refusal(line, computation, budget):
    """The refusal confirming ``computation`` for ``line`` would meet from the vendor withholding guard, else None; the
    company's facts and the refusal of each set of parties are read once per ``budget``."""
    parties = unbilled_bank_payees(line, bookings(computation), budget.withholding)
    if not parties:
        return None
    key = (line.company_id.id, *sorted(party.id for party in parties))
    if key not in budget.refusals:
        budget.refusals[key] = bank_booking_refusal(line.company_id, parties, 'reconcile_model_id')
    return budget.refusals[key]


def first_match(line, rules, rejected_rule_ids, fiscal_positions):
    """``(rule, computation)`` of the first rule that fits ``line`` and books something, or None.

    Rules are tried in order; one the caller already rejected for this line is skipped, and so is one whose fixed amounts
    are not in the line's currency. ``MatchTimeSpentError`` when the budget of the rules is spent before the next rule or
    the next pattern is tried, ``HiddenTaxesError`` when the first rule that fits carries a tax the caller may not read.
    """
    currency, amount, company_amount = line_amounts(line)
    for rule in rules:
        rule.budget.spend_check()
        if rule.id in rejected_rule_ids or not rule.usable_in(currency) or not rule.matches(line):
            continue
        computation = compute_lines(line, rule, -amount, -company_amount, fiscal_positions)
        if computation.lines:
            return rule, computation
    return None


def reconcile_data_lines(line, computation, rule, first_auxiliary_id):
    """The OCA reconcile lines (the dictionaries its widget and ``reconcile_bank_line`` read) for ``computation``."""
    currency = line_amounts(line)[0]
    company_currency = line.company_id.currency_id
    items = []
    for index, part in enumerate(computation.lines):
        balance = part['company_amount']
        partner = part['partner']
        items.append({
            'reference': f'reconcile_auxiliary;{first_auxiliary_id + index}', 'id': False,
            'account_id': [part['account'].id, part['account'].display_name],
            'partner_id': [partner.id, partner.display_name] if partner else False,
            'date': fields.Date.to_string(line.date), 'name': part['label'], 'kind': 'other',
            'amount': balance, 'debit': max(balance, 0.0), 'credit': max(-balance, 0.0),
            'currency_id': company_currency.id, 'line_currency_id': currency.id, 'currency_amount': part['amount'],
            'analytic_distribution': part['analytic_distribution'],
            'tax_ids': [Command.set(part['tax_ids'])] if part['tax_ids'] else [],
            'tax_tag_ids': [Command.set(part['tag_ids'])] if part['tag_ids'] else [],
            'tax_repartition_line_id': part['repartition_id'], 'group_tax_id': part['group_id'],
            'reconcile_model_id': rule.id,
        })
    return items


class Previews:
    """The computation of a rule for many statement lines of one request: each rule is loaded once, each partner's fiscal
    position is looked up once, no line costs a query of its own and the patterns of all of them spend one budget."""

    def __init__(self, env):
        self.env = env
        self.budget = MatchBudget()
        self.rules = {}
        self.fiscal_positions = {}

    def rule(self, record):
        """The loaded rule, or None for one that cannot propose (archived, incomplete or with a pattern ``safe_regex``
        refuses): such a rule is never compiled."""
        if record.id not in self.rules:
            usable = record.active and record._liwan_is_configured()
            self.rules[record.id] = compile_rule(record, self.budget) if usable else None
        return self.rules[record.id]

    def of(self, line, record):
        """``(rule, computation)`` of the rule ``record`` for the open statement line ``line``; a rule that cannot propose,
        whose patterns find the time of the request spent, that carries a tax the caller may not read or whose lines the
        vendor withholding guard refuses (``withholding_refusal``: confirming it would fail) books nothing, clears nothing
        and carries that refusal."""
        rule = self.rule(record)
        if not rule:
            return record, no_booking()
        _currency, amount, company_amount = line_amounts(line)
        try:
            computation = compute_lines(line, rule, -amount, -company_amount, self.fiscal_positions)
        except (MatchTimeSpentError, HiddenTaxesError):
            return rule, no_booking(rule.has_tax)
        refusal = withholding_refusal(line, computation, self.budget)
        if refusal:
            return rule, no_booking(rule.has_tax, refusal.code)
        return rule, computation
