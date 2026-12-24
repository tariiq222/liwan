# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import fields, models

from .errors import forbidden
from .gated import GatedMixin

LOG_KINDS = (
    'created', 'status', 'founding_end', 'renewal', 'cycle', 'line', 'edit', 'grace', 'payment', 'manual_cover',
    'void', 'refund', 'invoice', 'alert', 'refund_due',
)
TRIGGERS = ('seller', 'timer', 'invoice_paid', 'system')


class LiwanSubscriptionLog(GatedMixin, models.Model):
    """What happened to a subscription, in order. Append only: a row is created by a subscription action and never
    changed or deleted, by anyone."""
    _name = 'liwan.subscription.log'
    _description = 'LiwanOS subscription log'
    _liwan_scope = 'company'
    _order = 'id'

    subscription_id = fields.Many2one('liwan.subscription', required=True, ondelete='restrict', index=True)
    company_id = fields.Many2one(related='subscription_id.company_id', store=True, index=True)
    kind = fields.Selection([(kind, kind) for kind in LOG_KINDS], required=True)
    from_status = fields.Char()
    to_status = fields.Char()
    old_date = fields.Date()
    new_date = fields.Date()
    # Free text of a money or contact edit, as old and new values.
    detail = fields.Char()
    trigger = fields.Selection([(trigger, trigger) for trigger in TRIGGERS], required=True)
    reason = fields.Char()
    user_id = fields.Many2one('res.users', ondelete='set null')
    at = fields.Datetime(required=True, default=fields.Datetime.now)
    charge_id = fields.Many2one('liwan.subscription.charge', ondelete='set null')
    # The invoice a ``void`` row names, so a later payment of that invoice is recognised.
    invoice_id = fields.Integer(index=True)
    revision_after = fields.Integer()

    def write(self, vals):
        forbidden('the subscription log is append only')

    def unlink(self):
        forbidden('the subscription log is append only')
