# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The Finance application's notification kind in the liwan_notify registry (no sudo)."""
from odoo import api, fields, models
from odoo.tools import html2plaintext

from odoo.addons.liwan_api.serializers.common import iso

JOURNAL_MODEL = 'account.journal'
CERTIFICATE_EXPIRING = 'finance.zatca_certificate_expiring'
READ_KEY = 'finance.zatca.read'
HELD = 'finance.recurring_held'
MOVE = 'account.move'
DOCUMENTS = {'entry': 'entry', 'in_invoice': 'vendor_bill', 'out_invoice': 'customer_invoice'}


def notify_hold(move, detail):
    company = move.company_id
    family = 'entries' if move.move_type == 'entry' else 'invoices'
    users = move.env['liwan.access.service'].with_company(company)._liwan_users_with_capability(company, f'finance.{family}.post')
    author = move.liwan_recurring_author_id
    if author.active and company in author.company_ids:
        users |= author
    for partner in users.partner_id:
        local = move.with_context(lang=partner.lang)
        reasons = dict(local.fields_get(['liwan_hold_reason'], ['selection'])['liwan_hold_reason']['selection'])
        title = move.name if move.name and move.name != '/' else local.env._('Draft')
        text = local.env._('Scheduled posting held: %(document)s (%(date)s). %(reason)s',
                           document=title, date=move.date, reason=reasons[move.liwan_hold_reason])
        if detail and move.liwan_hold_reason == 'posting_failed':
            text = f'{text} {detail}'
        move.env['liwan.notify.service'].with_company(company)._liwan_deliver(
            MOVE, move.id, HELD, partner, text, key=f'{HELD}:{move.id}:{partner.id}', values={'subject': title}, replace=True,
        )


class LiwanFinanceMailMessage(models.Model):
    _inherit = 'mail.message'

    # A bell row points at the sales journal through ``res_id`` and keeps the journal name in ``subject``.
    liwan_notification_kind = fields.Selection(selection_add=[
        (CERTIFICATE_EXPIRING, 'ZATCA production certificate about to expire'),
        (HELD, 'Scheduled posting held'),
    ])


class LiwanFinanceNotificationTypes(models.AbstractModel):
    _inherit = 'liwan.notify.registry'

    @api.model
    def _liwan_notification_types(self):
        return (
            *super()._liwan_notification_types(),
            {'kind': CERTIFICATE_EXPIRING, 'owner': 'liwan_finance', 'model': JOURNAL_MODEL, 'feature_key': 'finance.enabled'},
            {'kind': HELD, 'owner': 'liwan_finance', 'model': MOVE, 'feature_key': 'finance.enabled'},
        )

    @api.model
    def _liwan_notify_visible_domain(self):
        Journal = self.env[JOURNAL_MODEL]
        allowed = self.env['liwan.access.service']._liwan_has_capability(self.env.user, READ_KEY) and Journal.has_access('read')
        # An expiry row is anchored on the journal: the caller's own record rules decide which journals they read.
        journal_ids = Journal.with_context(active_test=False)._search([('type', '=', 'sale')]) if allowed else []
        domains = []
        if self.env[MOVE].has_access('read'):
            for family, types in [('entries', ['entry']), ('invoices', ['out_invoice', 'in_invoice'])]:
                companies = self.env.companies.filtered(lambda company, family=family: self.env['liwan.access.service']._liwan_has_capability(
                    self.env.user, f'finance.{family}.read', company=company,
                ))
                if companies:
                    ids = self.env[MOVE]._search([('move_type', 'in', types), ('company_id', 'in', companies.ids)])
                    domains.append([('mail_message_id.liwan_notification_kind', '=', HELD),
                                    ('mail_message_id.model', '=', MOVE), ('mail_message_id.res_id', 'in', ids)])
        return [
            *super()._liwan_notify_visible_domain(),
            *domains,
            [
                ('mail_message_id.liwan_notification_kind', '=', CERTIFICATE_EXPIRING),
                ('mail_message_id.model', '=', JOURNAL_MODEL),
                ('mail_message_id.res_id', 'in', journal_ids),
            ],
        ]

    @api.model
    def _liwan_notify_dump(self, row, extra):
        message = row.mail_message_id
        if message.liwan_notification_kind == HELD:
            move = self.env[MOVE].browse(message.res_id)
            return {'id': row.id, 'kind': HELD, 'move_id': move.id, 'document': DOCUMENTS[move.move_type],
                    'title': message.subject or '', 'body': html2plaintext(message.body).strip(),
                    'created_at': iso(message.date), 'is_read': bool(row.is_read)}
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
