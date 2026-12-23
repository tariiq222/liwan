# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The bell row a tenant's integrations managers get when an outbound event endpoint is disabled after repeated failures.

No sudo: the hook runs in the environment of the delivery run that disabled the endpoint, which reads the managers through
the access service and delivers through ``liwan.notify.service``. The body names the endpoint and carries no URL and no secret.
A row shows only to a user who still holds ``integrations.manage``.
"""
from odoo import api, fields, models
from odoo.tools import html2plaintext

from odoo.addons.liwan_api.serializers.common import iso
from odoo.addons.liwan_integrations_sa.models.constants import FEATURE, MANAGE

KIND = 'integrations.endpoint_disabled'
ENDPOINT_MODEL = 'liwan.integration.endpoint'
BODY = (
    'تم تعطيل نقطة الأحداث «%s» بعد فشل متكرر في التسليم. يمكنك إعادة تفعيلها من صفحة إعدادات الربط.'
)


class LiwanIntegrationsEndpointMessage(models.Model):
    _inherit = 'mail.message'

    liwan_notification_kind = fields.Selection(
        selection_add=[(KIND, 'Integration endpoint disabled')], ondelete={KIND: 'cascade'},
    )


class LiwanIntegrationsEndpointTypes(models.AbstractModel):
    _inherit = 'liwan.notify.registry'

    @api.model
    def _liwan_notification_types(self):
        return (
            *super()._liwan_notification_types(),
            {'kind': KIND, 'owner': 'liwan_integrations_notify', 'model': ENDPOINT_MODEL, 'feature_key': FEATURE},
        )

    @api.model
    def _liwan_notify_visible_domain(self):
        domains = super()._liwan_notify_visible_domain()
        if self.env['liwan.access.service']._liwan_has_capability(self.env.user, MANAGE):
            domains.append([
                ('mail_message_id.liwan_notification_kind', '=', KIND),
                ('mail_message_id.model', '=', ENDPOINT_MODEL),
            ])
        return domains

    @api.model
    def _liwan_notify_dump(self, row, extra):
        message = row.mail_message_id
        if message.liwan_notification_kind == KIND:
            return {
                'id': row.id,
                'kind': KIND,
                'title': html2plaintext(message.body).strip(),
                'created_at': iso(message.date),
                'is_read': bool(row.is_read),
            }
        return super()._liwan_notify_dump(row, extra)


class LiwanIntegrationsEndpointDisabled(models.Model):
    _inherit = ENDPOINT_MODEL

    def _liwan_notify_endpoint_disabled(self):
        """One bell row per active manager of the endpoint's company, once per disabling and manager (a re-run adds none)."""
        super()._liwan_notify_endpoint_disabled()
        access = self.env['liwan.access.service']
        notify = self.env['liwan.notify.service']
        for endpoint in self:
            stamp = fields.Datetime.to_datetime(endpoint.disabled_at).isoformat()
            for user in access._liwan_users_with_capability(endpoint.company_id, MANAGE):
                notify._liwan_deliver(
                    ENDPOINT_MODEL, endpoint.id, KIND, user.partner_id, BODY % endpoint.name,
                    key=f'{KIND}:{endpoint.id}:{stamp}:{user.id}',
                )
