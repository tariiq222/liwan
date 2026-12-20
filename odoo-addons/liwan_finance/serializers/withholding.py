# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Wire shapes of vendor withholding: the invoice preview's prompt and the withholding lines of a payment."""
from .common import dump_ref
from odoo.addons.liwan_finance.models.vendor_withholding import (
    DEDUCTED,
    GROSS,
    evaluate_lines,
    is_non_resident,
    line_nature,
    mode_for,
    tax_kind,
    withholding_options,
)

POSTED_STATES = ('in_process', 'paid')
REVERSED_STATES = ('canceled', 'rejected')


def tax_kinds(taxes):
    """``{tax id: kind}`` (``tax_kind``) of ``taxes``, read once for a whole document rather than line by line."""
    return {tax.id: tax_kind(tax) for tax in taxes}


def dump_line_taxes(taxes, kinds):
    """The taxes of a document line: each ref with ``withholding``, its kind from ``kinds`` (``tax_kinds``)."""
    return [{**dump_ref(tax), 'withholding': kinds[tax.id]} for tax in taxes]


def dump_option(option):
    return {
        'tax': dump_ref(option.tax), 'kind': option.kind, 'category': option.category, 'rate': option.rate,
        'active': option.tax.active,
    }


def dump_invoice_withholding(env, company, move_type, partner, lines):
    """The withholding prompt of an invoice preview; ``lines`` are the resolved preview lines.

    ``applicable`` once the company prompts (``suggest`` or ``enforce``) and a service line of a non-resident vendor's bill
    is present; only then are the company's options listed. A wrong selection raises like any other tax refusal."""
    mode = mode_for(company)
    facts = [
        (index, line['_resolved_taxes'], line_nature(line.get('product'), line.get('_resolved_nature')))
        for index, line in enumerate(lines)
    ]
    issue, qualifying, missing, options = evaluate_lines(env, company, move_type, is_non_resident(partner), facts)
    applicable = mode != 'off' and bool(qualifying)
    return issue, {
        'mode': mode,
        'applicable': applicable,
        'options': [dump_option(option) for option in options.values()] if applicable else [],
        'missing_line_indexes': missing if applicable else [],
    }


class WithholdingFacts:
    """What the withholding rows of a page of payments read once for the whole page: each company's options, the
    Withholding Return tags and the posted cash-basis entries of the reconciliations ``partials``, by partial."""

    def __init__(self, env, partials):
        self.env = env
        self._options = {}
        self._tags = None
        caba = env['account.move'].search([('tax_cash_basis_rec_id', 'in', partials.ids), ('state', '=', 'posted')]) if partials else env['account.move']
        self._caba = caba.grouped('tax_cash_basis_rec_id')

    def options(self, company):
        if company.id not in self._options:
            self._options[company.id] = withholding_options(self.env, company)
        return self._options[company.id]

    @property
    def tags(self):
        if self._tags is None:
            self._tags = self.env['liwan.finance.withholding.report']._liwan_withholding_tags()
        return self._tags

    def cash_basis_moves(self, partials):
        moves = self.env['account.move']
        for partial in partials:
            moves |= self._caba.get(partial, moves)
        return moves


def _partials(counterpart):
    return counterpart.matched_debit_ids | counterpart.matched_credit_ids


def withholding_facts(counterpart):
    """The ``WithholdingFacts`` of the payments whose receivable/payable journal items are ``counterpart``."""
    return WithholdingFacts(counterpart.env, _partials(counterpart))


def _row(tax, kind, base, amount, currency, stage):
    return {
        'tax': dump_ref(tax), 'kind': kind, 'base': currency.round(base) + 0.0, 'amount': currency.round(amount) + 0.0,
        'currency': currency.name, 'stage': stage,
    }


def deducted_rows(withholding_lines, currency, stage):
    """The D rows of payment or register-wizard withholding lines, in the payment currency."""
    return [
        _row(line.tax_id, DEDUCTED, line.base_amount, line.amount, currency, stage)
        for line in withholding_lines.sorted(lambda item: (item.tax_id.id, item.id))
    ]


