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
from collections import defaultdict
from typing import NamedTuple

from .fiscal_position import (
    _lock_rows,
    _repartition_tag_names,
    ancestor_company_ids,
    is_saudi_company,
    is_wht_tax,
    resolve_template_record,
)
from .posting_gate import PostingRefused
from .res_company import OUTSTANDING_PAYMENTS, OUTSTANDING_RECEIPTS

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
# The account types money leaves by: a bank or cash account, a credit card.
LIQUIDITY = ('asset_cash', 'liability_credit_card')
# The documents a non-resident party's receivable item may be refunded from: an invoice or a credit note.
SALE_DOCUMENTS = ('out_invoice', 'out_refund', 'out_receipt')
# The chart references of the inbound and outbound outstanding payment accounts (stock ``account.payment``).
DEFAULT_OUTSTANDING = {'inbound': OUTSTANDING_RECEIPTS, 'outbound': OUTSTANDING_PAYMENTS}
BILL_TYPES = ('in_invoice',)
# The refusals of a settlement, each with its own remedy:
# a service line of a non-resident vendor's bill carries no withholding tax (add it to the bill);
REQUIRED = 'withholding_required'
# money to a non-resident vendor with no bill: an advance, a refund beyond the open credit, an entry booked by hand on
# the payable (owner decision ``bill_first``: register the vendor bill first);
BILL_FIRST = 'withholding_bill_first'
# a bill with a deducted tax settled by anything but a payment registered against it (register a payment on the bill);
REGISTRATION_REQUIRED = 'withholding_registration_required'
# a payment carrying withholding set against what it was not registered for (cancel it and register again);
REALLOCATION = 'withholding_payment_reallocation'
# the company lacks what the bills' withholding taxes need (``setup`` names each problem);
SETUP_MISSING = 'withholding_setup_missing'
# a partial payment of several bills with a deducted tax (register bill by bill, or pay ``full_amount`` together).
SPLIT_REQUIRED = 'withholding_split_required'
# The payments the stock register wizard created in this transaction: settlements of bills, never advances.
REGISTERED = 'liwan.finance.registered_payments'


class Option(NamedTuple):
    """A valid withholding tax of a company: ``kind`` D or G, its category and its rate."""
    tax: object
    kind: str
    category: str
    rate: float


def mode_for(company):
    return company.env['liwan.finance.settings']._liwan_choice('vendor_withholding', company)


def is_non_resident(partner):
    """Whether ``partner`` is declared non-resident: its current commercial party is, or it is itself (a declared
    commercial party that was later given a parent keeps its own declaration)."""
    return bool(partner) and bool(partner.liwan_non_resident or partner.commercial_partner_id.liwan_non_resident)


def document_non_resident(move):
    """Whether the vendor of ``move`` is non-resident: its partner's current commercial party, or the commercial party
    the document stored when its partner was set (stock ``commercial_partner_id`` follows ``partner_id`` only). Either
    flagged counts, so detaching or re-parenting the contact a bill names never lifts its withholding."""
    return is_non_resident(move.partner_id) or is_non_resident(move.commercial_partner_id)


def tax_kind(tax):
    """``D`` for a withholding tax deducted from the payment, ``G`` for one the company bears, ``None`` for any other tax:
    read from the tax itself (``is_wht_tax`` and stock ``is_withholding_tax_on_payment``), whatever the setting or the
    vendor, so a screen keeps a chosen withholding tax apart from VAT."""
    if not is_wht_tax(tax):
        return None
    return DEDUCTED if tax.is_withholding_tax_on_payment else GROSS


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


def evaluate_lines(env, company, move_type, non_resident, lines):
    """Evaluate ``lines`` (``[(index, taxes, nature)]``) of one document whose vendor is ``non_resident`` or not.

    Returns ``(issue, qualifying, missing, options)``: the first wrong selection (``(reason, message, field)`` or
    ``None``), the indexes of the service lines of a non-resident vendor's bill, those without a withholding tax, and
    the company's options."""
    options = withholding_options(env, company)
    qualifying, missing = [], []
    non_resident = move_type in BILL_TYPES and non_resident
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
        move.env, move.company_id, move.move_type, document_non_resident(move), move_lines(move),
    )
    return issue


