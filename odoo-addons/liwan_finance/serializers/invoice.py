# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.http import request

from .analytic import distribution_shares, parse_distribution
from .approval import dump_approval
from .common import dump_day, dump_number, dump_ref
from .parsing import (
    parse_day,
    parse_id,
    parse_id_list,
    parse_number,
    parse_text,
    reject_unknown,
    require_keys,
)
from .recurring import dump_schedule
from .withholding import dump_line_taxes, tax_kinds
from .zatca import dump_zatca_submission, zatca_document
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_api.serializers.common import iso
from odoo.addons.liwan_customers.models.access_service import CUSTOMERS_READ
from odoo.addons.liwan_finance.models.purchase_tax import PURCHASE_NATURES

WRITABLE_MOVE_TYPES = ('out_invoice', 'in_invoice', 'out_refund', 'in_refund')
LINE_FIELDS = frozenset({'name', 'quantity', 'price_unit', 'discount', 'tax_ids', 'account_id', 'analytic_distribution', 'asset_profile_id', 'product_id', 'purchase_nature'})
PREVIEW_LINE_FIELDS = frozenset({'name', 'quantity', 'price_unit', 'discount', 'tax_ids', 'account_id', 'product_id', 'purchase_nature'})
EDITABLE_FIELDS = frozenset({'partner_id', 'invoice_date', 'invoice_date_due', 'payment_term_id', 'currency', 'ref', 'lines'})
# The journal is chosen when the document is created; moving a draft to another journal would renumber it.
CREATE_FIELDS = EDITABLE_FIELDS | {'move_type', 'journal_id'}
PREVIEW_FIELDS = frozenset({'invoice_id', 'move_type', 'partner_id', 'journal_id', 'invoice_date', 'currency', 'lines'})


def dump_invoice(move, *, detail=False, journals=None):
    """``journals`` are the readable journals of the page, resolved once by a list; a parent journal the caller cannot read is null."""
    journals = move.journal_id._liwan_readable() if journals is None else journals
    return {
        'approval': dump_approval(move, detail=detail),
        'schedule': dump_schedule(move),
        'id': move.id,
        'name': dump_number(move.name),
        'move_type': move.move_type,
        'state': move.state,
        'payment_state': move.payment_state,
        'partner': dump_ref(move.partner_id),
        'journal': dump_ref(move.journal_id & journals),
        'date': dump_day(move.date),
        'invoice_date': dump_day(move.invoice_date),
        'invoice_date_due': dump_day(move.invoice_date_due),
        'payment_term': dump_ref(move.invoice_payment_term_id),
        'currency': move.currency_id.name,
        'amount_untaxed': move.amount_untaxed,
        'amount_tax': move.amount_tax,
        'amount_total': move.amount_total,
        'amount_residual': move.amount_residual,
        # The ZATCA environment the document was created in; a sandbox or simulation one is a test document.
        'zatca_environment': zatca_document(move).liwan_zatca_environment or None,
    }


def _can_read_assets(line):
    """Whether the caller reads fixed assets: only then do the asset profile and the asset of a bill line show."""
    return line.env['liwan.access.service']._liwan_has_capability(
        line.env.user, 'finance.assets.read', company=line.company_id,
    )


def dump_product(variant):
    """The product service's product a line names, as a ref; None for no product and for a product stock made."""
    product = variant.product_tmpl_id
    return dump_ref(product) if product.liwan_product else None


def dump_invoice_line(line, shares, kinds):
    assets = _can_read_assets(line)
    return {
        'id': line.id,
        'name': line.name or '',
        'product': dump_product(line.product_id),
        'account': dump_ref(line.account_id),
        'quantity': line.quantity,
        'price_unit': line.price_unit,
        'discount': line.discount,
        'taxes': dump_line_taxes(line.tax_ids, kinds),
        'price_subtotal': line.price_subtotal,
        'price_total': line.price_total,
        'analytic_distribution': shares[line],
        'asset_profile': dump_ref(line.asset_profile_id) if assets else None,
        'asset': dump_ref(line.asset_id) if assets else None,
        'purchase_nature': line.liwan_purchase_nature or None,
    }


def dump_invoice_zatca(move):
    """The ZATCA e-invoicing facts ``l10n_sa`` computes for a Saudi sale document; None for any other.

    ``qr_code`` is the base64 TLV payload of the printed QR code (seller, VAT number, issue time, total
    and VAT), empty until the document is posted and the company has a VAT number.
    """
    if move.country_code != 'SA' or not move.is_sale_document():
        return None
    return {
        'qr_code': move.l10n_sa_qr_code_str or None,
        'confirmation_datetime': iso(move.l10n_sa_confirmation_datetime),
        'submission': dump_zatca_submission(move),
    }