def _owed(line, tags):
    """Whether ``line`` is the leg of a G tax owed to the tax authority: its repartition carries a Withholding Return tag
    (a G tax also books the company's cost on a second leg, which nets it out)."""
    return bool(line.tax_repartition_line_id.tag_ids & tags)


def gross_estimate_rows(allocations, currency, facts=None):
    """Estimated G rows of an intended settlement: ``allocations`` is ``[(bill, amount in the bill currency)]``.

    The cash-basis entry recognises the bill's G tax in proportion to the amount settled against the bill total."""
    totals = {}
    facts = facts or WithholdingFacts(currency.env, currency.env['account.partial.reconcile'])
    tags = facts.tags
    for bill, amount in allocations:
        total = abs(bill.amount_total_in_currency_signed)
        if not total:
            continue
        options = facts.options(bill.company_id)
        factor = amount / total
        for tax_line in bill.line_ids.filtered(
            lambda item: item.tax_line_id.id in options and options[item.tax_line_id.id].kind == GROSS and _owed(item, tags),
        ):
            tax = tax_line.tax_line_id
            base = sum(bill.invoice_line_ids.filtered(lambda line, tax=tax: tax in line.tax_ids).mapped('amount_currency'))
            row = totals.setdefault(tax, [0.0, 0.0])
            row[0] += abs(base) * factor
            row[1] += abs(tax_line.amount_currency) * factor
    return [_row(tax, GROSS, base, amount, currency, 'estimated') for tax, (base, amount) in sorted(totals.items(), key=lambda item: item[0].id)]


def gross_posted_rows(payment, counterpart, facts):
    """The G rows realised by the payment's reconciliations: the tagged tax lines of the cash-basis entries of its partials."""
    caba = facts.cash_basis_moves(_partials(counterpart))
    if not caba:
        return []
    options = facts.options(payment.company_id)
    tags = facts.tags
    totals = {}
    for move in caba:
        for line in move.line_ids:
            if line.tax_line_id.id in options and options[line.tax_line_id.id].kind == GROSS and _owed(line, tags):
                totals.setdefault(line.tax_line_id, [0.0, 0.0, line.currency_id])[1] -= line.amount_currency
            for tax in line.tax_ids:
                if not line.tax_line_id and tax.id in options and options[tax.id].kind == GROSS:
                    totals.setdefault(tax, [0.0, 0.0, line.currency_id])[0] += line.amount_currency
    return [_row(tax, GROSS, base, amount, currency, 'posted')
            for tax, (base, amount, currency) in sorted(totals.items(), key=lambda item: item[0].id)]


def dump_payment_withholding(payment, counterpart, facts=None):
    """``(withholding_lines, net_amount)`` of a payment; ``counterpart`` are its receivable/payable journal items and
    ``facts`` what a page of payments reads once (``withholding_facts``), read for this payment alone when not given.

    D rows are the stock payment withholding lines: estimated on a draft, posted once posted, reversed once cancelled.
    G rows are the company-borne tax of the bills a posted payment settles (realised cash-basis lines), or the estimate of
    a draft's intended allocations; a cancelled payment has none. The net amount is what the vendor receives."""
    currency = payment.currency_id
    # A bounced cheque's reversal undid its withholding with its settlement, as a cancellation does.
    if payment.state in REVERSED_STATES or payment.liwan_cheque_bounced_move_id:
        stage = 'reversed'
    elif payment.state in POSTED_STATES:
        stage = 'posted'
    else:
        stage = 'estimated'
    facts = facts or withholding_facts(counterpart)
    rows = deducted_rows(payment.withholding_line_ids, currency, stage)
    if stage == 'posted':
        rows += gross_posted_rows(payment, counterpart, facts)
    elif payment.state == 'draft' and payment.liwan_intent_ids:
        rows += gross_estimate_rows([(row.move_line_id.move_id, row.amount) for row in payment.liwan_intent_ids], currency, facts)
    net = payment.amount if stage == 'reversed' else payment._liwan_net_amount()
    return rows, currency.round(net) + 0.0