def move_missing(move):
    """The indexes of the service lines of a non-resident vendor's bill that carry no withholding tax."""
    _issue, _qualifying, missing, _options = evaluate_lines(
        move.env, move.company_id, move.move_type, document_non_resident(move), move_lines(move),
    )
    return missing


def bill_taxes(bills, kind):
    """The withholding taxes of ``kind`` the product lines of ``bills`` carry."""
    taxes = bills.env['account.tax']
    for bill in bills:
        lines = bill.invoice_line_ids.filtered(lambda item: item.display_type == 'product')
        if not lines.with_context(active_test=False).tax_ids.filtered(is_wht_tax):
            # Most bills carry no withholding tax: the company's options are not resolved for them.
            continue
        options = withholding_options(bill.env, bill.company_id)
        for line in lines:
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


def refusal_details(invoice_ids=(), lines=None, setup=(), full_amount=None, partner_ids=()):
    """The ``details`` of every withholding refusal, one shape for all codes: the bills concerned, the uncovered line
    indexes per bill, the missing setup, for a split the amount that pays the bills in full together and, for an entry
    typed by hand, the non-resident vendors it names that the caller can read."""
    return {
        'invoice_ids': sorted(invoice_ids), 'lines': {str(key): value for key, value in sorted((lines or {}).items())},
        'setup': list(setup), 'full_amount': full_amount, 'partner_ids': sorted(partner_ids),
    }


def required_refusal(env, missing):
    return PostingRefused(
        env._('A service line of a non-resident vendor needs its withholding tax before it is paid.'),
        REQUIRED, 'invoice_ids', details=refusal_details(missing, lines=missing),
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
            SETUP_MISSING, 'invoice_ids', details=refusal_details(invoices.ids, setup=problems),
        )
    deducted = bill_taxes(invoices, DEDUCTED)
    # Stock drops an early payment discount write-off once a payment carries withholding lines
    # (account/models/account_payment.py ``_prepare_move_lines_per_type``): a discounted amount is a partial payment.
    if deducted and len(invoices) > 1:
        currency = invoices.currency_id
        residual = sum(invoices.mapped('amount_residual'))
        if currency.compare_amounts(wizard.amount, residual) < 0:
            raise PostingRefused(
                env._('A partial payment of several bills with deducted withholding is registered one bill at a time; paying them in full together is allowed.'),
                SPLIT_REQUIRED, 'invoice_ids', details=refusal_details(invoices.ids, full_amount=currency.round(residual)),
            )
    if (deducted or wizard.withholding_line_ids) and payment_lines_problem(invoices, wizard.withholding_line_ids):
        raise PostingRefused(
            env._('The withholding of this payment does not match the withholding taxes of the bills.'),
            REQUIRED, 'invoice_ids', details=refusal_details(invoices.ids),
        )


def _manual_payable_entry(item):
    """Whether ``item`` sits on a payable in a journal entry booked by hand: no bill, payment, bounced cheque's reversal
    (``liwan_bounced_payment_id``, which only the bounce action can set), statement line or cash-basis entry made it."""
    move = item.move_id
    return (item.account_id.account_type == 'liability_payable' and move.move_type == 'entry'
            and not (move.origin_payment_id or move.liwan_bounced_payment_id or move.statement_line_id
                     or move.tax_cash_basis_origin_move_id))