def _can_read_customer_address(move):
    """Whether the caller sees the address a document was mailed to: whoever mails documents, or reads the customers."""
    access = move.env['liwan.access.service']
    return any(
        access._liwan_has_capability(move.env.user, key, company=move.company_id)
        for key in ('finance.invoices.post', CUSTOMERS_READ)
    )


def dump_invoice_delivery(move):
    """How the mail of the document to its customer stands (``account.move._liwan_mail_delivery``)."""
    delivery = move._liwan_mail_delivery()[move.id]
    return {
        'status': delivery['status'],
        'at': iso(delivery['at']),
        'to': delivery['to'] if _can_read_customer_address(move) else None,
        'with_document': delivery['with_document'],
    }


def dump_invoice_detail(move):
    shares = distribution_shares(move.invoice_line_ids)
    kinds = tax_kinds(move.invoice_line_ids.tax_ids)
    return {
        **dump_invoice(move, detail=True),
        'ref': move.ref or '',
        'fiscal_position': dump_ref(move.fiscal_position_id),
        'debit_origin': dump_ref(move.debit_origin_id),
        'credit_origin': dump_ref(move.reversed_entry_id),
        'zatca': dump_invoice_zatca(move),
        'reminder_email_missing': move._liwan_reminder_email_missing(),
        'delivery': dump_invoice_delivery(move),
        'lines': [dump_invoice_line(line, shares, kinds) for line in move.invoice_line_ids],
        **move.env['liwan.finance.actions']._liwan_invoice_actions(move),
        **move._liwan_detail_extras(),
    }


def dump_invoices(moves):
    journals = moves.journal_id._liwan_readable()
    return [dump_invoice(move, journals=journals) for move in moves]


def _parse_line(raw, index):
    prefix = f'lines[{index}]'
    if not isinstance(raw, dict):
        raise ApiError(422, 'invalid', f'{prefix} must be an object', field=prefix)
    reject_unknown(raw, LINE_FIELDS, prefix=f'{prefix}.')
    # A line with a product takes its label and unit price from it unless they are typed.
    named_product = raw.get('product_id') is not None
    require_keys(raw, () if named_product else ('name', 'price_unit'), prefix=f'{prefix}.')
    line = {
        'quantity': parse_number(raw.get('quantity', 1), f'{prefix}.quantity', minimum=0),
        'discount': parse_number(raw.get('discount', 0), f'{prefix}.discount', minimum=0, maximum=100),
    }
    if 'name' in raw:
        line['name'] = parse_text(raw['name'], f'{prefix}.name', required=True)
    if 'price_unit' in raw:
        line['price_unit'] = parse_number(raw['price_unit'], f'{prefix}.price_unit')
    if named_product:
        line['product_id'] = parse_id(raw['product_id'], f'{prefix}.product_id')
    if 'tax_ids' in raw:
        line['tax_ids'] = parse_id_list(raw['tax_ids'], f'{prefix}.tax_ids')
    if raw.get('account_id') is not None:
        line['account_id'] = parse_id(raw['account_id'], f'{prefix}.account_id')
    if 'analytic_distribution' in raw:
        line['analytic_distribution'] = parse_distribution(raw['analytic_distribution'], f'{prefix}.analytic_distribution')
    if raw.get('asset_profile_id') is not None:
        line['asset_profile_id'] = parse_id(raw['asset_profile_id'], f'{prefix}.asset_profile_id')
    if 'purchase_nature' in raw:
        nature = raw['purchase_nature']
        if nature is not None and nature not in PURCHASE_NATURES:
            raise ApiError(
                422, 'invalid',
                f'{prefix}.purchase_nature must be one of {", ".join(PURCHASE_NATURES)}',
                field=f'{prefix}.purchase_nature',
            )
        line['purchase_nature'] = nature
    return line


