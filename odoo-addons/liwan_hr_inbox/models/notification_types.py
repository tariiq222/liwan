# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The bridge's notification kind in the liwan_notify registry (no sudo)."""
from odoo import api, models

from odoo.addons.liwan_api.serializers.common import iso
from odoo.addons.liwan_hr.models.notification_types import SHIFT_REQUEST_MODEL
from odoo.addons.liwan_inbox.models.constants import INBOX_FEATURE, TEAM_FEATURE

SHIFT_OUTCOME_KIND = 'inbox.shift_request_decided'


class LiwanHrInboxNotificationTypes(models.AbstractModel):
    _inherit = 'liwan.notify.registry'

    @api.model
    def _liwan_notification_types(self):
        return (
            *super()._liwan_notification_types(),
            {'kind': SHIFT_OUTCOME_KIND, 'owner': 'liwan_hr_inbox', 'model': SHIFT_REQUEST_MODEL, 'feature_key': 'hr.shifts'},
        )

    @api.model
    def _liwan_notify_visible_domain(self):
        """An outcome row is the requester's own, in their record rules, while the inbox and its team module are readable."""
        branches = super()._liwan_notify_visible_domain()
        readable = self.env['liwan.entitlement.service']._liwan_feature_read
        requests = self.env[SHIFT_REQUEST_MODEL]
        if not (readable(INBOX_FEATURE) and readable(TEAM_FEATURE) and requests.has_access('read')):
            return branches
        return [*branches, [
            ('mail_message_id.liwan_notification_kind', '=', SHIFT_OUTCOME_KIND),
            ('mail_message_id.model', '=', SHIFT_REQUEST_MODEL),
            ('mail_message_id.res_id', 'in', requests._search([('requested_by_id', '=', self.env.uid)])),
        ]]

    @api.model
    def _liwan_notify_dump(self, row, extra):
        message = row.mail_message_id
        if message.liwan_notification_kind != SHIFT_OUTCOME_KIND:
            return super()._liwan_notify_dump(row, extra)
        request = self.env[SHIFT_REQUEST_MODEL].browse(message.res_id)
        employee_id = request.employee_id.id
        users = self.env['liwan.inbox.agent']._liwan_hr_agent_user_ids([employee_id], request.company_id)
        return {
            'id': row.id,
            'kind': SHIFT_OUTCOME_KIND,
            'request_id': request.id,
            'user_id': users.get(employee_id),
            'title': message.subject or '',
            'outcome': request.state,
            'reason': request.rejection_reason or None,
            'created_at': iso(message.date),
            'is_read': bool(row.is_read),
        }
