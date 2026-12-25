# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models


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
        quiet = self._liwan_leaving_out_support(named)
        return super(MailActivity, quiet).create(vals_list).with_env(self.env)

    def write(self, vals):
        return super(MailActivity, self._liwan_leaving_out_support([vals.get('user_id')])).write(vals)

    def _liwan_leaving_out_support(self, user_ids):
        """This model, or these activities, where the support accounts among USER_IDS are subscribed to nothing."""
        users = self.env['res.users'].browse({user_id for user_id in user_ids if user_id})
        return self.with_context(**self.env['mail.thread']._liwan_not_following(users))
