# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import fields, models

from .notification_types import KIND


class LiwanSubscriptionsMailMessage(models.Model):
    _inherit = 'mail.message'

    # The Subscriptions kind (registered in models/notification_types.py). A bell row points at its subscription through
    # the message's own model and res_id; the event and the subscription's reference are what the UI words the title from.
    liwan_notification_kind = fields.Selection(selection_add=[(KIND, 'Subscription notice')])
    liwan_subscriptions_event = fields.Char(copy=False)
    liwan_subscriptions_reference = fields.Char(copy=False)
