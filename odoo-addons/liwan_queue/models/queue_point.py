# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import fields, models

from odoo.addons.liwan_api.controllers.common import ApiError


class LiwanQueuePoint(models.Model):
    """A service point of one branch: where an agent calls the tickets of its services."""

    _name = 'liwan.queue.point'
    _description = 'LiwanOS service point'
    _liwan_scope = 'company'
    _rec_name = 'label'
    _order = 'label, id'
    _check_company_auto = True

    company_id = fields.Many2one(
        'res.company', required=True, index=True, ondelete='cascade', default=lambda self: self.env.company,
    )
    label = fields.Char(required=True)
    queue_ids = fields.Many2many('liwan.queue.queue', string='Services', check_company=True)
    operator_id = fields.Many2one('res.users', ondelete='set null', copy=False)
    # Related, so read as superuser: whoever reads the point reads the name, also of an operator homed elsewhere.
    operator_name = fields.Char(related='operator_id.name', string='Operator (name)')
    operator_partner_id = fields.Many2one(related='operator_id.partner_id', string='Operator (contact)')
    opened_at = fields.Datetime(copy=False)
    active = fields.Boolean(default=True)

    _operator_unique = models.UniqueIndex(
        '(operator_id) WHERE operator_id IS NOT NULL', 'a user operates one service point',
    )

    def _liwan_update(self, values):
        """Write VALUES of a settings change; an open or occupied service point is not archived (409).

        A user operates one point, archived ones included: an archived operated point would keep them out of every other.
        """
        self.ensure_one()
        if values.get('active') is False:
            if self.operator_id:
                raise ApiError(409, 'conflict', self.env._('This service point is open. Close it before you archive it.'))
            self.env['liwan.queue.service']._liwan_check_point_free(self)
        self.write(values)

    def _liwan_destination(self, queue):
        """``{'ar', 'en'}``: where a ticket of QUEUE is sent when this point calls it."""
        self.ensure_one()
        ar, en = queue._liwan_point_word()
        return {'ar': f'{ar} {self.label}', 'en': f'{en} {self.label}'}