def _rate_difference_partial(partial):
    """Whether ``partial`` balances a rate difference rather than settles a document: stock is reconciling the rate
    difference entry it is creating for a reconciliation (posted as the ``exchange_difference`` kind), or one side is a
    rate difference entry, the stock one a reconciliation links (``exchange_diff_partial_ids``) or a revaluation of
    ``liwan.finance.fx.revaluation`` (``liwan_fx_role``). Never decided by the journal: an entry typed by hand in the
    exchange journal is still an entry typed by hand."""
    moves = (partial.debit_move_id | partial.credit_move_id).move_id
    return partial.env['account.move']._liwan_creating_exchange_difference() or any(map(_rate_difference_move, moves))


def _rate_difference_move(move):
    """Whether ``move`` is a rate difference entry: the stock one a reconciliation links or a revaluation."""
    return bool(move.exchange_diff_partial_ids or move.liwan_fx_role)


def _unclassified_payable_settlement(item, other):
    """Whether ``other`` (a payment or a bank statement line) settles ``item``, a credit on a vendor's payable that is
    no bill or credit note: money out booked to the vendor without a document, an unclassified advance."""
    return (item.balance < 0 and _manual_payable_entry(item)
            and bool(other.move_id.origin_payment_id or other.move_id.statement_line_id))


def check_partial(partial):
    """Refuse a payable reconciliation that would settle a bill without its withholding.

    In every mode and for every vendor, the counterpart of a bill carrying a D tax must be a payment whose withholding
    lines name that tax (a registered payment): a bank line, a plain payment or an entry would settle it at gross.
    Credit notes, other bills and exchange entries offset freely. When the company enforces withholding and the vendor
    is non-resident (``document_non_resident``), an uncovered service bill is refused, and so are the entries booked by
    hand on its payable (owner decision ``bill_first``): a payment or a bank statement line that settles a payable
    credit which is no bill, and a payable debit which is no payment (money out without a document) set against a bill.
    A rate difference (``_rate_difference_partial``) settles nothing: whichever side holds it, it passes."""
    if _rate_difference_partial(partial):
        return
    for bill_line, other in ((partial.debit_move_id, partial.credit_move_id), (partial.credit_move_id, partial.debit_move_id)):
        _check_settlement(bill_line, other)
        check_unbacked(bill_line, other.move_id)


def _check_settlement(bill_line, other):
    """The refusal of ``check_partial`` for ``bill_line`` settled by ``other`` (one side of a partial)."""
    bill = bill_line.move_id
    company = bill.company_id
    enforced = ((is_non_resident(bill_line.partner_id) or document_non_resident(bill))
                and mode_for(company) == 'enforce')
    if enforced and _unclassified_payable_settlement(bill_line, other):
        raise manual_entry_refusal(company, bill_line.partner_id.commercial_partner_id)
    if (bill.move_type not in BILL_TYPES or bill_line.account_id.account_type != 'liability_payable'
            or other.move_id.move_type in ('in_invoice', 'in_refund', 'in_receipt')):
        return
    if enforced:
        if _manual_payable_entry(other):
            raise manual_entry_refusal(company, bill_line.partner_id.commercial_partner_id)
        missing = move_missing(bill)
        if missing:
            raise required_refusal(bill.env, {bill.id: missing})
    deducted = bill_taxes(bill, DEDUCTED)
    payment = other.move_id.origin_payment_id
    if deducted and (not payment or deducted - payment.withholding_line_ids.tax_id):
        if payment.withholding_line_ids:
            raise reallocation_refusal(bill.env, bill.ids)
        raise PostingRefused(
            bill.env._('Register the payment against the bill so its withholding is deducted.'),
            REGISTRATION_REQUIRED, 'invoice_ids', details=refusal_details(bill.ids),
        )


def _unbacked_item(item):
    """Whether ``item`` names a non-resident party, off a payable (``_check_settlement`` judges those), and is no document
    money may settle: not that party's receivable from an invoice or a credit note (a refund of a real credit), not a line
    of a payment, a bounced cheque's reversal, a bank statement line, a rate difference entry or one of the system posting
    kinds. The account type is read first, so an ordinary item costs no query."""
    move = item.move_id
    account_type = item.account_id.account_type
    if account_type == 'liability_payable' or not is_non_resident(item.partner_id):
        return False
    if account_type == 'asset_receivable' and move.move_type in SALE_DOCUMENTS:
        return False
    return not (move.origin_payment_id or move.liwan_bounced_payment_id or move.statement_line_id
                or _rate_difference_move(move) or move._liwan_posting_kind().system)


