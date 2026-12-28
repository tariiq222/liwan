# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The queue notification kind: a visitor has been waiting too long.

The bell row is owned by ``liwan_notify``; the application declares the kind and lists its rows only for a user who
manages the queue settings of the branch.
"""
from odoo import api, models

from .access_service import SETTINGS_MANAGE
from .mail_message import LONG_WAIT_KIND
from odoo.addons.liwan_api.serializers.common import iso

QUEUE_MODEL = 'liwan.queue.queue'


class LiwanQueueNotificationTypes(models.AbstractModel):
    _inherit = 'liwan.notify.registry'

    @api.model
    def _liwan_notification_types(self):
        return (
            *super()._liwan_notification_types(),
            {'kind': LONG_WAIT_KIND, 'owner': 'liwan_queue', 'model': QUEUE_MODEL, 'feature_key': 'queue.enabled'},
        )

    @api.model
    def _liwan_notify_visible_domain(self):
        access = self.env['liwan.access.service']
        managed = self.env.companies.filtered(
            lambda company: SETTINGS_MANAGE in access._liwan_capability_keys(self.env.user, company=company),
        )
        queues = (
            self.env[QUEUE_MODEL].with_context(active_test=False).search([('company_id', 'in', managed.ids)]).ids
            if managed else []
        )
        return [
            *super()._liwan_notify_visible_domain(),
            [
                ('mail_message_id.liwan_notification_kind', '=', LONG_WAIT_KIND),
                ('mail_message_id.model', '=', QUEUE_MODEL),
                ('mail_message_id.res_id', 'in', queues),
            ],
        ]

    @api.model
    def _liwan_notify_dump(self, row, extra):
        message = row.mail_message_id
        if message.liwan_notification_kind == LONG_WAIT_KIND:
            return {
                'id': row.id,
                'kind': LONG_WAIT_KIND,
                'queue_id': message.res_id,
                'title': message.subject or '',
                'created_at': iso(message.date),
                'is_read': bool(row.is_read),
                'href': '/queue/board',
            }
        return super()._liwan_notify_dump(row, extra)
