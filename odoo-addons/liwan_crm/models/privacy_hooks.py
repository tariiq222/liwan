# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

from .crm_lead import PROPERTIES_FIELD
from odoo.addons.liwan_customers.models.privacy_hooks import (
    ACTION_ERASE,
    ERASED_NAME,
    refuse_incomplete,
)

# The copy of the person a lead and a call keep next to the link to the customer. Stock copies the address, the job
# position and the website from the customer when the link is set and never clears them when the customer changes.
LEAD_PERSONAL_FIELDS = (
    'partner_name', 'contact_name', 'email_from', 'phone', 'email_cc', 'street', 'street2', 'city', 'zip', 'state_id',
    'country_id', 'function', 'website',
)
INTAKE_DIGEST_FIELD = 'liwan_intake_digest'
CALL_PERSONAL_FIELDS = ('partner_phone', 'email_from')
OWNER = 'liwan_crm'
LEAD_KEY = 'crm_leads'
CALL_KEY = 'crm_calls'


def lead_domain(partners):
    """The opportunities linked to the parties."""
    return [('partner_id', 'in', partners.ids)]


def call_domain(partners):
    """The calls linked to the parties, directly or through an opportunity of theirs."""
    return ['|', ('partner_id', 'in', partners.ids), ('opportunity_id.partner_id', 'in', partners.ids)]


class LiwanCrmPrivacyHooks(models.AbstractModel):
    """What CRM holds about a customer: the opportunities and calls linked to it. Erasing replaces the copied name with
    the erase placeholder, clears the phone, the emails, the address, the job position, the website and the company
    custom values, and keeps the commercial facts (stage, package, prices, outcome) and the link to the customer.

    It runs as the caller, so it reaches what the ACLs and record rules show them in every company of the session,
    the current one or not. The service compares that with what exists, through the domains declared in
    ``_liwan_subject_coverage``, and the preview then says ``complete: false``. An erase is refused (409
    ``erase_incomplete``) before any hook writes when the caller reads an opportunity or a call they may not change.
    """
    _inherit = 'liwan.customers.privacy.hooks'

    @api.model
    def _liwan_subject_coverage(self):
        return {
            **super()._liwan_subject_coverage(),
            LEAD_KEY: ('crm.lead', lead_domain),
            CALL_KEY: ('crm.phonecall', call_domain),
        }

    @api.model
    def _liwan_crm_subject(self, partners):
        """``(leads, calls)`` linked to the parties, archived ones included, as the caller reaches them; none of a model
        with no read ACL (the service then finds a difference and says ``complete: false``). The ACL and the rules, not
        ``crm.leads.read`` in the current company: a session also reads the companies where the caller holds it."""
        leads, calls = self.env['crm.lead'], self.env['crm.phonecall']
        if not leads.has_access('read'):
            # The call domain goes through the opportunity, so without that ACL no call is reached either.
            return leads, calls
        leads = leads.with_context(active_test=False).search(lead_domain(partners))
        if calls.has_access('read'):
            calls = calls.with_context(active_test=False).search(call_domain(partners))
        return leads, calls

    @api.model
    def _liwan_subject_export(self, partners):
        leads, calls = self._liwan_crm_subject(partners)
        return [
            *super()._liwan_subject_export(partners),
            {
                'key': LEAD_KEY, 'title': 'CRM opportunities',
                'header': ['id', 'name', 'customer_id', 'partner_name', 'contact_name', 'email', 'phone', 'email_cc',
                           'street', 'street2', 'city', 'zip', 'state', 'country', 'function', 'website', 'stage',
                           'active', 'created'],
                'rows': [
                    [lead.id, lead.name, lead.partner_id.id, lead.partner_name, lead.contact_name, lead.email_from,
                     lead.phone, lead.email_cc, lead.street, lead.street2, lead.city, lead.zip, lead.state_id.name,
                     lead.country_id.name, lead.function, lead.website, lead.stage_id.name, lead.active,
                     lead.create_date]
                    for lead in leads
                ],
            },
            {
                'key': CALL_KEY, 'title': 'CRM calls',
                'header': ['id', 'summary', 'customer_id', 'opportunity_id', 'phone', 'email', 'date', 'duration',
                           'outcome'],
                'rows': [
                    [call.id, call.name, call.partner_id.id, call.opportunity_id.id, call.partner_phone,
                     call.email_from, call.date, call.duration, call.liwan_outcome_id.name]
                    for call in calls
                ],
            },
        ]

    @api.model
    def _liwan_subject_erase_preview(self, partners):
        leads, calls = self._liwan_crm_subject(partners)
        return [
            *super()._liwan_subject_erase_preview(partners),
            {'key': LEAD_KEY, 'owner': OWNER, 'action': ACTION_ERASE, 'count': len(leads)},
            {'key': CALL_KEY, 'owner': OWNER, 'action': ACTION_ERASE, 'count': len(calls)},
        ]

    @api.model
    def _liwan_subject_erase(self, partners):
        leads, calls = self._liwan_crm_subject(partners)
        incomplete = [
            {'key': key, 'owner': OWNER, 'reason': 'caller_cannot_reach_all_records'}
            for key, records in ((LEAD_KEY, leads), (CALL_KEY, calls))
            if records and not records.has_access('write')
        ]
        if incomplete:
            # Before the writes of any other hook: a refusal leaves nothing changed.
            refuse_incomplete(incomplete)
        counts = super()._liwan_subject_erase(partners)
        # No tracking: a tracked write would copy the old values into a new message. ``crm.lead.name`` is required and
        # the create paths copy the contact name into it, so it takes the placeholder of the customer erase instead.
        # The digest of the last intake submission is a hash of text that holds the person's name, email and phone.
        cleared = {name: False for name in (*LEAD_PERSONAL_FIELDS, INTAKE_DIGEST_FIELD)}
        for lead in leads:
            lead.with_context(tracking_disable=True).write({
                **cleared, 'name': ERASED_NAME % lead.id, PROPERTIES_FIELD: False,
            })
        calls.with_context(tracking_disable=True).write({name: False for name in CALL_PERSONAL_FIELDS})
        return {**counts, LEAD_KEY: len(leads), CALL_KEY: len(calls)}