def _on_money(line, money):
    """Whether ``line`` sits on a money account: a bank, cash or card type, or one of ``money`` (``liquidity_accounts``)."""
    return line.account_id.account_type in LIQUIDITY or line.account_id in money


def _pays_out(move):
    """Whether ``move`` moves money out of its company: an outgoing bank statement line or payment, or an entry typed by
    hand (posting kind ``entry``, as ``check_manual_payment_entry`` judges) that credits a money account."""
    if move.statement_line_id:
        return move.statement_line_id.amount < 0
    if move.origin_payment_id:
        return move.origin_payment_id.payment_type == 'outbound'
    if move.move_type != 'entry' or move._liwan_posting_kind().name != 'entry':
        return False
    money = liquidity_accounts(move.company_id)
    return any(line.balance < 0 and _on_money(line, money) for line in move.line_ids)


def check_unbacked(item, money_move):
    """Refuse settling ``item`` (``_unbacked_item``) with the money ``money_move`` pays out, when its company enforces
    withholding (owner decision ``bill_first``): two steps through a clearing account ("Dr payable / Cr clearing, vendor
    named", then money out matched with the clearing credit) pay the vendor with no bill. A reconciliation that moves
    no money is not judged, nor an entry set against its own reversal (stock cancelling a rate difference)."""
    if not (_unbacked_item(item) and mode_for(item.company_id) == 'enforce'):
        return
    if item.move_id.reversed_entry_id == money_move or money_move.reversed_entry_id == item.move_id:
        return
    if _pays_out(money_move):
        message = item.env._(
            'Money paid out cannot settle an item of a non-resident vendor that is no bill: register the vendor bill and pay '
            'it, so its withholding is checked. A refund to a customer settles their invoice or credit note.',
        )
        raise _vendors_refusal(item.company_id, message, item.partner_id.commercial_partner_id, 'partner_id')


def check_bank_match(statement_line, items):
    """Refuse matching the open ``items`` with ``statement_line`` when ``check_partial`` would refuse the reconciliation,
    before it is booked: the counterpart the matching books sits on the statement line's own entry, so the judgement is
    the one a partial of each item with that entry gets (a rate difference entry passes, and an item that is on no payable
    and names no non-resident party costs no query). The refusal keeps its code and details, names the item in
    ``details.move_line_id`` and is on ``move_line_ids``."""
    for item in items:
        try:
            if item.account_id.account_type == 'liability_payable' and not _rate_difference_move(item.move_id):
                _check_settlement(item, statement_line.move_id.line_ids[:1])
            check_unbacked(item, statement_line.move_id)
        except PostingRefused as refusal:
            raise PostingRefused(
                str(refusal), refusal.code, 'move_line_ids', details={**refusal.details, 'move_line_id': item.id},
            ) from None


def reallocation_refusal(env, invoice_ids=()):
    return PostingRefused(
        env._('This payment carries the withholding of the bills it was registered against: cancel it and register it again against the bills.'),
        REALLOCATION, 'payment_ids', details=refusal_details(invoice_ids),
    )


def advance_refusal(company):
    return PostingRefused(
        company.env._('Register the vendor bill first: an advance to a non-resident vendor cannot carry its withholding.'),
        BILL_FIRST, 'partner_id', details=refusal_details(),
    )


def default_outstanding_account(company, payment_type):
    """The outstanding account a payment of ``company`` posts to when its payment method line names none: the one of the
    chart of its root company, else its transfer account (stock ``account.payment._get_outstanding_account``). Read
    from the chart's references, so every caller gets the same answer."""
    xmlid = company.env['account.chart.template'].company_xmlid(DEFAULT_OUTSTANDING[payment_type], company.root_id)
    return company.env.ref(xmlid, raise_if_not_found=False) or company.transfer_account_id


