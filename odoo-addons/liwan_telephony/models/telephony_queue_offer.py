# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class LiwanOSTelephonyQueueOffer(models.Model):
    """A queue call that rang an agent who did not answer it. The caller is not stored."""
    _name = 'liwan.telephony.queue.offer'
    _description = 'Telephony missed queue offer'
    _liwan_scope = 'company'
    _order = 'occurred_at desc, id desc'

    queue_id = fields.Many2one('liwan.telephony.queue', required=True, ondelete='cascade', index=True)
    extension_id = fields.Many2one('liwan.telephony.extension', ondelete='set null', index=True)
    # The person the extension belonged to when it rang.
    user_id = fields.Many2one('res.users', index=True)
    occurred_at = fields.Datetime(required=True, index=True)
    company_id = fields.Many2one(
        'res.company', required=True, default=lambda self: self.env.company, index=True,
    )
