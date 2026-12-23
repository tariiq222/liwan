# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import fields

from odoo.addons.liwan_api.serializers.common import iso
from odoo.addons.liwan_payments.serializers.card import dump_card
from odoo.addons.liwan_payments.serializers.payer import dump_merchant


def dump_statement(statement, balances, cards, card_provider):
    """The first screen of the portal: the merchant, the customer's name, what it owes and its saved cards."""
    partner = statement.partner_id
    return {
        'id': statement.id,
        **dump_merchant(statement.company_id),
        'customer_name': partner.name or partner.display_name,
        'balances': [{'currency': currency.name, 'amount_due': currency.round(amount)} for currency, amount in balances],
        'cards': [dump_card(card) for card in cards],
        'card_provider_id': card_provider.id or None,
    }


def dump_statement_invoice(invoice, status):
    """One row of the invoice list. Only an invoice the customer can pay now is overdue: not one whose payment is on its way."""
    due_date = invoice.invoice_date_due
    return {
        'id': invoice.id,
        'number': invoice.name,
        'date': fields.Date.to_string(invoice.invoice_date),
        'due_date': fields.Date.to_string(due_date) if due_date else None,
        'currency': invoice.currency_id.name,
        'amount_total': invoice.amount_total,
        'amount_due': invoice.amount_residual,
        'status': status,
        'overdue': bool(status == 'payable' and due_date and due_date < fields.Date.context_today(invoice)),
    }


def dump_statement_payment(payment, own_invoices):
    """One row of the payment list; ``own_invoices`` are the customer's invoices, so no other number is ever named."""
    paid = (payment.invoice_ids | payment.reconciled_invoice_ids) & own_invoices
    return {
        'reference': payment.name,
        'date': fields.Date.to_string(payment.date),
        'kind': 'payment' if payment.payment_type == 'inbound' else 'refund',
        'amount': payment.amount,
        'currency': payment.currency_id.name,
        'online': bool(payment.payment_transaction_id),
        'invoice_numbers': paid.sorted('id').mapped('name'),
    }


def dump_statement_link(customer_id, statement, path):
    """The link of a customer as staff see it: nothing while none is issued."""
    return {
        'customer_id': customer_id,
        'issued_at': iso(statement.issued_at) if statement else None,
        'path': path,
    }