def default_outstanding_accounts(company):
    """The default outstanding accounts (``default_outstanding_account``) of both directions."""
    accounts = company.env['account.account']
    for payment_type in DEFAULT_OUTSTANDING:
        accounts |= default_outstanding_account(company, payment_type)
    return accounts


def liquidity_accounts(company):
    """The accounts money leaves ``company`` by: the account, the suspense account and the inbound and outbound
    outstanding payment accounts of every bank and cash journal of the company and of its ancestors, and the default
    outstanding accounts (``default_outstanding_accounts``); the account types in ``LIQUIDITY`` count wherever they
    sit."""
    journals = company.env['account.journal'].with_context(active_test=False).search([
        ('company_id', 'in', ancestor_company_ids(company)), ('type', 'in', ('bank', 'cash')),
    ])
    return (journals.default_account_id | journals.suspense_account_id
            | journals.inbound_payment_method_line_ids.payment_account_id
            | journals.outbound_payment_method_line_ids.payment_account_id
            | default_outstanding_accounts(company))


def _party_totals(lines, sign, keep):
    """``{commercial party: amount}`` of the ``lines`` that name a party and ``keep`` accepts, debits for ``sign`` 1 and
    credits (as positive amounts) for ``sign`` -1."""
    totals = defaultdict(float)
    for line in lines:
        if line.partner_id and line.balance * sign > 0 and keep(line):
            totals[line.partner_id.commercial_partner_id] += line.balance * sign
    return totals


def _unnetted(company, lines, money, payables_only=False):
    """The non-resident parties ``lines`` pay without a bill: those whose debits on accounts that are not ``money`` (only
    on payables with ``payables_only``) exceed their own credits on accounts that are not money."""
    debits = _party_totals(lines, 1, lambda line: (
        not _on_money(line, money) and is_non_resident(line.partner_id)
        and (not payables_only or line.account_id.account_type == 'liability_payable')
    ))
    credits = _party_totals(lines, -1, lambda line: not _on_money(line, money))
    currency = company.currency_id
    return [party for party, debit in debits.items() if currency.compare_amounts(debit, credits[party]) > 0]


def _unnetted_parties(move):
    """The non-resident parties ``move`` pays without a bill (``_unnetted``): when the entry credits a money account the
    party's debits on every account that is not money count, else only those on payables."""
    company, lines = move.company_id, move.line_ids
    money = liquidity_accounts(company)
    pays_out = any(line.balance < 0 and _on_money(line, money) for line in lines)
    return _unnetted(company, lines, money, payables_only=not pays_out)


def check_manual_payment_entry(move):
    """Refuse posting ``move`` when it is a journal entry typed by hand (posting kind ``entry``) that pays a non-resident
    vendor of a company enforcing withholding, or hides whom it pays (owner decision ``bill_first``).

    Money out is judged per party. When the entry credits a bank or cash account, an outstanding payments or suspense
    account of their journals (``liquidity_accounts``) or a credit card, every debit that names a non-resident party on
    an account that is not money (a payable, a receivable, an expense, a prepayment) must be covered by that party's own
    credits on accounts that are not money: a netting or a reclassification. A credit on a money account, with no party
    or with another party is no cover. When the entry credits no money account only the debits on payables are judged,
    the same way. A debit on a payable that names no party is refused too: nobody can tell whom it pays. An entry that
    names no party and touches no payable cannot be traced and posts. Every other kind (payment, bank statement line,
    rate difference, cash basis, revaluation, closing, asset, payroll) posts as before; a reversal is judged by its kind
    like any entry, so the reversal of a manual payment is a payment."""
    if (move.move_type != 'entry' or move._liwan_posting_kind().name != 'entry'
            or mode_for(move.company_id) != 'enforce'):
        return
    if move.line_ids.filtered(lambda line: line.account_id.account_type == 'liability_payable' and line.balance > 0 and not line.partner_id):
        raise unnamed_vendor_refusal(move.company_id)
    parties = _unnetted_parties(move)
    if parties:
        raise manual_entry_refusal(move.company_id, move.env['res.partner'].concat(*parties))


