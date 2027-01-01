# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Who listened to which live call, to which agent, and when.

A read-only audit like the recording access trail: the monitor route writes the entry, and nobody, an elevated
environment included, changes or deletes it.
"""
from odoo import api, fields, models
from odoo.exceptions import AccessError

from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_core.models.protected_write import marked

# Holds the ids of the calls whose monitoring is being recorded: no other create of this model is accepted.
MONITOR_MARKER = 'liwan_telephony.call_monitor'
APPEND_ONLY = 'A call monitoring entry is written by the monitor request and is never changed or deleted.'


class LiwanOSTelephonyCallMonitor(models.Model):
    _name = 'liwan.telephony.call.monitor'
    _description = 'Telephony call monitoring'
    _liwan_scope = 'company'
    _check_company_auto = True
    _order = 'requested_at desc, id desc'

    call_id = fields.Many2one(
        'liwan.telephony.call', required=True, index=True, ondelete='restrict', check_company=True,
    )
    # The listener.
    user_id = fields.Many2one('res.users', required=True, index=True, ondelete='restrict')
    # The person listened to: whoever held the extension then, and the entry stays theirs when it changes hands.
    agent_user_id = fields.Many2one('res.users', required=True, index=True, ondelete='restrict')
    extension_id = fields.Many2one(
        'liwan.telephony.extension', required=True, index=True, ondelete='restrict', check_company=True,
    )
    requested_at = fields.Datetime(required=True, default=fields.Datetime.now, readonly=True)
    company_id = fields.Many2one(
        'res.company', required=True, default=lambda self: self.env.company, index=True,
    )

    @api.model
    def _liwan_record_monitor(self, call, extension):
        """Write that the current user asked to listen to ``extension`` on ``call``, now."""
        if not extension.user_id:
            raise ApiError(422, 'invalid', self.env._('No employee holds this extension, so its calls cannot be monitored.'))
        with marked(self.env, {MONITOR_MARKER: {call.id}}):
            return self.create({
                'call_id': call.id, 'user_id': self.env.uid, 'agent_user_id': extension.user_id.id,
                'extension_id': extension.id,
            })

    @api.model_create_multi
    def create(self, vals_list):
        allowed = self.env.cr.precommit.data.get(MONITOR_MARKER, set())
        if any(vals.get('call_id') not in allowed for vals in vals_list):
            raise AccessError(APPEND_ONLY)
        return super().create(vals_list)

    def write(self, vals):
        raise AccessError(APPEND_ONLY)

    @api.ondelete(at_uninstall=False)
    def _liwan_keep_trail(self):
        raise AccessError(APPEND_ONLY)
