# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Vendor support follows no record of the customer: a follower reads the thread, a private project included, and is
told of every step, and Liwan's own account is neither one of the customer's people nor a recipient.
"""
from odoo import api, models
from odoo.fields import Command


class MailThread(models.AbstractModel):
    """Why these stock methods are overridden (R9): stock makes a person a follower from inside them, and offers no hook
    that still holds the account behind the contact. ``_message_auto_subscribe_followers`` is one, but
    ``project.task`` replaces it without calling ``super()``.

    A method that subscribes contacts by hand (``message_subscribe``) leaves support out itself, where it still holds the
    user records: here only their contacts arrive, and telling whose they are would need elevation.
    """
    _inherit = 'mail.thread'

    @api.model_create_multi
    def create(self, vals_list):
        if not self._liwan_support_among(self.env.user):
            return super().create(vals_list)
        quiet = self.with_context(mail_create_nosubscribe=True)
        return super(MailThread, quiet).create(vals_list).with_env(self.env)

    def write(self, vals):
        if not self._liwan_user_fields(vals):
            return super().write(vals)
        own = self.env.user
        dropped = {record: record._liwan_dropped_support(vals) for record in self}
        # Before the write, which may take away the caller's own right to change the record.
        for record, support in dropped.items():
            record._liwan_unfollow_support(support - own)
        result = super().write(vals)
        # After it: following may be what lets the caller write, and nobody needs a right to stop following.
        for record, support in dropped.items():
            record._liwan_unfollow_support(support & own)
        return result

    def _message_subscribe(self, partner_ids=None, subtype_ids=None, customer_ids=None):
        """Stock comes here for the caller's own contact when they post a comment or create a task."""
        if self._liwan_support_among(self.env.user):
            own_id = self.env.user.partner_id.id
            partner_ids = [partner_id for partner_id in partner_ids or [] if partner_id != own_id]
            if not partner_ids:
                return True
        return super()._message_subscribe(partner_ids, subtype_ids, customer_ids=customer_ids)

    def _message_auto_subscribe(self, updated_values, followers_existing_policy='skip'):
        """Stock follows, and tells, the users the written fields name: it is given those fields without support."""
        values = dict(updated_values)
        for field in self._liwan_user_fields(updated_values):
            named = self.browse()._liwan_field_value(field, updated_values[field.name])
            support = self._liwan_support_among(named)
            if support:
                values[field.name] = [Command.set((named - support).ids)] if field.type == 'many2many' else False
        return super()._message_auto_subscribe(values, followers_existing_policy)

    def _liwan_support_among(self, users):
        return users.filtered(self.env['liwan.access.service']._liwan_is_vendor_support)

    def _liwan_user_fields(self, vals):
        """The fields VALS writes that name users."""
        fields = [self._fields[name] for name in vals if name in self._fields]
        return [field for field in fields if field.comodel_name == 'res.users' and field.type in ('many2one', 'many2many')]

    def _liwan_dropped_support(self, vals):
        """The support accounts a field of this record names and no longer does once VALS is written."""
        self.ensure_one()
        record = self.with_context(active_test=False)
        dropped = self.env['res.users']
        for field in self._liwan_user_fields(vals):
            dropped |= record[field.name] - record._liwan_field_value(field, vals[field.name])
        return self._liwan_support_among(dropped)

    def _liwan_unfollow_support(self, support):
        """End what the SUPPORT accounts still read by following this record; an application adds the records under it."""
        if support:
            # Asked from the contact, which every colleague reads: a branch administrator may not read the account itself.
            contacts = self.env['res.partner'].with_context(active_test=False).search([('user_ids', 'in', support.ids)])
            self.message_unsubscribe(partner_ids=contacts.ids)