def unnamed_vendor_refusal(company):
    return PostingRefused(
        company.env._('Name the vendor on the line: a debit on a payable that names no vendor cannot be checked for withholding.'),
        BILL_FIRST, 'partner_id', details=refusal_details(),
    )


def manual_entry_refusal(company, partners):
    """The refusal of a journal entry naming the non-resident ``partners`` the caller can read and the ways out."""
    message = company.env._(
        'A journal entry cannot pay a non-resident vendor: register the vendor bill and pay it, so its withholding is checked. '
        'For a netting or a reclassification, set the vendor on the counter line; for a customer refund, use a payment.',
    )
    return _vendors_refusal(company, message, partners, 'partner_id')


def _vendors_refusal(company, message, partners, field):
    """``withholding_bill_first`` with ``message``, naming the non-resident ``partners`` the caller can read (and listing
    them in ``details``)."""
    env = company.env
    readable = partners._filtered_access('read')
    if readable:
        message += ' ' + env._('Vendors: %(vendors)s.', vendors=', '.join(readable.mapped('display_name')))
    return PostingRefused(message, BILL_FIRST, field, details=refusal_details(partner_ids=readable.ids))


class Booking(NamedTuple):
    """A line a bank reconciliation books besides the items it matches (a line of a rule, or the leftover booked on an
    account), signed like a journal item in the company currency."""
    account_id: object
    partner_id: object
    balance: float


def _company_facts(company, known):
    """``(enforced, money accounts)`` of ``company``, read once per ``known`` (a dict one request keeps, or None)."""
    if known is None:
        known = {}
    if company.id not in known:
        enforced = mode_for(company) == 'enforce'
        known[company.id] = (enforced, liquidity_accounts(company) if enforced else None)
    return known[company.id]


def unbilled_bank_payees(statement_line, bookings, known=None):
    """The non-resident parties the outgoing ``statement_line`` pays without a bill through ``bookings``, when its
    company enforces withholding: the money leaves the bank, so the party's debits on every account that is not money
    count, as for an entry typed by hand (``_unnetted``), each naming the rule line's partner, else the statement line's,
    and not netted by that party's own credits among ``bookings``. Money coming in, a transfer to a money account
    (``liquidity_accounts``) and a booking that names no party or a resident one pay nobody. ``known`` keeps the
    company's setting and money accounts for one request (``_company_facts``)."""
    company = statement_line.company_id
    if statement_line.amount >= 0 or not any(is_non_resident(booking.partner_id) for booking in bookings):
        return []
    enforced, money = _company_facts(company, known)
    return _unnetted(company, bookings, money) if enforced else []


def bank_booking_refusal(company, parties, field):
    """``withholding_bill_first`` on ``field`` for bookings of a bank line that pay the non-resident ``parties`` without a
    bill. A bank charge is told apart from a payment by the party it names only: one booked on a bank line that names a
    non-resident party, by a rule line that names none, names that party too; the message says how to book it."""
    message = company.env._(
        'A bank line cannot pay a non-resident vendor without a bill: register the vendor bill and match the bank line '
        'with its payment, so its withholding is checked. For a bank charge, book it with no vendor: remove the vendor '
        'from the rule line, and enter the bank line without one.',
    )
    return _vendors_refusal(company, message, company.env['res.partner'].concat(*parties), field)


