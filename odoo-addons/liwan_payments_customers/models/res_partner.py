# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.fields import Domain

from .privacy_hooks import of_other_customer_domain
from odoo.addons.liwan_payments.models.payer_service import (
    OPEN_CHECKOUT,
    UNRESOLVED_CHARGE,
    awaiting_gateway,
    charge_unresolved,
    checkout_open,
    payment_on_its_way,
)

ORDER_ADDRESS_FIELDS = ('partner_id', 'partner_invoice_id', 'partner_shipping_id')


class ResPartner(models.Model):
    _inherit = 'res.partner'

    def _liwan_owns_documents(self):
        """A quotation or an order made with the customer or a contact under it, or an online transaction one of them started,
        unless it paid for a document of another customer. A received or authorized transaction always counts, one without
        an outcome only while it may still be paid (the windows of ``liwan_payments``). Elevated: only whether one exists
        leaves this method."""
        if super()._liwan_owns_documents():
            return True
        env = self.sudo().env
        own = Domain('partner_id.commercial_partner_id', 'in', self.ids)
        if env['sale.order'].search_count(own & Domain('state', '!=', 'cancel'), limit=1):
            return True
        transactions = env['payment.transaction'].search(
            own & Domain('state', 'not in', ('cancel', 'error')) & ~of_other_customer_domain(self),
        )
        now = fields.Datetime.now()
        return (
            any(transaction.state in ('done', 'authorized') for transaction in transactions)
            or payment_on_its_way(transactions, now) or checkout_open(transactions, now - OPEN_CHECKOUT)
            or awaiting_gateway(transactions, now) or charge_unresolved(transactions, now - UNRESOLVED_CHARGE)
        )

    @api.model
    def _liwan_contacts_left(self, former):
        """The sales orders and quotations made with a contact stay with the customer it left, in every state.

        An address is written only where it names a contact that left that same customer, so another company chosen on
        purpose stays. The person who edits customers may hold no Sales right, so the orders are read and written elevated.
        """
        super()._liwan_contacts_left(former)
        contact_ids = [contact.id for contact in former]
        orders = self.env['sale.order'].sudo().search(
            Domain.OR(Domain(field, 'in', contact_ids) for field in ORDER_ADDRESS_FIELDS),
        )
        # A pending recomputation is settled as stock would before the terms are pinned.
        self.env.flush_all()
        for order in orders:
            customer = former.get(order.partner_id) or order.partner_id.commercial_partner_id
            addresses = {field: customer.id for field in ORDER_ADDRESS_FIELDS if former.get(order[field]) == customer}
            if addresses:
                self._liwan_readdress_order(order, addresses)

    @api.model
    def _liwan_readdress_order(self, order, addresses):
        """Write the ``addresses`` of ``order`` and nothing else. A signed order that loses the contact as its customer
        remembers it as the signer, once.

        Stock derives the price list, terms, fiscal position, salesperson, note and analytic distribution again from a
        written customer; ``protecting`` keeps what was agreed. With ``update_delivery_shipping_partner`` stock's
        ``sale_stock`` gives the order's transfers its new delivery address, instead of asking a person to do it.
        """
        signer = {}
        if 'partner_id' in addresses and not order.liwan_signer_id and (order.signed_by or order.signature):
            signer = {'liwan_signer_id': order.partner_id.id}
        pinned = [
            ([field for field in records._fields.values() if field.store and field.compute and not field.related], records)
            for records in (order, order.order_line)
        ]
        with self.env.protecting(pinned):
            order.with_context(update_delivery_shipping_partner=True).write({**addresses, **signer})
