# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import fields, models

LONG_WAIT_KIND = 'queue.long_wait'


class MailMessage(models.Model):
    _inherit = 'mail.message'

    # The queue kind, registered in models/notification_types.py.
    liwan_notification_kind = fields.Selection(selection_add=[(LONG_WAIT_KIND, 'Long wait in the queue')])
