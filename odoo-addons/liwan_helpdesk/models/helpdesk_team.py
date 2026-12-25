# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import models


class HelpdeskTeam(models.Model):
    _inherit = 'helpdesk.ticket.team'
    _liwan_approval_fields = frozenset({'user_ids', 'user_id'})
