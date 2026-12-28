# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The one place that decides whether a finance document may post and how a refusal reaches the API.

Odoo never refuses a posting in a closed period: it silently moves the accounting date. The gate
(``account.move._liwan_require_postable``) refuses it instead, for every origin of a posted entry, so no route, cron or
OCA flow can post into a locked period. A route asks the same questions up front (``require_open_period``) to answer
with the field the caller wrote; ``refusal`` turns what the gate or Odoo refused into the stable 422.
"""
from dataclasses import dataclass
from datetime import date

from odoo import fields
from odoo.exceptions import AccessError, MissingError, UserError

from odoo.addons.liwan_api.controllers.common import ApiError

# A branch document recorded in a journal of the parent company, which the branch's own staff cannot read or change.
PARENT_JOURNAL = 'parent_journal'
# Why a journal that has a certificate is not linked: ``details.reason`` of ``zatca_not_onboarded``.
TEST_LINK_REASON = 'test_link'


@dataclass(frozen=True)
class PostingKind:
    """What originates a posted entry. A ``system`` kind is posted by Odoo itself (rate differences, cash basis, online
    payments) and keeps Odoo's behaviour in a closed period: refusing it would block the user action that caused it."""

    name: str
    system: bool = False
    policy: str | None = None
    family: str | None = None
    adapter: object = None

    @property
    def target(self):
        return 'account.payment' if self.family == 'payments' else 'account.move'


class PostingRefused(UserError):
    """The gate refused a posting. A UserError, so Odoo's crons and OCA's loops catch it like any other refusal."""

    def __init__(self, message, code, field=None, details=None):
        super().__init__(message)
        self.code = code
        self.field = field
        self.details = details


def is_period_locked(day, journal=None, has_tax=False, *, company):
    """True when ``company`` (one or several, each owning its own lock dates) locks ``day`` for ``journal``."""
    return bool(day) and any(owner._get_violated_lock_dates(day, has_tax, journal) for owner in company)


def accounting_date(move):
    """The day a lock date judges ``move`` on: its date once posted (Odoo locks on it, and a vendor bill's can be
    later than its invoice date), else for a draft purchase document in ``first_open_period`` mode the first open date
    Odoo moves it to, else its invoice date, else today for a sale document without one (Odoo dates it then), else its
    date."""
    if move.state == 'posted':
        return move.date
    if (
        move.is_purchase_document(include_receipts=True)
        and move.env['liwan.finance.settings']._liwan_choice('locked_bill_date', move.company_id) == 'first_open_period'
    ):
        source = move.invoice_date or move.date
        if source:
            return move._get_accounting_date(source, move._affect_tax_report())
    if move.invoice_date:
        return move.invoice_date
    if move.is_sale_document(include_receipts=True):
        return fields.Date.context_today(move)
    return move.date


def locked_through(company, journal):
    """The last day a lock date of ``company`` covers for ``journal`` whatever the user's exceptions, else ``None``."""
    day = company._get_user_fiscal_lock_date(journal, ignore_exceptions=True)
    return day if day != date.min else None


def period_locked(field=None, details=None):
    return ApiError(422, 'period_locked', 'the accounting period is locked for this date', field=field, details=details)


def require_open_period(day, journal=None, *, has_tax=False, company, field='date', details=None):
    """422 ``period_locked`` on ``field`` (with ``details``) when a lock date covers ``day``, before Odoo moves the date instead."""
    if is_period_locked(day, journal, has_tax, company=company):
        raise period_locked(field=field, details=details)


def require_balanced(lines, company):
    """The debits equal the credits in the company currency, else 422 ``unbalanced`` before Odoo is called."""
    currency = company.currency_id
    debit = sum(line['debit'] for line in lines)
    credit = sum(line['credit'] for line in lines)
    if currency.compare_amounts(debit, credit):
        raise ApiError(
            422, 'unbalanced', 'the total debit must equal the total credit', field='lines',
            details={'debit': currency.round(debit) + 0.0, 'credit': currency.round(credit) + 0.0},
        )


def zatca_blocks_posting(move):
    """True when the sales journal of a Saudi sale document sends it to ZATCA and is not linked to it.

    A journal without the format, or whose format does not cover the move (an establishment not registered for VAT),
    owes ZATCA nothing, so another refusal of the post keeps its own code. Odoo lists every configuration problem in
    one refusal, so other errors may sit next to the onboarding one; the caller keeps the whole text in
    ``details.detail``.
    """
    return (
        move.is_sale_document() and move.country_code == 'SA'
        and move._liwan_sends_zatca()
        and not move.journal_id._liwan_zatca_linked()
    )


def zatca_not_onboarded(journal, detail=None):
    """The 422 of a sales journal that is not linked to ZATCA. ``details.reason`` is ``test_link`` when it is linked to a test
    environment only."""
    details = {'detail': detail} if detail else {}
    if journal._liwan_zatca_test_link():
        details['reason'] = TEST_LINK_REASON
    return ApiError(422, 'zatca_not_onboarded', 'the sales journal is not ZATCA-onboarded', details=details or None)


def refusal(error, *, day=None, journal=None, has_tax=False, move=None, company=None):
    """The ApiError for an Odoo UserError/ValidationError.

    The gate's own refusal keeps its code, its field and its details (only the text of a refusal without details goes
    to ``details.detail``: the message already carries it), so a route answers a refusal exactly as its contract and
    its preview describe it. Else ``period_locked`` when a lock date covers ``day`` for
    ``journal`` (``company`` is then required), ``zatca_not_onboarded`` when ``move`` cannot post because its sales
    journal is not linked to ZATCA (other errors may be listed in ``details.detail``), else ``invalid``.
    The original Odoo text is kept in ``details.detail``.
    """
    detail = {'detail': str(error)}
    if isinstance(error, PostingRefused):
        return ApiError(422, error.code, str(error), field=error.field, details=error.details or detail)
    if is_period_locked(day, journal, has_tax, company=company):
        return period_locked(details=detail)
    if move and zatca_blocks_posting(move):
        return zatca_not_onboarded(move.journal_id, str(error))
    return ApiError(422, 'invalid', str(error))


def attempt(action, **context):
    """Run an ORM state change and turn Odoo's refusal into the stable 422 of ``refusal``."""
    try:
        return action()
    except (AccessError, MissingError):
        raise
    except UserError as error:
        raise refusal(error, **context) from None
