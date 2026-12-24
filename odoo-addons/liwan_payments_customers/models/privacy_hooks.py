# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models
from odoo.exceptions import AccessError
from odoo.fields import Domain

from .sale_order import ORDER_PERSONAL_FIELDS, PRIVACY_ORDER_MARKER
from odoo.addons.liwan_core.models.protected_write import marked
from odoo.addons.liwan_customers.models.privacy_hooks import (
    ACTION_ERASE,
    ACTION_RETAIN,
    refuse_incomplete,
)

OWNER = 'liwan_payments_customers'
ORDER_KEY = 'payment_orders'
ORDER_LINE_KEY = 'payment_order_lines'
ORDER_SIGNATURE_KEY = 'payment_order_signatures'
CONTACT_SIGNATURE_KEY = 'payment_contact_signatures'
TRANSACTION_KEY = 'payment_transactions'
CONTACT_TRANSACTION_KEY = 'payment_contact_transactions'
TOKEN_KEY = 'payment_tokens'
ERASED_PROVIDER_REF = 'erased-%d'
# The payer's own copy a transaction takes of the customer when the checkout starts. The gateway reference, the amount,
# the currency, the state and the link to the customer and to the invoice or order stay: they are the payment record.
TRANSACTION_PERSONAL_FIELDS = (
    'partner_name', 'partner_lang', 'partner_email', 'partner_address', 'partner_zip', 'partner_city',
    'partner_state_id', 'partner_country_id', 'partner_phone',
)


def order_domain(partners):
    return [('partner_id', 'in', partners.ids)]


def requested_party(partners):
    """The party a privacy request names: the one of ``partners`` that every other is under. The others are its contacts,
    which the request sweeps in. Stock's ``parent_of`` follows the parents that are no party or hidden from the caller too."""
    party = partners[:1]
    while party:
        above = partners.with_context(active_test=False).search(
            [('id', 'parent_of', party.ids), ('id', 'in', partners.ids), ('id', '!=', party.id)], limit=1,
        )
        if not above:
            break
        party = above
    return party


def order_signature_domain(partners):
    """The signed orders of ``partners``, and those the requested party signed itself before it left the customer that keeps
    the order. What a contact signed for a former customer is reached by a request about that contact only."""
    return [
        '&', '|', ('partner_id', 'in', partners.ids), ('liwan_signer_id', 'in', requested_party(partners).ids),
        '|', ('signed_by', '!=', False), ('signature', '!=', False),
    ]


def contact_signature_domain(partners):
    """The orders of other customers that a contact under the requested party signed: another customer's record."""
    return [
        ('liwan_signer_id', 'in', (partners - requested_party(partners)).ids), ('partner_id', 'not in', partners.ids),
    ]


def order_line_domain(partners):
    return [('order_partner_id', 'in', partners.ids)]


def other_customer_transaction_domain(partners):
    """The transactions that paid or refunded a document of a customer ``partners`` do not belong to: an order, an invoice or
    the recorded payment, their own or their source's. ``any!`` tests the documents without the caller's access to them, so
    what the caller cannot see is never taken for the subject's own; it only decides which side a transaction is on."""
    other = Domain('commercial_partner_id', 'not in', partners.commercial_partner_id.ids)
    of_other = Domain('partner_id', 'any!', other)
    documents = Domain('sale_order_ids', 'any!', of_other) | Domain('invoice_ids', 'any!', other) | Domain('payment_id', 'any!', of_other)
    return documents | Domain('source_transaction_id', 'any!', documents)


def transaction_domain(partners):
    """The transactions of the requested party, and those of the contacts under it that are not for another customer."""
    return Domain('partner_id', 'in', partners.ids) & (
        Domain('partner_id', 'in', requested_party(partners).ids) | ~other_customer_transaction_domain(partners)
    )


def contact_transaction_domain(partners):
    """What a contact under the requested party paid for another customer: that customer's payment record."""
    return Domain('partner_id', 'in', (partners - requested_party(partners)).ids) & other_customer_transaction_domain(partners)


def token_domain(partners):
    return [('partner_id', 'in', partners.ids)]