def _parse_preview_line(raw, index):
    prefix = f'lines[{index}]'
    if not isinstance(raw, dict):
        raise ApiError(422, 'invalid', f'{prefix} must be an object', field=prefix)
    reject_unknown(raw, PREVIEW_LINE_FIELDS, prefix=f'{prefix}.')
    named_product = raw.get('product_id') is not None
    require_keys(raw, () if named_product else ('price_unit',), prefix=f'{prefix}.')
    line = {
        'quantity': parse_number(raw.get('quantity', 1), f'{prefix}.quantity', minimum=0),
        'discount': parse_number(raw.get('discount', 0), f'{prefix}.discount', minimum=0, maximum=100),
    }
    if 'name' in raw and raw['name'] is not None:
        line['name'] = parse_text(raw['name'], f'{prefix}.name')
    if 'price_unit' in raw:
        line['price_unit'] = parse_number(raw['price_unit'], f'{prefix}.price_unit')
    if named_product:
        line['product_id'] = parse_id(raw['product_id'], f'{prefix}.product_id')
    if 'tax_ids' in raw:
        line['tax_ids'] = parse_id_list(raw['tax_ids'], f'{prefix}.tax_ids')
    if raw.get('account_id') is not None:
        line['account_id'] = parse_id(raw['account_id'], f'{prefix}.account_id')
    if 'purchase_nature' in raw:
        nature = raw['purchase_nature']
        if nature is not None and nature not in PURCHASE_NATURES:
            raise ApiError(
                422, 'invalid',
                f'{prefix}.purchase_nature must be one of {", ".join(PURCHASE_NATURES)}',
                field=f'{prefix}.purchase_nature',
            )
        line['purchase_nature'] = nature
    return line


def _parse_lines(raw):
    if not isinstance(raw, list) or not raw:
        raise ApiError(422, 'invalid', 'lines must be a non-empty list', field='lines')
    return [_parse_line(line, index) for index, line in enumerate(raw)]


def _parse_editable(payload, company):
    """Validate the editable keys present in ``payload`` (shape only; records are resolved by the route)."""
    parsed = {}
    if 'partner_id' in payload:
        parsed['partner_id'] = parse_id(payload['partner_id'], 'partner_id')
    for field in ('invoice_date', 'invoice_date_due'):
        if field in payload:
            parsed[field] = None if payload[field] is None else parse_day(payload[field], field)
    if 'payment_term_id' in payload:
        parsed['payment_term_id'] = None if payload['payment_term_id'] is None else parse_id(payload['payment_term_id'], 'payment_term_id')
    if 'currency' in payload:
        parsed['currency'] = parse_text(payload['currency'], 'currency', required=True).upper()
        # A currency other than the company's is the multi-currency section's.
        request.env['liwan.finance.settings']._liwan_require_currency(parsed['currency'], company)
    if 'ref' in payload:
        parsed['ref'] = parse_text(payload['ref'], 'ref')
    if 'lines' in payload:
        parsed['lines'] = _parse_lines(payload['lines'])
    return parsed


def parse_invoice_create(payload):
    reject_unknown(payload, CREATE_FIELDS)
    require_keys(payload, ('move_type', 'partner_id', 'lines'))
    move_type = payload['move_type']
    if move_type not in WRITABLE_MOVE_TYPES:
        raise ApiError(422, 'invalid', f'move_type must be one of {", ".join(WRITABLE_MOVE_TYPES)}', field='move_type')
    parsed = {'move_type': move_type, **_parse_editable(payload, request.env.company)}
    if 'journal_id' in payload:
        parsed['journal_id'] = parse_id(payload['journal_id'], 'journal_id')
    return parsed


def parse_invoice_patch(payload, company):
    reject_unknown(payload, EDITABLE_FIELDS)
    return _parse_editable(payload, company)


def parse_invoice_tax_preview(payload, company):
    reject_unknown(payload, PREVIEW_FIELDS)
    require_keys(payload, ('move_type', 'partner_id', 'lines'))
    move_type = payload['move_type']
    if move_type not in WRITABLE_MOVE_TYPES:
        raise ApiError(422, 'invalid', f'move_type must be one of {", ".join(WRITABLE_MOVE_TYPES)}', field='move_type')
    raw_lines = payload['lines']
    if not isinstance(raw_lines, list) or not raw_lines:
        raise ApiError(422, 'invalid', 'lines must be a non-empty list', field='lines')
    parsed = {
        'move_type': move_type,
        'partner_id': parse_id(payload['partner_id'], 'partner_id'),
        'lines': [_parse_preview_line(line, index) for index, line in enumerate(raw_lines)],
    }
    if 'invoice_id' in payload:
        parsed['invoice_id'] = parse_id(payload['invoice_id'], 'invoice_id')
    if 'journal_id' in payload:
        parsed['journal_id'] = parse_id(payload['journal_id'], 'journal_id')
    if 'invoice_date' in payload:
        parsed['invoice_date'] = None if payload['invoice_date'] is None else parse_day(payload['invoice_date'], 'invoice_date')
    if 'currency' in payload:
        parsed['currency'] = parse_text(payload['currency'], 'currency', required=True).upper()
        request.env['liwan.finance.settings']._liwan_require_currency(parsed['currency'], company)
    return parsed
