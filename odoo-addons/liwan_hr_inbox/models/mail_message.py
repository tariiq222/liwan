# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class LiwanHrInboxMailMessage(models.Model):
    _inherit = 'mail.message'

    # The outcome of a shift request for a requester who does not read HR (registered in models/notification_types.py). The
    # row points at its request through ``res_id`` and keeps the employee's name in ``subject``, as HR's own row does.
    liwan_notification_kind = fields.Selection(
        selection_add=[('inbox.shift_request_decided', 'Agent shift change request decided')],
        ondelete={'inbox.shift_request_decided': 'cascade'},
    )