class LiwanPaymentsCustomersPrivacyHooks(models.AbstractModel):
    """What online payments hold about a customer: its orders, payment transactions and saved payment methods.

    Orders and their lines are commercial and accounting records: they keep the link to the customer, the numbers,
    the amounts and the ``signed_on`` timestamp, while personal signature copies (``signed_by`` and the ``signature``
    image attachment) are cleared. An order a contact signed before it left its customer is that customer's: for the
    contact only the signature is covered, and the export gives the order's number and ``signed_by`` alone. A request about
    the contact's present company keeps such an order untouched and only counts it: it is another customer's record.
    A transaction keeps its reference, state, amount and links too, and loses the copy of the payer's name, e-mail,
    phone and address it took at checkout: the payment itself is evidenced by the payment and the posted invoice
    (Finance), whose retention is the law's, and the gateway keeps its own record under its reference.
    What a contact paid for a former customer follows the rule of its signature: a request about the contact covers it, one
    about its present company only counts it.
    A saved payment method (a card reference) is archived, and its details and gateway reference are replaced.
    """
    _inherit = 'liwan.customers.privacy.hooks'

    @api.model
    def _liwan_subject_coverage(self):
        return {
            **super()._liwan_subject_coverage(),
            ORDER_KEY: ('sale.order', order_domain),
            ORDER_LINE_KEY: ('sale.order.line', order_line_domain),
            ORDER_SIGNATURE_KEY: ('sale.order', order_signature_domain),
            CONTACT_SIGNATURE_KEY: ('sale.order', contact_signature_domain),
            TRANSACTION_KEY: ('payment.transaction', transaction_domain),
            CONTACT_TRANSACTION_KEY: ('payment.transaction', contact_transaction_domain),
            TOKEN_KEY: ('payment.token', token_domain),
        }

    @api.model
    def _liwan_payments_search(self, model_name, domain):
        """The records of ``model_name`` the domain finds as the caller (archived included); none without an ACL."""
        try:
            return self.env[model_name].with_context(active_test=False).search(domain)
        except AccessError:
            return self.env[model_name]

    @api.model
    def _liwan_payments_subject(self, partners):
        search = self._liwan_payments_search
        orders = search('sale.order', order_domain(partners))
        return {
            ORDER_KEY: orders,
            ORDER_LINE_KEY: search('sale.order.line', order_line_domain(partners)),
            ORDER_SIGNATURE_KEY: search('sale.order', order_signature_domain(partners)),
            CONTACT_SIGNATURE_KEY: search('sale.order', contact_signature_domain(partners)),
            TRANSACTION_KEY: search('payment.transaction', transaction_domain(partners)),
            CONTACT_TRANSACTION_KEY: search('payment.transaction', contact_transaction_domain(partners)),
            TOKEN_KEY: search('payment.token', token_domain(partners)),
        }

    @api.model
    def _liwan_subject_export(self, partners):
        subject = self._liwan_payments_subject(partners)
        return [
            *super()._liwan_subject_export(partners),
            {
                'key': ORDER_KEY, 'title': 'Online orders',
                'header': ['id', 'number', 'customer_id', 'date', 'state', 'untaxed', 'tax', 'total', 'currency',
                           'signed_by'],
                'rows': [
                    [order.id, order.name, order.partner_id.id, order.date_order, order.state, order.amount_untaxed,
                     order.amount_tax, order.amount_total, order.currency_id.name, order.signed_by or None]
                    for order in subject[ORDER_KEY]
                ],
            },
            {
                'key': ORDER_SIGNATURE_KEY, 'title': 'Signatures on other orders',
                'header': ['number', 'signed_by'],
                'rows': [
                    [order.name, order.signed_by or None] for order in subject[ORDER_SIGNATURE_KEY] - subject[ORDER_KEY]
                ],
            },
            {
                'key': TRANSACTION_KEY, 'title': 'Payment transactions',
                'header': ['id', 'reference', 'customer_id', 'created', 'state', 'amount', 'currency', 'payer_name',
                           'payer_email', 'payer_phone'],
                'rows': [
                    [tx.id, tx.reference, tx.partner_id.id, tx.create_date, tx.state, tx.amount, tx.currency_id.name,
                     tx.partner_name, tx.partner_email, tx.partner_phone]
                    for tx in subject[TRANSACTION_KEY]
                ],
            },
        ]

    @api.model
    def _liwan_subject_erase_preview(self, partners):
        subject = self._liwan_payments_subject(partners)
        actions = {
            ORDER_KEY: ACTION_RETAIN, ORDER_LINE_KEY: ACTION_RETAIN, ORDER_SIGNATURE_KEY: ACTION_ERASE,
            CONTACT_SIGNATURE_KEY: ACTION_RETAIN,
            TRANSACTION_KEY: ACTION_ERASE, CONTACT_TRANSACTION_KEY: ACTION_RETAIN, TOKEN_KEY: ACTION_ERASE,
        }
        return [
            *super()._liwan_subject_erase_preview(partners),
            *({'key': key, 'owner': OWNER, 'action': action, 'count': len(subject[key])} for key, action in actions.items()),
        ]

    @api.model
    def _liwan_subject_erase(self, partners):
        subject = self._liwan_payments_subject(partners)
        signed_orders = subject[ORDER_SIGNATURE_KEY]
        incomplete = []
        if signed_orders:
            with marked(self.env, {PRIVACY_ORDER_MARKER: signed_orders.ids}):
                if not signed_orders.has_access('write'):
                    incomplete.append({
                        'key': ORDER_SIGNATURE_KEY, 'owner': OWNER, 'reason': 'caller_cannot_reach_all_records',
                    })
        for key in (TRANSACTION_KEY, TOKEN_KEY):
            if subject[key] and not subject[key].has_access('write'):
                incomplete.append({'key': key, 'owner': OWNER, 'reason': 'caller_cannot_reach_all_records'})
        if incomplete:
            # Before the writes of any other hook: a refusal leaves nothing changed.
            refuse_incomplete(incomplete)
        counts = super()._liwan_subject_erase(partners)
        # No tracking: a tracked write would copy the old values into a new message.
        if signed_orders:
            with marked(self.env, {PRIVACY_ORDER_MARKER: signed_orders.ids}):
                signed_orders.with_context(tracking_disable=True).write(dict.fromkeys(ORDER_PERSONAL_FIELDS, False))
        subject[TRANSACTION_KEY].with_context(tracking_disable=True).write(dict.fromkeys(TRANSACTION_PERSONAL_FIELDS, False))
        for token in subject[TOKEN_KEY]:
            token.with_context(tracking_disable=True).write({
                'active': False, 'payment_details': False, 'provider_ref': ERASED_PROVIDER_REF % token.id,
            })
        return {**counts, **{key: len(records) for key, records in subject.items()}}
