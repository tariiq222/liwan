# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The Subscriptions application's notification kind in the liwan_notify registry.

No sudo here: a bell row shows only while its subscription is still readable by the caller, in the working company. A
recipient who lost ``subscriptions.read`` sees nothing.
"""
from odoo import api, models

from .access_service import READ
from odoo.addons.liwan_api.serializers.common import iso

KIND = 'subscriptions.notice'


class LiwanSubscriptionsNotificationTypes(models.AbstractModel):
    _inherit = 'liwan.notify.registry'

    @api.model
    def _liwan_notification_types(self):
        return (
            *super()._liwan_notification_types(),
            {'kind': KIND, 'owner': 'liwan_subscriptions', 'model': 'liwan.subscription', 'feature_key': 'subscriptions.enabled'},
        )

    @api.model
    def _liwan_notify_visible_domain(self):
        Subscription = self.env['liwan.subscription']
        allowed = self.env['liwan.access.service']._liwan_has_capability(self.env.user, READ) and Subscription.has_access('read')
        ids = Subscription._search([]) if allowed else []
        return [
            *super()._liwan_notify_visible_domain(),
            [
                ('mail_message_id.liwan_notification_kind', '=', KIND),
                ('mail_message_id.model', '=', 'liwan.subscription'),
                ('mail_message_id.res_id', 'in', ids),
            ],
        ]

    @api.model
    def _liwan_notify_dump(self, row, extra):
        message = row.mail_message_id
        if message.liwan_notification_kind == KIND:
            return {
                'id': row.id,
                'kind': KIND,
                'subscription_id': message.res_id,
                'event': message.liwan_subscriptions_event,
                'title': message.liwan_subscriptions_reference or '',
                'created_at': iso(message.date),
                'is_read': bool(row.is_read),
            }
        return super()._liwan_notify_dump(row, extra)
