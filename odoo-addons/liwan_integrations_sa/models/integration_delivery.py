# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import fields, models

DELIVERY_STATUSES = [('delivered', 'Delivered'), ('failed', 'Failed')]


class LiwanIntegrationDelivery(models.Model):
    """The delivery log: one row per attempt, automatic or manual (spec section 5, ``IntegrationDeliverySchema``).

    A row never holds response bytes, the secret, the signature or the request body; ``error`` is a fixed class only
    (``http_<status>``, ``timeout``, ``tls``, ``connect``, ``dns``, ``blocked_address``). Read through the ORM only by
    holders of ``integrations.log.read``. It lives and dies with its dispatch, so it is kept as long as its event.
    """
    _name = 'liwan.integration.delivery'
    _description = 'LiwanOS outbound event delivery attempt'
    _liwan_scope = 'company'
    _order = 'id desc'

    dispatch_id = fields.Many2one('liwan.integration.dispatch', required=True, index=True, ondelete='cascade')
    endpoint_id = fields.Many2one('liwan.integration.endpoint', required=True, index=True, ondelete='cascade')
    company_id = fields.Many2one('res.company', required=True, index=True, ondelete='cascade')
    # The envelope `id` and type of the event, copied so the row reads as the wire shape does.
    event_uuid = fields.Char(required=True, index=True)
    event_type = fields.Char(required=True)
    # 1-based count of the attempts of this event to this endpoint, manual ones included.
    attempt = fields.Integer(required=True)
    manual = fields.Boolean(required=True, default=False)
    attempted_at = fields.Datetime(required=True)
    status = fields.Selection(DELIVERY_STATUSES, required=True)
    http_status = fields.Integer()
    duration_ms = fields.Integer(required=True, default=0)
    error = fields.Char()
    # The next automatic attempt of the row after this one, empty when none remains.
    next_attempt_at = fields.Datetime()

    _attempt_positive = models.Constraint('CHECK(attempt >= 1)', 'An attempt number starts at 1.')
    _duration_not_negative = models.Constraint('CHECK(duration_ms >= 0)', 'A duration cannot be negative.')

    def _liwan_redeliver(self):
        """Send this row's event to its endpoint again, now, and return the new log row (manual, fresh signature)."""
        self.ensure_one()
        return self.dispatch_id._liwan_redeliver()
