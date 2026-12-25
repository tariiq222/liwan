# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

from .mail_thread import NOT_FOLLOWING


class MailActivity(models.Model):
    """An activity given to vendor support makes it a follower of no record (the rule of ``mail_thread``).

    Why these two methods are overridden (R9): stock subscribes the assignee from inside them, by contact. Support is left
    out of that call instead of unsubscribed after it: deleting the follower would empty the cache under the stock caller,
    and the wizard that schedules a plan cannot read its own fields again.
    """
    _inherit = 'mail.activity'

    @api.model_create_multi
    def create(self, vals_list):
        named = [self.env.context.get('default_user_id'), *(vals.get('user_id') for vals in vals_list)]
        quiet = self._liwan_support_not_following(named)
        return super(MailActivity, quiet).create(vals_list).with_env(self.env)

    def write(self, vals):
        return super(MailActivity, self._liwan_support_not_following([vals.get('user_id')])).write(vals)

    def _liwan_support_not_following(self, user_ids):
        """This model, or these activities, where the support accounts among USER_IDS are subscribed to nothing."""
        thread = self.env['mail.thread']
        support = thread._liwan_support_among(self.env['res.users'].browse({user_id for user_id in user_ids if user_id}))
        if not support:
            return self
        return self.with_context(**{NOT_FOLLOWING: thread._liwan_support_contacts(support).ids})