def check_bank_booking(statement_line, bookings, field):
    """Refuse ``bookings`` of an outgoing ``statement_line`` that pay a non-resident vendor without a bill
    (``unbilled_bank_payees``, owner decision ``bill_first``, ``bank_booking_refusal``)."""
    parties = unbilled_bank_payees(statement_line, bookings)
    if parties:
        raise bank_booking_refusal(statement_line.company_id, parties, field)


def open_customer_credit(payment):
    """What the company owes back to the commercial party of the refund ``payment`` on its receivable, in the payment
    currency, the only source a refund to a flagged party can be traced to: the net of every open receivable item
    (invoices, credit notes, unallocated receipts and earlier refunds), less the other refunds not yet booked (drafts),
    never below zero."""
    env, company, currency = payment.env, payment.company_id, payment.currency_id
    party = payment.partner_id.commercial_partner_id
    lines = env['account.move.line'].search([
        ('company_id', '=', company.id), ('partner_id', 'child_of', party.id),
        ('account_id.account_type', '=', 'asset_receivable'), ('parent_state', '=', 'posted'),
        ('reconciled', '=', False), ('currency_id', '=', currency.id),
    ])
    pending = env['account.payment'].search([
        ('company_id', '=', company.id), ('partner_id', 'child_of', party.id), ('id', 'not in', payment.ids),
        ('payment_type', '=', 'outbound'), ('partner_type', '=', 'customer'), ('currency_id', '=', currency.id),
        ('move_id', '=', False), ('state', 'not in', ('canceled', 'rejected')),
    ])
    return max(0.0, -sum(lines.mapped('amount_residual_currency')) - sum(pending.mapped('amount')))


def _refund_checked(payment):
    """Whether ``payment`` is an outgoing payment to a non-resident party that ``enforce`` checks: ``None`` when not, else
    whether it is a refund to a customer (checked against the open credit) rather than an advance.

    Decided by the commercial partner and the money direction, never by the payment's ``partner_type`` label. A payment
    registered against bills (immediately or through a staged intent) and a transfer leg are settlements, not advances."""
    if (payment.payment_type != 'outbound' or payment.paired_internal_transfer_payment_id or payment.liwan_intent_ids
            or payment.id in payment.env.cr.precommit.data.get(REGISTERED, ()) or not is_non_resident(payment.partner_id)
            or mode_for(payment.company_id) != 'enforce'):
        return None
    return payment.partner_type == 'customer'


def _exceeds_credit(payment):
    return payment.currency_id.compare_amounts(payment.amount, open_customer_credit(payment)) > 0


def advance_blocked(payment):
    """Whether ``payment`` is an outgoing payment to a non-resident party that ``enforce`` refuses: an advance, or a
    refund to a non-resident customer beyond that customer's open credit."""
    refund = _refund_checked(payment)
    return refund is not None and (not refund or _exceeds_credit(payment))


def _refund_fence(payment):
    """Serialize the refunds of one company: lock its own finance settings row and write its fence (A1's order, settings
    before documents). A lock alone leaves an earlier snapshot standing: a refund that read before another one
    committed would still see no trace of it. The write makes that later transaction fail at the lock with a
    serialization error, and Odoo runs it again on fresh data; one that reaches the lock while it is held is refused
    as busy."""
    row = payment.env['liwan.finance.settings']._liwan_policy_chain(payment.company_id)[0]
    _lock_rows(row)
    row._liwan_touch_approval_fence()
    row.flush_recordset(['approval_fence'])


def check_advance_payment(payment):
    """Refuse an outgoing payment ``advance_blocked`` names (owner decision ``bill_first``).

    A refund is checked behind its company's fence (``_refund_fence``) and with its commercial party locked, so two
    refunds of one open credit are never both let through: the second is refused as busy, or retried and then refused
    with what the first left open."""
    for record in payment:
        refund = _refund_checked(record)
        if refund is None:
            continue
        if refund:
            _refund_fence(record)
            _lock_rows(record.partner_id.commercial_partner_id)
            if not _exceeds_credit(record):
                continue
        raise advance_refusal(record.company_id)
