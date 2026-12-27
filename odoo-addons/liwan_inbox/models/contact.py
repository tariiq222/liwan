# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models

from .constants import AUTHENTICATED_KINDS
from odoo.addons.liwan_api.controllers.common import ApiError


class LiwanInboxContact(models.Model):
    """A person who writes to the company on a channel; once an action needs a customer, linked to one."""
    _name = 'liwan.inbox.contact'
    _description = 'Customer Messages contact'
    _order = 'name, id'
    _liwan_scope = 'company'

    company_id = fields.Many2one('res.company', required=True, index=True, ondelete='cascade',
                                 default=lambda self: self.env.company)
    name = fields.Char(required=True, index='trigram')
    phone = fields.Char(index='trigram')
    email = fields.Char()
    identity_ids = fields.One2many('liwan.inbox.contact.identity', 'contact_id')
    conversation_ids = fields.One2many('liwan.inbox.conversation', 'contact_id')
    # The customer (a liwan_customers party) this contact is, linked the first time an action needs one.
    partner_id = fields.Many2one('res.partner', index='btree_not_null', ondelete='set null')

    @api.model
    def _liwan_phone_from_address(self, address):
        """E.164 form of a WhatsApp id (digits only)."""
        return '+' + address

    def _liwan_customer(self, customer_id=None, create_new=False):
        """The customer of this contact, resolved by liwan.customers.service as the caller and linked on first use.

        A contact linked to an active party the caller sees keeps it, and one linked to a customer the caller cannot
        see (another branch's) is 409 ``already_linked``, revealing nothing of it. Otherwise (no link, or a dead link
        to a partner that is no party or is archived) ``customer_id`` names an existing customer, ``create_new`` asks for a
        new one, and without either a customer is made from the contact's name and phone unless customers with that
        phone exist, which answers 409 ``conflict`` with them. A contact with no phone (TikTok) is made from its name
        alone. A caller who may not pick a customer is 403 ``forbidden`` first, so the answer never tells a hidden link
        from none.
        """
        self.ensure_one()
        service = self.env['liwan.customers.service']
        service._liwan_require_pick()
        if service._liwan_is_hidden(self.partner_id):
            raise ApiError(409, 'already_linked', 'the contact is already linked to a customer')
        linked = self._liwan_linked_customer()
        if linked:
            return linked
        values = None if customer_id is not None else self._liwan_customer_values()
        self.partner_id = service._liwan_resolve(customer_id=customer_id, values=values, create_new=create_new)
        return self.partner_id

    def _liwan_auto_link(self, channel_kind, address):
        """Link this new contact to the one customer that has its number, when the channel authenticates the number and
        the tenant enabled automatic linking. Zero or several customers with the number link nothing."""
        self.ensure_one()
        if channel_kind in AUTHENTICATED_KINDS:
            self.partner_id = self.env['liwan.customers.service']._liwan_authenticated_single_match(
                address, self.company_id,
            )

    def _liwan_linked_customer(self):
        """The linked partner when it is an active party the caller sees, else no partner."""
        return self.env['liwan.customers.service']._liwan_visible_parties(self.partner_id)

    def _liwan_customer_values(self):
        """The identity of a new customer made from this contact; its phone in E.164, read as a channel address."""
        values = {'name': self.name}
        if self.phone:
            values['phone'] = self.env['liwan.customers.service']._liwan_normalize_phone(self.phone, channel=True)
        return values


class LiwanInboxContactIdentity(models.Model):
    """How a contact is addressed on one channel kind (the WhatsApp id)."""
    _name = 'liwan.inbox.contact.identity'
    _description = 'Customer Messages contact identity'
    _liwan_scope = 'company'

    company_id = fields.Many2one('res.company', required=True, index=True, ondelete='cascade',
                                 default=lambda self: self.env.company)
    contact_id = fields.Many2one('liwan.inbox.contact', required=True, index=True, ondelete='cascade')
    channel_kind = fields.Selection([('whatsapp', 'WhatsApp'), ('tiktok', 'TikTok')], required=True)
    address = fields.Char(required=True)

    _address_unique = models.Constraint(
        'UNIQUE(company_id, channel_kind, address)', 'An address belongs to one contact per company and channel kind.',
    )
