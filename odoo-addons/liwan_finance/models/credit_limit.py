# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Customer credit limit verdict, numeric validation, company-pinned CE helpers and invoice warning collector."""
import math
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Literal, NamedTuple

from odoo import fields
from odoo.exceptions import MissingError

from .approval_control import lock
from .res_partner import FINANCE_PARTNER_MARKER
from odoo.addons.liwan_api.controllers.common import ApiError, parse_number
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_core.models.protected_write import marked

CREDIT_LIMIT_MODES = (
    ('off', 'Off'),
    ('warn', 'Warn'),
    ('block', 'Block'),
)
CREDIT_LIMIT_MODE_VALUES = ('off', 'warn', 'block')
CREDIT_LIMIT_MAX = 999_999_999_999.99
CREDIT_LIMIT_WARNING = 'credit_limit_exceeded'
CREDIT_LIMIT_KEYS = ('credit_limit_mode', 'account_default_credit_limit')
CREDIT_OPEN_CHEQUES = (
    ('count', 'Count open cheques'),
    ('ignore', 'Ignore open cheques'),
)


class _InvoiceWarningCollector(NamedTuple):
    cursor: object
    action: str
    invoice_id: int
    warnings: list


_INVOICE_WARNINGS = ContextVar('liwan_finance_invoice_credit_warnings', default=None)


def default_credit_limit(env, company):
    """CE company-dependent fallback credit limit for ``company``, never the session's working company."""
    company.ensure_one()
    partner = env['res.partner'].with_company(company).with_context(allowed_company_ids=[company.id])
    amount = partner._fields['credit_limit'].get_company_dependent_fallback(partner) or 0.0
    return company.currency_id.round(amount) + 0.0


def open_cheque_exposure(partner, company):
    """Company-currency amount of ``partner``'s uncollected incoming cheques that count toward its credit exposure.

    Zero while ``credit_open_cheques`` of ``company`` is ``ignore``; a cheque of a company whose cheques section is off
    counts nothing (judged per cheque). Run it on the elevated environment of ``credit_verdict`` (``_scoped_elevated``):
    it adds no elevation of its own.
    """
    if partner.env['liwan.finance.settings']._liwan_choice('credit_open_cheques', company) != 'count':
        return 0.0
    return partner.env['account.payment']._liwan_open_cheque_amount(partner, company)


def partner_open_cheque_amount(partner, company):
    """``open_cheque_exposure`` of a checked commercial party, for the partner credit page and the API.

    Zero when no check applies to it: the company mode is off or the party has no ceiling (exempt, zero limit).
    """
    elevated_company = _scoped_elevated(company)
    elevated_partner = elevated_company.env['res.partner'].browse(partner.id)
    row = elevated_company.env['liwan.finance.settings']._liwan_row(elevated_company)
    if credit_limit_mode_for(elevated_company, row) == 'off' or not elevated_partner.credit_limit:
        return 0.0
    return open_cheque_exposure(elevated_partner, elevated_company)


def credit_limit_mode_for(company, settings_row):
    """Project CE ``account_use_credit_limit`` and local ``credit_limit_block`` to ``off | warn | block``."""
    if not company.account_use_credit_limit:
        return 'off'
    return 'block' if (settings_row and settings_row.credit_limit_block) else 'warn'


def validate_credit_limit_amount(value, field, currency):
    """Validate finite non-negative amount within ``CREDIT_LIMIT_MAX`` and exact company currency precision."""
    amount = parse_number(value, field, maximum=CREDIT_LIMIT_MAX)
    rounded = currency.round(amount) + 0.0
    if not math.isclose(amount, rounded, rel_tol=0.0, abs_tol=1e-9):
        raise ApiError(422, 'invalid', f'{field} exceeds currency precision', field=field)
    return rounded


def _scoped_elevated(record):
    """Single documented R7 elevation for credit-limit evaluation on an already-authorized singleton."""
    record.ensure_one()
    clean_ctx = {}
    if isinstance(record.env.context.get('tz'), str):
        clean_ctx['tz'] = record.env.context['tz']
    # Documented R7 site: project local credit setting and CE group-protected res.partner credit fields.
    elevated = record.sudo()
    company = elevated if elevated._name == 'res.company' else elevated.company_id
    return elevated.with_env(elevated.env(context=clean_ctx)).with_company(company)


