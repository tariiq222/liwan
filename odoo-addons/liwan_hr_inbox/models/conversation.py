# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models


class LiwanInboxConversation(models.Model):
    _inherit = 'liwan.inbox.conversation'

    @api.model
    def _liwan_run_maintenance(self):
        """The daily pass also deletes the shifts the inbox still stores for agents who became HR's."""
        super()._liwan_run_maintenance()
        self.env['liwan.inbox.agent']._liwan_purge_hr_owned_shifts()
