# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The bell row the readers of online orders get when the invoice of an online payment, or the credit note of its refund or
unpaid part, is not mailed for a reason only they can end: the customer has no address, or the PDF of the note is over the mail limit.

No sudo: the row is delivered through ``liwan.notify.service`` in the environment that mails the documents. The body names the
document and its company, not the customer. The row records that company (``record_company_id``) and shows only to a user who
still holds ``payments.orders.read`` there.
"""
from odoo import api, fields, models
from odoo.tools import html2plaintext

from odoo.addons.liwan_api.serializers.common import iso
from odoo.addons.liwan_payments.models.access_service import ORDERS_READ

KIND = 'payments.invoice_without_address'
TOO_LARGE_KIND = 'payments.document_too_large'
INVOICE_MODEL = 'account.move'
FEATURE = 'payments.enabled'
# The outcomes of the mail that ring, each with its kind and its text for each document it may answer.
NOTICES = {
    'no_address': (KIND, {
        'out_invoice': (
            'لم تُرسل الفاتورة «%(number)s» من «%(company)s» إلى العميل لأنه بلا بريد إلكتروني صالح. '
            'أضف بريده في بياناته لتصله الفاتورة.'
        ),
        'out_refund': (
            'لم يُرسل الإشعار الدائن «%(number)s» من «%(company)s» إلى العميل لأنه بلا بريد إلكتروني صالح. '
            'أضف بريده في بياناته ليصله الإشعار.'
        ),
    }),
    # An invoice goes as its pay link instead.
    'too_large': (TOO_LARGE_KIND, {
        'out_refund': (
            'لم يُرسل الإشعار الدائن «%(number)s» من «%(company)s» إلى العميل لأن ملفه أكبر من حد البريد، ولن يُرسل تلقائيًا. '
            'سلّمه للعميل بطريقة أخرى.'
        ),
    }),
}
KINDS = tuple(kind for kind, _bodies in NOTICES.values())


class LiwanPaymentsNotifyMessage(models.Model):
    _inherit = 'mail.message'

    liwan_notification_kind = fields.Selection(
        selection_add=[
            (KIND, 'Invoice or credit note of an online order without a customer address'),
            (TOO_LARGE_KIND, 'Credit note of an online order too large to mail'),
        ],
        ondelete=dict.fromkeys(KINDS, 'cascade'),
    )


class LiwanPaymentsNotifyTypes(models.AbstractModel):
    _inherit = 'liwan.notify.registry'

    @api.model
    def _liwan_notification_types(self):
        return (
            *super()._liwan_notification_types(),
            *({'kind': kind, 'owner': 'liwan_payments_notify', 'model': INVOICE_MODEL, 'feature_key': FEATURE} for kind in KINDS),
        )

    @api.model
    def _liwan_notify_visible_domain(self):
        domains = super()._liwan_notify_visible_domain()
        access = self.env['liwan.access.service']
        companies = self.env.companies.filtered(
            lambda company: access._liwan_has_capability(self.env.user, ORDERS_READ, company=company),
        )
        if companies:
            domains.append([
                ('mail_message_id.liwan_notification_kind', 'in', KINDS),
                ('mail_message_id.model', '=', INVOICE_MODEL),
                ('mail_message_id.record_company_id', 'in', companies.ids),
            ])
        return domains

    @api.model
    def _liwan_notify_dump(self, row, extra):
        message = row.mail_message_id
        if message.liwan_notification_kind in KINDS:
            return {
                'id': row.id,
                'kind': message.liwan_notification_kind,
                'title': html2plaintext(message.body).strip(),
                'created_at': iso(message.date),
                'is_read': bool(row.is_read),
            }
        return super()._liwan_notify_dump(row, extra)


class AccountMove(models.Model):
    _inherit = INVOICE_MODEL

    def _liwan_told_too_large(self):
        """Those of these documents whose readers were told that they are too large to mail."""
        told = self.env['mail.message'].search([
            ('model', '=', INVOICE_MODEL), ('res_id', 'in', self.ids), ('liwan_notification_kind', '=', TOO_LARGE_KIND),
        ])
        return self & self.browse(told.mapped('res_id'))

    def _liwan_tell_unmailed(self, code):
        """One bell row per reader of the online orders of this document's company about the outcome ``code`` of ``NOTICES``, once
        per document (a re-run adds none)."""
        self.ensure_one()
        kind, bodies = NOTICES[code]
        body = bodies[self.move_type] % {'number': self.name, 'company': self.company_id.name}
        for user in self.env['liwan.access.service']._liwan_users_with_capability(self.company_id, ORDERS_READ):
            self.env['liwan.notify.service']._liwan_deliver(
                INVOICE_MODEL, self.id, kind, user.partner_id, body, key=f'{kind}:{self.id}:{user.id}',
                values={'record_company_id': self.company_id.id},
            )
