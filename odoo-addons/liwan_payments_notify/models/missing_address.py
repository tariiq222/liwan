# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The bell row the readers of online orders get when the invoice of an online payment has no address to go to.

No sudo: the row is delivered through ``liwan.notify.service`` in the environment that mails the invoices. The body names the
invoice and not its customer. A row shows only to a user who still holds ``payments.orders.read``.
"""
from odoo import api, fields, models
from odoo.tools import html2plaintext

from odoo.addons.liwan_api.serializers.common import iso
from odoo.addons.liwan_payments.models.access_service import ORDERS_READ

KIND = 'payments.invoice_without_address'
INVOICE_MODEL = 'account.move'
FEATURE = 'payments.enabled'
BODY = 'لم تُرسل الفاتورة «%s» إلى العميل لأنه بلا بريد إلكتروني صالح. أضف بريده في بياناته لتصله الفاتورة.'


class LiwanPaymentsNotifyMessage(models.Model):
    _inherit = 'mail.message'

    liwan_notification_kind = fields.Selection(
        selection_add=[(KIND, 'Paid invoice without a customer address')], ondelete={KIND: 'cascade'},
    )


class LiwanPaymentsNotifyTypes(models.AbstractModel):
    _inherit = 'liwan.notify.registry'

    @api.model
    def _liwan_notification_types(self):
        return (
            *super()._liwan_notification_types(),
            {'kind': KIND, 'owner': 'liwan_payments_notify', 'model': INVOICE_MODEL, 'feature_key': FEATURE},
        )

    @api.model
    def _liwan_notify_visible_domain(self):
        domains = super()._liwan_notify_visible_domain()
        if self.env['liwan.access.service']._liwan_has_capability(self.env.user, ORDERS_READ):
            domains.append([
                ('mail_message_id.liwan_notification_kind', '=', KIND),
                ('mail_message_id.model', '=', INVOICE_MODEL),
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


class AccountMove(models.Model):
    _inherit = INVOICE_MODEL

    def _liwan_tell_missing_address(self):
        """One bell row per reader of the online orders of this invoice's company, once per invoice (a re-run adds none)."""
        self.ensure_one()
        for user in self.env['liwan.access.service']._liwan_users_with_capability(self.company_id, ORDERS_READ):
            self.env['liwan.notify.service']._liwan_deliver(
                INVOICE_MODEL, self.id, KIND, user.partner_id, BODY % self.name, key=f'{KIND}:{self.id}:{user.id}',
            )
