# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Vendor withholding at settlement: one classifier and evaluator, no ledger of its own.

The Saudi chart (``l10n_sa``) ships a gross (G) and a deducted (D) withholding tax per category. The document fact is
the tax on the vendor bill line (stock ``account.move.line.tax_ids``): a D tax is withheld from the payment by stock
``l10n_account_withholding_tax`` (the register wizard derives the payment withholding lines from the bill), a G tax is a
cash-basis tax the company bears, recognised by the stock cash-basis entry when the bill is reconciled.

Who must carry one: a service line (product of type service or ``purchase_nature='service'``; an unknown nature is
never taken for goods) of a vendor bill whose commercial vendor is declared non-resident (``liwan_non_resident`` of
``liwan_customers``). ``vendor_withholding`` (``liwan.finance.settings``, the bill's company) decides what a missing
tax does: nothing (``off``), a prompt (``suggest``), a refused settlement (``enforce``). Every mode honours and checks a
selected tax. Used by the invoice preview and routes, posting (``purchase_tax.validate_move_taxes``), the payment
routes, the deferred payment intent and the payable reconciliation guard.
"""
from typing import NamedTuple

from .fiscal_position import (
    _repartition_tag_names,
    ancestor_company_ids,
    is_saudi_company,
    is_wht_tax,
    resolve_template_record,
)
from .posting_gate import PostingRefused

DEDUCTED = 'D'
GROSS = 'G'
# (category, rate, stock chart template id of the gross tax); the deducted tax is the same id with ``_d``.
CATEGORIES = (
    ('rental', 5.0, 'sa_withholding_tax_5_rental'),
    ('tickets_or_air_freight', 5.0, 'sa_withholding_tax_5_tickets_or_air_freight'),
    ('international_telecommunication', 5.0, 'sa_withholding_tax_5_international_telecommunication'),
    ('distributed_profits', 5.0, 'sa_withholding_tax_5_distributed_profits'),
    # The stock template id carries this spelling.
    ('insurance_and_reinsurance', 5.0, 'sa_withholding_tax_5_insurance_amd_reinsurance'),
    ('royalties', 15.0, 'sa_withholding_tax_15_royalties'),
    ('others', 15.0, 'sa_withholding_tax_15_others'),
    ('managerial', 20.0, 'sa_withholding_tax_20_managerial'),
)
NOT_SERVICE = ('goods', 'customs_vat')
BILL_TYPES = ('in_invoice',)
REQUIRED = 'withholding_required'
SETUP_MISSING = 'withholding_setup_missing'
SPLIT_REQUIRED = 'withholding_split_required'


class Option(NamedTuple):
    """A valid withholding tax of a company: ``kind`` D or G, its category and its rate."""
    tax: object
    kind: str
    category: str
    rate: float


def mode_for(company):
    return company.env['liwan.finance.settings']._liwan_choice('vendor_withholding', company)


def is_non_resident(partner):
    return bool(partner and partner.commercial_partner_id.liwan_non_resident)


def _valid(tax, kind, rate, company):
    """A stock withholding tax with the exact mechanics of its kind, owned by ``company`` or an ancestor of it."""
    if (tax.company_id.id not in ancestor_company_ids(company) or tax.type_tax_use != 'purchase'
            or tax.tax_scope != 'service' or not any(name.endswith('_W_' + kind) for name in _repartition_tag_names(tax, 'invoice', 'base'))):
        return False
    if kind == DEDUCTED:
        return tax.is_withholding_tax_on_payment and tax.amount_type == 'percent' and tax.amount == -rate
    return (not tax.is_withholding_tax_on_payment and tax.amount_type == 'division' and tax.amount == rate
            and tax.tax_exigibility == 'on_payment')


def withholding_options(env, company):
    """``{tax_id: Option}`` of the valid stock withholding taxes of ``company``, archived ones included (a D tax ships archived)."""
    if not company or not is_saudi_company(company):
        return {}
    options = {}
    for category, rate, key in CATEGORIES:
        for kind, suffix in ((GROSS, ''), (DEDUCTED, '_d')):
            tax = resolve_template_record(env, company, key + suffix)
            if tax and _valid(tax, kind, rate, company):
                options[tax.id] = Option(tax, kind, category, rate)
    return options


def line_nature(product, purchase_nature):
    """The nature of a bill line: its product's kind, else its ``purchase_nature``, else unknown (``None``)."""
    if product:
        return 'service' if product.type == 'service' else 'goods'
    return purchase_nature or None


def line_option(env, options, taxes, nature, move_type, field):
    """The withholding option a line carries, ``None`` when none; ``(reason, message, field)`` for a wrong selection."""
    withholding = taxes.filtered(is_wht_tax)
    if not withholding:
        return None, None
    if not move_type.startswith('in_'):
        return None, ('withholding_not_service', env._('Withholding taxes apply to vendor bills only.'), field)
    if len(withholding) > 1:
        kinds = {options[tax.id].kind for tax in withholding if tax.id in options}
        if len(kinds) > 1:
            return None, ('withholding_mixed', env._('A line cannot carry a deducted and a company-borne withholding tax together.'), field)
        return None, ('withholding_duplicate', env._('A line carries at most one withholding tax.'), field)
    option = options.get(withholding.id)
    if not option:
        return None, ('withholding_tax_invalid', env._('This withholding tax is not a valid withholding tax of the company.'), field)
    if nature in NOT_SERVICE:
        return None, ('withholding_not_service', env._('Withholding applies to service lines, not goods or customs VAT.'), field)
    return option, None


def evaluate_lines(env, company, move_type, partner, lines):
    """Evaluate ``lines`` (``[(index, taxes, nature)]``) of one document.

    Returns ``(issue, qualifying, missing, options)``: the first wrong selection (``(reason, message, field)`` or
    ``None``), the indexes of the service lines of a non-resident vendor's bill, those without a withholding tax, and
    the company's options."""
    options = withholding_options(env, company)
    qualifying, missing = [], []
    non_resident = move_type in BILL_TYPES and is_non_resident(partner)
    for index, taxes, nature in lines:
        option, issue = line_option(env, options, taxes, nature, move_type, f'lines[{index}].tax_ids')
        if issue:
            return issue, [], [], options
        if non_resident and nature not in NOT_SERVICE:
            qualifying.append(index)
            if not option:
                missing.append(index)
    return None, qualifying, missing, options


def move_lines(move):
    """``[(index, taxes, nature)]`` of the product lines of ``move``, indexed like the API's ``lines``."""
    return [
        (index, line.with_context(active_test=False).tax_ids, line_nature(line.product_id, line.liwan_purchase_nature))
        for index, line in enumerate(move.invoice_line_ids) if line.display_type == 'product'
    ]


def move_issue(move):
    """The first wrong withholding selection of ``move`` as ``(reason, message, field)``, else ``None``."""
    issue, _qualifying, _missing, _options = evaluate_lines(
        move.env, move.company_id, move.move_type, move.partner_id, move_lines(move),
    )
    return issue


def move_missing(move):
    """The indexes of the service lines of a non-resident vendor's bill that carry no withholding tax."""
    _issue, _qualifying, missing, _options = evaluate_lines(
        move.env, move.company_id, move.move_type, move.partner_id, move_lines(move),
    )
    return missing


def bill_taxes(bills, kind):
    """The withholding taxes of ``kind`` the product lines of ``bills`` carry."""
    taxes = bills.env['account.tax']
    for bill in bills:
        options = withholding_options(bill.env, bill.company_id)
        for line in bill.invoice_line_ids.filtered(lambda item: item.display_type == 'product'):
            taxes |= line.with_context(active_test=False).tax_ids.filtered(
                lambda tax: tax.id in options and options[tax.id].kind == kind,
            )
    return taxes


def missing_coverage(bills):
    """``{bill_id: [line indexes]}`` of the uncovered service lines of the bills whose company enforces withholding."""
    missing = {}
    for bill in bills.filtered(lambda move: move.move_type in BILL_TYPES):
        if mode_for(bill.company_id) == 'enforce':
            indexes = move_missing(bill)
            if indexes:
                missing[bill.id] = indexes
    return missing


def required_refusal(env, missing, message=None):
    return PostingRefused(
        message or env._('A service line of a non-resident vendor needs its withholding tax before it is paid.'),
        REQUIRED, 'invoice_ids',
        details={'invoice_ids': sorted(missing), 'lines': {str(key): value for key, value in sorted(missing.items())}},
    )


def setup_problems(bills):
    """The settlement setup the withholding taxes of ``bills`` need and the company lacks, as field names."""
    problems = []
    deducted = bill_taxes(bills, DEDUCTED)
    if deducted.filtered(lambda tax: not tax.active):
        problems.append('tax_active')
    # Stock numbers each payment withholding line from the tax's sequence; a registration types no number.
    if deducted.filtered(lambda tax: not tax.withholding_sequence_id):
        problems.append('withholding_sequence_id')
    if bill_taxes(bills, GROSS):
        for company in bills.company_id:
            if not company.tax_exigibility or not company.tax_cash_basis_journal_id:
                problems.append('tax_cash_basis_journal_id')
                break
    return problems


def payment_lines_problem(bills, withholding_lines):
    """Whether ``withholding_lines`` (payment or register wizard) cover exactly the D taxes of ``bills`` with positive
    amounts: a missing, an unrelated or a zero line is a problem."""
    expected = bill_taxes(bills, DEDUCTED)
    given = withholding_lines.tax_id
    if given != expected:
        return True
    return any(line.base_amount <= 0 or line.amount <= 0 for line in withholding_lines)


def check_register(wizard, invoices):
    """Refuse a registration of ``invoices`` that withholding forbids, before any payment exists.

    Called with the CE register wizard already computed. Every mode checks the D taxes the bills carry; ``enforce``
    also refuses uncovered service lines."""
    env = wizard.env
    missing = missing_coverage(invoices)
    if missing:
        raise required_refusal(env, missing)
    problems = setup_problems(invoices)
    if problems:
        raise PostingRefused(
            env._('Complete the withholding setup before paying: %(fields)s.', fields=', '.join(problems)),
            SETUP_MISSING, 'invoice_ids', details={'setup': problems},
        )
    deducted = bill_taxes(invoices, DEDUCTED)
    if deducted and len(invoices) > 1:
        residual = sum(invoices.mapped('amount_residual'))
        if invoices.currency_id.compare_amounts(wizard.amount, residual) < 0:
            raise PostingRefused(
                env._('A partial payment of bills with deducted withholding is registered one bill at a time.'),
                SPLIT_REQUIRED, 'invoice_ids',
            )
    if (deducted or wizard.withholding_line_ids) and payment_lines_problem(invoices, wizard.withholding_line_ids):
        raise required_refusal(env, {invoice.id: [] for invoice in invoices},
                               env._('The withholding of this payment does not match the withholding taxes of the bills.'))


def check_partial(partial):
    """Refuse a payable reconciliation that would settle an uncovered non-resident service bill without its withholding.

    Applies when the bill's company enforces withholding. The counterpart of a bill carrying a D tax must be a payment
    whose withholding lines name that tax (a registered payment); credit notes, other bills and exchange entries offset
    freely."""
    for bill_line, other in ((partial.debit_move_id, partial.credit_move_id), (partial.credit_move_id, partial.debit_move_id)):
        bill = bill_line.move_id
        if (bill.move_type not in BILL_TYPES or bill_line.account_id.account_type != 'liability_payable'
                or other.move_id.move_type in ('in_invoice', 'in_refund', 'in_receipt')
                or other.journal_id == bill.company_id.currency_exchange_journal_id
                or mode_for(bill.company_id) != 'enforce' or not is_non_resident(bill.partner_id)):
            continue
        missing = move_missing(bill)
        if missing:
            raise required_refusal(bill.env, {bill.id: missing})
        deducted = bill_taxes(bill, DEDUCTED)
        payment = other.move_id.origin_payment_id
        if deducted and (not payment or deducted - payment.withholding_line_ids.tax_id):
            raise required_refusal(
                bill.env, {bill.id: []},
                bill.env._('Register the payment against the bill so its withholding is deducted.'),
            )


def check_advance(partner, payment_type, partner_type, company):
    """An outgoing payment to a non-resident vendor that names no bill is refused while ``company`` enforces withholding:
    the bill is registered first (owner decision ``bill_first``)."""
    if (payment_type == 'outbound' and partner_type == 'supplier' and is_non_resident(partner)
            and mode_for(company) == 'enforce'):
        raise PostingRefused(
            company.env._('Register the vendor bill first: an advance to a non-resident vendor cannot carry its withholding.'),
            REQUIRED, 'partner_id', details={'invoice_ids': [], 'lines': {}},
        )
