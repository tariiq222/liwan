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

from odoo import Command, fields
from odoo.tools import html2plaintext

from odoo.addons.liwan_finance.serializers.analytic import distribution_shares

PERCENTAGE_TYPES = ('percentage', 'percentage_st_line')
AMOUNT_NUMBER = re.compile(r'([\d,.]+)[.,](\d*)')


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


def _label_test(mode, parameter):
    """``text -> bool`` for a label condition: a case-insensitive substring, or a regular expression searched in the text."""
    if mode == 'match_regex':
        pattern = re.compile(parameter or '', re.IGNORECASE)
        return lambda text: bool(pattern.search(text))
    needle = (parameter or '').lower()
    return lambda text: needle in text.lower()


def _extract_amount(pattern, texts):
    """The amount a ``regex`` rule line reads from the first text it matches, or 0.0.

    Two capture groups are the integer and the decimal part; otherwise the match is a number whose last separator
    (``.`` or ``,``) starts the decimals, or a whole number without any.
    """
    for text in texts:
        found = pattern.search(text)
        if not found:
            continue
        groups = found.groups() or (found.group(0),)
        if len(groups) > 1:
            integer, decimal = (re.sub(r'\D', '', part or '') for part in groups[:2])
            return float(f'{integer or 0}.{decimal or 0}')
        number = AMOUNT_NUMBER.fullmatch(groups[0] or '')
        if number:
            return float(re.sub(r'[,.]', '', number.group(1)) + '.' + (number.group(2) or '0'))
        if (groups[0] or '').isdigit():
            return float(groups[0])
    return 0.0


@dataclass
class Rule:
    """One loaded rule: its conditions in a form a statement line is tested against without touching the database."""

    record: object
    journals: frozenset
    partners: frozenset
    amount: tuple | None
    label: object
    patterns: dict
    shares: dict = field(default_factory=dict)

    @property
    def id(self):
        return self.record.id

    @property
    def name(self):
        return self.record.name

    @property
    def has_tax(self):
        return bool(self.record.line_ids.tax_ids)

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
        """Whether the conditions of the rule hold for ``line``: journal, partner, amount and label."""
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


def compile_rule(record):
    """The loaded form of ``record`` (one rule), with its analytic shares read once."""
    lines = record.line_ids
    return Rule(
        record=record,
        journals=frozenset(record.match_journal_ids.ids),
        partners=frozenset(record.match_partner_ids.ids),
        amount=(record.match_amount, record.match_amount_min, record.match_amount_max) if record.match_amount else None,
        label=_label_test(record.match_label, record.match_label_param) if record.match_label else None,
        patterns={line.id: re.compile(line.amount_string) for line in lines if line.amount_type == 'regex'},
        shares=distribution_shares(lines),
    )


def load_rules(company):
    """The active rules of ``company`` that can propose, in the order they are tried.

    A rule proposes when every counterpart line names its account and it states a condition (the rules stock seeds with
    no account, and a rule that would match every line, never do).
    """
    records = company.env['account.reconcile.model'].search([('company_id', '=', company.id), ('active', '=', True)], order='sequence, id')
    return [
        compile_rule(record) for record in records
        if record._liwan_is_configured() and (record.match_label or record.match_amount or record.match_partner_ids)
    ]


@dataclass
class Computation:
    """What a rule books for a statement line: ``lines`` (signed, debit positive) and whether they clear it."""

    lines: list
    total: float
    company_total: float
    balanced: bool
    has_tax: bool


def _fiscal_position(cache, partner):
    """The fiscal position of ``partner`` (one lookup per partner and run)."""
    if partner.id not in cache:
        cache[partner.id] = partner.env['account.fiscal.position']._get_fiscal_position(partner)
    return cache[partner.id]


def _rule_line_amount(rule_line, pattern, remaining, line_amount, texts, currency):
    """What ``rule_line`` books of ``remaining`` (signed; the amount it must clear), in the transaction currency."""
    sign = 1 if remaining > 0 else -1
    if rule_line.amount_type == 'percentage':
        return currency.round(remaining * rule_line.amount / 100.0)
    if rule_line.amount_type == 'percentage_st_line':
        return currency.round(abs(line_amount) * rule_line.amount / 100.0 * sign)
    if rule_line.amount_type == 'fixed':
        return currency.round(rule_line.amount * sign)
    return currency.round(_extract_amount(pattern, texts) * sign)


def compute_lines(line, rule, residual, residual_company, fiscal_positions):
    """The lines ``rule`` books to clear ``residual`` of ``line`` (``residual_company`` in the company currency).

    ``residual`` and ``residual_company`` are what is left to clear in the transaction and in the company currency,
    signed as a journal item (a bank fee leaves a debit to book). A line is computed in the transaction currency,
    taxes included, and each amount reaches the company currency at the rate ``residual_company / residual``, the one the
    bank applied; when the lines clear the transaction the rounding of the company currency is settled on the largest
    one, so both currencies clear together.
    """
    currency, line_amount, _company_amount = line_amounts(line)
    company_currency = line.company_id.currency_id
    texts = _texts(line)
    remaining = residual
    parts = []
    for rule_line in rule.record.line_ids:
        if currency.is_zero(remaining):
            break
        amount = _rule_line_amount(rule_line, rule.patterns.get(rule_line.id), remaining, line_amount, texts, currency)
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


def first_match(line, rules, rejected_rule_ids, fiscal_positions):
    """``(rule, computation)`` of the first rule that fits ``line`` and books something, or None.

    Rules are tried in order; one the caller already rejected for this line is skipped, and so is one whose fixed amounts
    are not in the line's currency.
    """
    currency, amount, company_amount = line_amounts(line)
    for rule in rules:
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
    position is looked up once, and no line costs a query of its own."""

    def __init__(self, env):
        self.env = env
        self.rules = {}
        self.fiscal_positions = {}

    def rule(self, record):
        if record.id not in self.rules:
            self.rules[record.id] = compile_rule(record)
        return self.rules[record.id]

    def of(self, line, record):
        """``(rule, computation)`` of the rule ``record`` for the open statement line ``line``."""
        rule = self.rule(record)
        _currency, amount, company_amount = line_amounts(line)
        return rule, compute_lines(line, rule, -amount, -company_amount, self.fiscal_positions)
