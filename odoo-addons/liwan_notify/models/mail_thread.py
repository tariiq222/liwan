# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Vendor support follows no record of the customer: a follower reads the thread, a private project included, and is
told of every step, and Liwan's own account is neither one of the customer's people nor a recipient.
"""
from odoo import api, models
from odoo.fields import Command

# Context key: the contacts of the support accounts a stock method is about to subscribe by contact.
NOT_FOLLOWING = 'liwan_support_not_following'


class MailThread(models.AbstractModel):
    """Why these stock methods are overridden (R9): stock makes a person a follower from inside them, and offers no hook
    that still holds the account behind the contact. ``_message_auto_subscribe_followers`` is one, but
    ``project.task`` replaces it without calling ``super()``.

    Whoever subscribes contacts by hand (``message_subscribe``), the team account is left out: its contact is known by its
    own id. Of any other support account only the contact arrives, and telling whose it is would need elevation: the method
    that still holds the user records names them first (``_liwan_not_following``).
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
        """Every subscription by contact comes here, stock's own of the caller included, who posts a comment or creates a task."""
        _account_id, team_contact_id = self.env['liwan.tenant.profile']._liwan_support_account_ids()
        left_out = {team_contact_id, *self.env.context.get(NOT_FOLLOWING, ())}
        if self._liwan_support_among(self.env.user):
            left_out.add(self.env.user.partner_id.id)
        if partner_ids:
            partner_ids = [partner_id for partner_id in partner_ids if partner_id not in left_out]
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

    @api.model
    def _liwan_not_following(self, users):
        """The context that leaves the support accounts among USERS out of what a method subscribes by contact."""
        support = self._liwan_support_among(users)
        return {NOT_FOLLOWING: self._liwan_support_contacts(support).ids} if support else {}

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
            self.message_unsubscribe(partner_ids=self._liwan_support_contacts(support).ids)

    @api.model
    def _liwan_support_contacts(self, support):
        """The contacts of the SUPPORT accounts, asked from the contact, which every colleague reads: a branch administrator
        may not read the account itself."""
        return self.env['res.partner'].with_context(active_test=False).search([('user_ids', 'in', support.ids)])