def _check_foreign_rate(checked_order, *, require_rate_row):
    """Refuse missing or invalid foreign exchange rates instead of falling back to 1:1."""
    company = checked_order.company_id
    if checked_order.currency_id == company.currency_id:
        return
    rate = checked_order.currency_rate
    invalid_rate = not rate or not math.isfinite(rate) or rate <= 0
    missing_row = False
    if require_rate_row and not invalid_rate:
        missing_row = not checked_order.env['res.currency.rate'].search([
            ('currency_id', '=', checked_order.currency_id.id),
            ('company_id', 'in', (False, company.root_id.id)),
            ('rate', '>', 0),
        ], limit=1)
    if invalid_rate or missing_row:
        code = 'missing_exchange_rate'
        raise LiwanAccessRule(code, checked_order.env._('No exchange rate is available.'), status=422)


def _unbilled_amount(order):
    """The company-currency amount ``order`` adds to its customer's ``credit_to_invoice`` (zero when no line is left to invoice)."""
    company = order.company_id
    if not any(line.untaxed_amount_to_invoice > 0 for line in order.order_line):
        return 0.0
    return order.currency_id._convert(order.amount_to_invoice, company.currency_id, company, fields.Date.context_today(order))


def _order_share(order, move):
    """The signed part of ``move`` (an invoice or a credit note) that bills ``order``, 1.0 when it bills no other order.

    A credit note without sale lines of its own takes the share of the invoice it reverses.
    """
    source = move if move.invoice_line_ids.sale_line_ids else move.reversed_entry_id
    lines = source.invoice_line_ids
    if lines.sale_line_ids.order_id == order:
        return 1.0
    if source.currency_id.is_zero(source.amount_total):
        return 0.0
    own = lines.filtered(lambda line: order in line.sale_line_ids.order_id)
    return sum(own.mapped('price_total')) / source.amount_total


def _invoiced_residual(order, partner):
    """What the posted invoices of ``order`` and their credit notes add to ``partner``'s ``credit``.

    The open items are those stock's ``credit`` sums: the company tree, at their booked company amounts.
    """
    company = order.company_id
    moves = order.invoice_ids | order.invoice_ids.reversal_move_ids
    items = order.env['account.move.line'].search([
        ('move_id', 'in', moves.ids),
        ('parent_state', '=', 'posted'),
        ('company_id', 'child_of', company.root_id.id),
        ('partner_id', '=', partner.id),
        ('account_id.account_type', '=', 'asset_receivable'),
        ('reconciled', '=', False),
    ])
    return sum(
        company.currency_id.round(sum(lines.mapped('amount_residual')) * _order_share(order, move))
        for move, lines in items.grouped('move_id').items()
    )


def _exposure_without_order(order, partner):
    """Whether ``partner``'s exposure, leaving out what the confirmed ``order`` itself still owes, is above the limit."""
    order.invalidate_recordset(['amount_to_invoice', 'invoice_ids'])
    own = _invoiced_residual(order, partner)
    if order.partner_invoice_id.commercial_partner_id == partner:
        own += _unbilled_amount(order)
    # Stock compares raw floats. Every figure is rounded already, so half a unit of the currency only absorbs float noise.
    noise = order.company_id.currency_id.rounding / 2
    return bool(order.env['account.move']._build_credit_warning_message(order, current_amount=0.0, exclude_amount=own + noise))


def _evaluate_checked(checked, *, operation) -> Literal['allow', 'warn', 'block']:
    company = checked.company_id
    row = checked.env['liwan.finance.settings']._liwan_row(company)
    mode = credit_limit_mode_for(company, row)
    if mode == 'off':
        return 'allow'
    if operation == 'deliver' and (mode != 'block' or checked.state != 'sale'):
        return 'allow'
    if operation == 'confirm':
        _check_foreign_rate(checked, require_rate_row=(mode == 'block'))
    checked.env.flush_all()
    partner = checked.partner_id.commercial_partner_id
    if not partner:
        return 'allow'
    partner.invalidate_recordset(['credit', 'credit_to_invoice', 'credit_limit', 'use_partner_credit_limit'])
    if operation == 'deliver':
        return 'block' if _exposure_without_order(checked, partner) else 'allow'
    checked.invalidate_recordset(['partner_credit_warning'])
    if operation == 'confirm':
        checked.invalidate_recordset(['amount_total', 'currency_rate'])
    else:
        checked.invalidate_recordset(['tax_totals'])
    if not bool(checked.partner_credit_warning):
        return 'allow'
    if operation == 'confirm' and mode == 'block':
        return 'block'
    return 'warn'


