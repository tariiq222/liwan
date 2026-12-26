# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import fields

from odoo.addons.liwan_api.serializers.common import iso


def dump_merchant(company):
    """The company a payer deals with: its name, public contact details and registration numbers."""
    return {
        'merchant': company.name,
        'company_contact': {
            'phone': company.phone or None,
            'email': company.email or None,
        },
        'company_vat': company.vat or None,
        'company_registry': company.company_registry or None,
    }


def dump_payable_invoice(invoice, status, options):
    """What the token holder of an invoice sees: the merchant, the invoice and how to pay it.

    No partner name, address or internal id beyond the invoice's own. ``options`` are the ones the
    caller computed for a payable invoice, empty otherwise.
    """
    return {
        **_dump_document(invoice, status, options),
        'due_date': fields.Date.to_string(invoice.invoice_date_due) if invoice.invoice_date_due else None,
    }


def dump_payable_order(order, status, options):
    """What the token holder of an online order sees; ``expires_at`` is when an unpaid order is cancelled and ``invoice`` whether
    the invoice of a paid one is ``issued`` or still ``preparing``, never why."""
    return {
        **_dump_document(order, status, options),
        'expires_at': iso(order.liwan_payment_deadline),
        'invoice': order._liwan_invoice_state(),
    }


def _dump_receipt(document, status):
    """The latest settled payment receipt of a paid document or of an order under review, or None when unpaid or settled
    outside online payments."""
    return dump_receipt(document.transaction_ids) if status in ('paid', 'under_review') else None


def dump_receipt(transactions):
    """The receipt of the latest settled payment among ``transactions``, or None."""
    done = transactions.filtered(lambda tx: tx.state == 'done' and tx.operation != 'refund')
    if not done:
        return None
    tx = done.sorted(lambda item: (item.last_state_change or item.create_date, item.id), reverse=True)[:1]
    return {
        'reference': tx.reference,
        'paid_at': iso(tx.last_state_change),
        'method': tx.payment_method_id.code or None,
        'method_name': tx.payment_method_id.name or None,
        'amount': tx.amount,
    }


def _last_attempt_failed(document, status):
    """Whether the latest payment attempt of a still-payable document ended in ``cancel`` or ``error``."""
    if status != 'payable':
        return False
    attempts = document.transaction_ids.filtered(lambda tx: tx.operation != 'refund')
    if not attempts:
        return False
    latest = attempts.sorted(lambda tx: (tx.create_date, tx.id), reverse=True)[:1]
    return latest.state in ('cancel', 'error')


def _dump_document(document, status, options):
    company = document.company_id
    return {
        'id': document.id,
        **dump_merchant(company),
        'number': document.name,
        'currency': document.currency_id.name,
        # What the document was issued with: an establishment that is not registered for VAT issues untaxed ones, and
        # a document issued earlier keeps what it was issued with. The registration is the establishment's, stored on
        # its root company, and ``_liwan_vat_registered()`` answers it for a branch's document too.
        'amount_untaxed': document.amount_untaxed,
        'amount_tax': document.amount_tax,
        'amount_total': document.amount_total,
        # Whether the page shows its tax rows: a registered establishment's zero-rated document still does, and a
        # document issued with tax before the establishment deregistered keeps them. Only an untaxed document of an
        # unregistered establishment shows none.
        'tax_applies': company._liwan_vat_registered() or not document.currency_id.is_zero(document.amount_tax),
        # A document nobody can pay (cancelled, expired) owes nothing; the payer is told so, not shown a stale amount.
        'amount_due': 0.0 if status == 'not_payable' else document._liwan_pay_amount(),
        # Total settled across all payments on this document (invoice total less residual, or order's net settled payments).
        'amount_paid': document._liwan_amount_paid(),
        'status': status,
        'receipt': _dump_receipt(document, status),
        'last_attempt_failed': _last_attempt_failed(document, status),
        'options': [
            {
                'provider_id': provider.id,
                'provider': provider.name,
                'method_id': method.id,
                'method': method.code,
                'method_name': method.name,
            }
            for provider, method in options
        ],
    }
