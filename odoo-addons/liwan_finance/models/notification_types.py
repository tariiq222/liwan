# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The Finance application's notification kind in the liwan_notify registry (no sudo)."""
from odoo import api, fields, models
from odoo.tools import html2plaintext

from odoo.addons.liwan_api.serializers.common import iso

JOURNAL_MODEL = 'account.journal'
CERTIFICATE_EXPIRING = 'finance.zatca_certificate_expiring'
READ_KEY = 'finance.zatca.read'


class LiwanFinanceMailMessage(models.Model):
    _inherit = 'mail.message'

    # A bell row points at the sales journal through ``res_id`` and keeps the journal name in ``subject``.
    liwan_notification_kind = fields.Selection(selection_add=[
        (CERTIFICATE_EXPIRING, 'ZATCA production certificate about to expire'),
    ])


class LiwanFinanceNotificationTypes(models.AbstractModel):
    _inherit = 'liwan.notify.registry'

    @api.model
    def _liwan_notification_types(self):
        return (
            *super()._liwan_notification_types(),
            {'kind': CERTIFICATE_EXPIRING, 'owner': 'liwan_finance', 'model': JOURNAL_MODEL, 'feature_key': 'finance.enabled'},
        )

    @api.model
    def _liwan_notify_visible_domain(self):
        Journal = self.env[JOURNAL_MODEL]
        allowed = self.env['liwan.access.service']._liwan_has_capability(self.env.user, READ_KEY) and Journal.has_access('read')
        # An expiry row is anchored on the journal: the caller's own record rules decide which journals they read.
        journal_ids = Journal.with_context(active_test=False)._search([('type', '=', 'sale')]) if allowed else []
        return [
            *super()._liwan_notify_visible_domain(),
            [
                ('mail_message_id.liwan_notification_kind', '=', CERTIFICATE_EXPIRING),
                ('mail_message_id.model', '=', JOURNAL_MODEL),
                ('mail_message_id.res_id', 'in', journal_ids),
            ],
        ]

    @api.model
    def _liwan_notify_dump(self, row, extra):
        message = row.mail_message_id
        if message.liwan_notification_kind == CERTIFICATE_EXPIRING:
            return {
                'id': row.id,
                'kind': CERTIFICATE_EXPIRING,
                'journal_id': message.res_id,
                'title': message.subject or '',
                'body': html2plaintext(message.body).strip(),
                'created_at': iso(message.date),
                'is_read': bool(row.is_read),
            }
        return super()._liwan_notify_dump(row, extra)
