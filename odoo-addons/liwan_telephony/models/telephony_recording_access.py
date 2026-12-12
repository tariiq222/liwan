# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Who listened to which recording, and when.

A read-only audit the customer can show: the record is written by the route that hands out the signed link, never by a
user, and it is never edited or deleted (design 4.4 and section 11.1). The model enforces that itself, so an elevated
environment cannot rewrite the trail either.
"""
from odoo import api, fields, models
from odoo.exceptions import AccessError

from odoo.addons.liwan_core.models.protected_write import marked
from odoo.addons.liwan_telephony.models.telephony_call import TERMINAL_STATES

# Holds the ids of the calls whose listen is being recorded: no other create of this model is accepted.
LISTEN_MARKER = 'liwan_telephony.recording_listen'
APPEND_ONLY = 'A recording access entry is written by the recording link and is never changed or deleted.'


def recording_finished(call):
    """A premature ready event grants no recording access while any call is still active."""
    return bool(call.state in TERMINAL_STATES and call.ended_at and not call.anonymised_at)


class LiwanTelephonyRecordingAccess(models.Model):
    _name = 'liwan.telephony.recording.access'
    _description = 'Telephony recording access'
    _liwan_scope = 'company'
    _check_company_auto = True
    _order = 'listened_at desc, id desc'

    call_id = fields.Many2one(
        'liwan.telephony.call', required=True, index=True, ondelete='restrict', check_company=True,
    )
    user_id = fields.Many2one('res.users', required=True, index=True, ondelete='restrict')
    listened_at = fields.Datetime(required=True, default=fields.Datetime.now, readonly=True)
    company_id = fields.Many2one(
        'res.company', required=True, default=lambda self: self.env.company, index=True,
    )

    @api.model
    def _liwan_record_listen(self, call):
        """Write that the current user was handed a link to ``call``'s recording, now."""
        with marked(self.env, {LISTEN_MARKER: {call.id}}):
            return self.create({'call_id': call.id, 'user_id': self.env.uid})

    @api.model_create_multi
    def create(self, vals_list):
        allowed = self.env.cr.precommit.data.get(LISTEN_MARKER, set())
        if any(vals.get('call_id') not in allowed for vals in vals_list):
            raise AccessError(APPEND_ONLY)
        return super().create(vals_list)

    def write(self, vals):
        raise AccessError(APPEND_ONLY)

    @api.ondelete(at_uninstall=False)
    def _liwan_keep_trail(self):
        raise AccessError(APPEND_ONLY)