def credit_verdict(document, *, operation: Literal['confirm', 'post', 'deliver']) -> Literal['allow', 'warn', 'block']:
    """The only credit-limit decision. Returns ``'allow'``, ``'warn'`` or ``'block'`` and leaks nothing else.

    ``deliver`` judges a confirmed order before its delivery leaves: ``block`` only in block mode, when the customer's
    exposure leaving out this order's own debt, billed or not, is already above the limit; ``allow`` otherwise.
    """
    if operation not in ('confirm', 'post', 'deliver'):
        raise ValueError(f'Unsupported credit check operation: {operation!r}')
    expected_model = 'account.move' if operation == 'post' else 'sale.order'
    if document._name != expected_model:
        raise ValueError(f'Operation {operation!r} requires {expected_model}, got {document._name}')
    document.ensure_one()
    if not document.exists():
        msg = 'Document must exist before credit_verdict'
        raise ValueError(msg)
    if operation == 'post' and (document.state != 'draft' or document.move_type != 'out_invoice'):
        return 'allow'
    if operation == 'confirm' and document.state not in ('draft', 'sent'):
        return 'allow'
    checked = _scoped_elevated(document)
    return _evaluate_checked(checked, operation=operation)


def confirmation_blocked(order):
    """Whether confirming ``order`` would be refused now: over the limit in block mode, or judged by a missing exchange rate.
    It takes no lock, so it only decides what is offered; the confirmation judges again."""
    try:
        return credit_verdict(order, operation='confirm') == 'block'
    except LiwanAccessRule:
        return True


def is_credit_limit_blocking(company):
    """Whether ``company`` currently enforces ``block`` mode for sales-order confirmation."""
    checked_company = _scoped_elevated(company)
    row = checked_company.env['liwan.finance.settings']._liwan_row(checked_company)
    return credit_limit_mode_for(checked_company, row) == 'block'


def _touch_credit_fence(row):
    row._liwan_touch_approval_fence()
    row.flush_recordset(['approval_fence'])


def _serialize_credit_check(checked, row):
    """Lock the settings row, commercial party, order and lines of a block-mode admission; return the mode re-read after."""
    company = checked.company_id
    checked.env.flush_all()
    lock(row)
    company.invalidate_recordset(['account_use_credit_limit'])
    row.invalidate_recordset(['credit_limit_block'])
    partner = checked.partner_id.commercial_partner_id
    lock(partner)
    lock(checked)
    checked.invalidate_recordset()
    lines = checked.order_line
    lock(lines)
    lines.invalidate_recordset()
    partner.invalidate_recordset(['credit', 'credit_to_invoice', 'credit_limit', 'use_partner_credit_limit'])
    return credit_limit_mode_for(company, row)


def prepare_confirm_credit_check(order):
    """Serialize block-mode SO confirmation on local settings, partner and order, then call ``credit_verdict``.

    Returns ``(verdict, touch_fence)`` where ``touch_fence`` is ``None`` or a zero-argument callable that bumps
    the local transactional fence after ``super().action_confirm()`` succeeds in block mode.
    """
    order.ensure_one()
    if order.state not in ('draft', 'sent'):
        return 'allow', None
    checked = _scoped_elevated(order)
    company = checked.company_id
    row = checked.env['liwan.finance.settings']._liwan_row(company)
    mode = credit_limit_mode_for(company, row)
    if mode == 'off':
        return 'allow', None
    if mode == 'block':
        mode = _serialize_credit_check(checked, row)
        if mode == 'off' or checked.state not in ('draft', 'sent'):
            return 'allow', None
    verdict = credit_verdict(order, operation='confirm')
    if mode == 'block' and verdict == 'allow' and row:
        return verdict, lambda: _touch_credit_fence(row)
    return verdict, None


def prepare_deliver_credit_check(order):
    """Serialize the block-mode delivery of a confirmed order like its confirmation, then return ``credit_verdict``.

    An allowed delivery bumps the local transactional fence at once: the goods leave later in the same transaction.
    """
    checked = _scoped_elevated(order)
    row = checked.env['liwan.finance.settings']._liwan_row(checked.company_id)
    if credit_limit_mode_for(checked.company_id, row) != 'block' or checked.state != 'sale':
        return 'allow'
    if _serialize_credit_check(checked, row) != 'block' or checked.state != 'sale':
        return 'allow'
    verdict = credit_verdict(order, operation='deliver')
    if verdict == 'allow':
        _touch_credit_fence(row)
    return verdict


