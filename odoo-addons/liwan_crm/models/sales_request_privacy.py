# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Sales snapshots join customer privacy export and erasure, including unlinked conflicts."""
from odoo import api, models
from odoo.exceptions import ConcurrencyError
from odoo.fields import Domain

from odoo.addons.liwan_customers.models.privacy_hooks import (
    ACTION_ERASE,
    refuse_incomplete,
)

KEY = 'crm_sales_requests'
MODEL = 'liwan.crm.sales.request'
REQUEST_RACE = 'a sales request arrived during privacy erasure; replay the request'
OWNER = 'liwan_crm'
EXPORT_FIELDS = (
    'request_id', 'kind', 'registration_name', 'registration_email', 'registration_phone', 'registration_company',
    'request_company', 'activity', 'contact', 'contact_name', 'contact_mobile',
)


def sales_request_domain(partners):
    phones = [phone for phone in partners.mapped('phone_sanitized') if phone]
    emails = [email for email in partners.mapped('email_normalized') if email]
    return Domain.OR([
        [('lead_id.partner_id', 'in', partners.ids)], [('registration_phone', 'in', phones)],
        [('registration_email', 'in', emails)], [('contact_mobile', 'in', phones)],
    ])


class LiwanCrmSalesRequestPrivacy(models.AbstractModel):
    _inherit = 'liwan.customers.privacy.hooks'

    @api.model
    def _liwan_subject_coverage(self):
        return {**super()._liwan_subject_coverage(), KEY: (MODEL, sales_request_domain)}

    @api.model
    def _liwan_sales_subject(self, partners):
        rows = self.env[MODEL]
        if not rows.has_access('read') or not self.env['crm.lead'].has_access('read'):
            return rows
        return rows.search(sales_request_domain(partners))

    @api.model
    def _liwan_sales_scopes(self, rows, partners):
        phones = set(partners.mapped('phone_sanitized')) - {False, ''}
        emails = set(partners.mapped('email_normalized')) - {False, ''}
        scopes = {}
        for row in rows:
            if row.lead_id.partner_id in partners:
                allowed = set(EXPORT_FIELDS) - {'contact_name', 'contact_mobile'}
            else:
                allowed = set()
                if row.registration_phone in phones:
                    allowed.add('registration_phone')
                if row.registration_email in emails:
                    allowed.add('registration_email')
            if row.contact_mobile in phones:
                allowed |= {'contact_name', 'contact_mobile'}
            scopes[row.id] = allowed
        return scopes

    @api.model
    def _liwan_subject_export(self, partners):
        rows = self._liwan_sales_subject(partners)
        scopes = self._liwan_sales_scopes(rows, partners)
        return [*super()._liwan_subject_export(partners), {
            'key': KEY, 'title': 'CRM sales requests', 'header': list(EXPORT_FIELDS),
            'rows': [[(row[field] or '') if field in scopes[row.id] else '' for field in EXPORT_FIELDS] for row in rows],
        }]

    @api.model
    def _liwan_subject_erase_preview(self, partners):
        return [*super()._liwan_subject_erase_preview(partners), {
            'key': KEY, 'owner': OWNER, 'action': ACTION_ERASE, 'count': len(self._liwan_sales_subject(partners)),
        }]

    @api.model
    def _liwan_subject_erase(self, partners):
        domain = sales_request_domain(partners)
        rows = self._liwan_sales_subject(partners)
        if rows and not rows.has_access('unlink'):
            refuse_incomplete([{'key': KEY, 'owner': OWNER, 'reason': 'caller_cannot_reach_all_records'}])
        scopes = self._liwan_sales_scopes(rows, partners)
        owned = rows.filtered(lambda row: row.lead_id.partner_id in partners)
        partial = rows - owned
        if partial and not partial.has_access('write'):
            refuse_incomplete([{'key': KEY, 'owner': OWNER, 'reason': 'caller_cannot_reach_all_records'}])
        counts = super()._liwan_subject_erase(partners)
        # The CRM hook wrote and locked linked leads. Detect a new request outside our REPEATABLE READ snapshot.
        if self.env[MODEL].has_access('read') and self.env['crm.lead'].has_access('read'):
            with self.env.registry.cursor() as cr:
                fresh = api.Environment(cr, self.env.uid, self.env.context)[MODEL].search(domain).ids
            if set(fresh) - set(rows.ids):
                raise ConcurrencyError(REQUEST_RACE)
        for row in partial:
            row._liwan_redact_contact({field: False for field in scopes[row.id]})
        owned.unlink()
        return {**counts, KEY: len(rows)}
