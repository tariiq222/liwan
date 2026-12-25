# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import models


class HelpdeskTeam(models.Model):
    _inherit = 'helpdesk.ticket.team'
    # The fields whose change by vendor support waits for the tenant's approval; that step reads it, nothing here does yet.
    _liwan_approval_fields = frozenset({'user_ids', 'user_id'})