@contextmanager
def collect_invoice_post_warnings(invoice):
    """Collect action-only credit warnings for one exact ``out_invoice`` staff post on this cursor."""
    warnings = []
    if invoice.move_type != 'out_invoice':
        yield warnings
        return
    token = _INVOICE_WARNINGS.set(_InvoiceWarningCollector(invoice.env.cr, 'post', invoice.id, warnings))
    try:
        yield warnings
    finally:
        _INVOICE_WARNINGS.reset(token)


def evaluate_collected_invoice_post(move):
    """Evaluate ``credit_verdict`` once for the collected draft ``out_invoice`` immediately before posting."""
    collector = _INVOICE_WARNINGS.get()
    if (
        not collector
        or collector.cursor is not move.env.cr
        or collector.action != 'post'
        or move.id != collector.invoice_id
        or move.move_type != 'out_invoice'
        or move.state != 'draft'
    ):
        return False
    return credit_verdict(move, operation='post') == 'warn'


def commit_collected_invoice_post_warning(move):
    """Surface the warning only after ``move`` actually posted."""
    collector = _INVOICE_WARNINGS.get()
    if (
        collector
        and collector.cursor is move.env.cr
        and collector.action == 'post'
        and move.id == collector.invoice_id
        and CREDIT_LIMIT_WARNING not in collector.warnings
    ):
        collector.warnings.append(CREDIT_LIMIT_WARNING)


def find_credit_limit_partner(env, partner_id):
    """Active shared or exact-company commercial Finance party, excluding protected user/company identities."""
    company = env.company
    partner = env['res.partner'].with_company(company).with_context(
        allowed_company_ids=[company.id], active_test=True,
    ).search([
        ('id', '=', partner_id),
        ('active', '=', True),
        ('liwan_party', '=', True),
        '|', ('company_id', '=', False), ('company_id', '=', company.id),
    ], limit=1)
    if (
        not partner
        or partner.commercial_partner_id != partner
        or partner._liwan_has_account()
        or env['res.company']._liwan_has_company_partner(partner.ids)
    ):
        raise MissingError(env._('res.partner %(id)s does not exist', id=partner_id))
    return partner


def _limit_state_label(use_custom, amount, currency):
    if not use_custom:
        return 'default'
    return 'exempt' if currency.is_zero(amount) else 'custom'


def apply_partner_credit_limit(env, partner_id, parsed):
    """Lock settings then commercial party, verify expected state, apply CE override or reset and audit."""
    company = env.company
    currency = company.currency_id
    with env.cr.savepoint():
        settings_row = env['liwan.finance.settings']._liwan_current()
        lock(settings_row)
        partner = find_credit_limit_partner(env, partner_id)
        lock(partner)
        settings_row.invalidate_recordset()
        partner.invalidate_recordset(['credit_limit', 'use_partner_credit_limit'])
        current_default = default_credit_limit(env, company)
        current_limit = currency.round(partner.credit_limit) + 0.0
        current_custom = bool(partner.use_partner_credit_limit)
        if (
            currency.compare_amounts(current_limit, parsed['expected_credit_limit']) != 0
            or currency.compare_amounts(current_default, parsed['expected_default_credit_limit']) != 0
        ):
            code = 'conflict'
            raise LiwanAccessRule(code, env._('The credit limit changed since it was read. Refresh and retry.'), status=409)
        use_custom = parsed['use_partner_credit_limit']
        if use_custom:
            target_limit = parsed['credit_limit']
            if currency.compare_amounts(target_limit, current_default) == 0:
                raise ApiError(
                    422, 'invalid',
                    'credit_limit must differ from account_default_credit_limit; reset to default instead',
                    field='credit_limit',
                )
            if current_custom and currency.compare_amounts(current_limit, target_limit) == 0:
                return partner
            with marked(env, {FINANCE_PARTNER_MARKER: partner.ids}):
                partner.write({'credit_limit': target_limit})
        else:
            if not current_custom:
                return partner
            with marked(env, {FINANCE_PARTNER_MARKER: partner.ids}):
                partner.write({'use_partner_credit_limit': False})
        partner.invalidate_recordset(['credit_limit', 'use_partner_credit_limit'])
        before_state = _limit_state_label(current_custom, current_limit, currency)
        after_state = _limit_state_label(bool(partner.use_partner_credit_limit), partner.credit_limit, currency)
        env['liwan.finance.audit.event']._liwan_log(
            'partner_changed', partner,
            fields_written=('credit_limit', 'use_partner_credit_limit'),
            outcome=f'credit_limit: {before_state}>{after_state}',
            company=company,
        )
        return partner
