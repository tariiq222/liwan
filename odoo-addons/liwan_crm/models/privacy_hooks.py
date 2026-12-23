# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models
from odoo.exceptions import ConcurrencyError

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
REFERENCE_KEY = 'crm_lead_references'
REFERENCE_RACE = 'a reference was stored on a lead of the customer after this snapshot opened; the request is replayed'


def lead_domain(partners):
    """The opportunities linked to the parties."""
    return [('partner_id', 'in', partners.ids)]


def call_domain(partners):
    """The calls linked to the parties, directly or through an opportunity of theirs."""
    return ['|', ('partner_id', 'in', partners.ids), ('opportunity_id.partner_id', 'in', partners.ids)]


def reference_domain(partners):
    """The external records attached to the opportunities of the parties."""
    return [('lead_id.partner_id', 'in', partners.ids)]


class LiwanCrmPrivacyHooks(models.AbstractModel):
    """What CRM holds about a customer: the opportunities and calls linked to it, and the lead references of those
    opportunities. Erasing replaces the copied name with the erase placeholder, clears the phone, the emails, the
    address, the job position, the website and the company custom values, and keeps the commercial facts (stage,
    package, prices, outcome) and the link to the customer. A reference is the text of another system, so it is deleted.

    It runs as the caller, so it reaches what the ACLs and record rules show them in every company of the session,
    the current one or not. The service compares that with what exists, through the domains declared in
    ``_liwan_subject_coverage``, and the preview then says ``complete: false``. An erase is refused (409
    ``erase_incomplete``) before any hook writes when the caller reads an opportunity or a call they may not change, or
    a reference they may not delete.
    """
    _inherit = 'liwan.customers.privacy.hooks'

    @api.model
    def _liwan_subject_coverage(self):
        return {
            **super()._liwan_subject_coverage(),
            LEAD_KEY: ('crm.lead', lead_domain),
            CALL_KEY: ('crm.phonecall', call_domain),
            REFERENCE_KEY: ('liwan.crm.lead.reference', reference_domain),
        }

    @api.model
    def _liwan_crm_subject(self, partners):
        """``(leads, calls, references)`` linked to the parties, those of archived records included, as the caller
        reaches them; none of a model with no read ACL (the service then finds a difference and says
        ``complete: false``). The ACL and the rules, not ``crm.leads.read`` in the current company: a session also reads
        the companies where the caller holds it."""
        leads, calls = self.env['crm.lead'], self.env['crm.phonecall']
        references = self.env['liwan.crm.lead.reference']
        if not leads.has_access('read'):
            # Calls and references are reached through the opportunity, so without that ACL neither is.
            return leads, calls, references
        leads = leads.with_context(active_test=False).search(lead_domain(partners))
        if calls.has_access('read'):
            calls = calls.with_context(active_test=False).search(call_domain(partners))
        if references.has_access('read'):
            references = references.search([('lead_id', 'in', leads.ids)])
        return leads, calls, references

    @api.model
    def _liwan_subject_export(self, partners):
        leads, calls, references = self._liwan_crm_subject(partners)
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
            {
                'key': REFERENCE_KEY, 'title': 'CRM lead references',
                'header': ['id', 'lead_id', 'kind', 'external_id', 'title', 'state', 'detail', 'url', 'expires_at',
                           'reported_at'],
                'rows': [
                    [reference.id, reference.lead_id.id, reference.kind, reference.external_id, reference.title,
                     reference.state, reference.detail, reference.url, reference.expires_at, reference.reported_at]
                    for reference in references
                ],
            },
        ]

    @api.model
    def _liwan_subject_erase_preview(self, partners):
        leads, calls, references = self._liwan_crm_subject(partners)
        return [
            *super()._liwan_subject_erase_preview(partners),
            {'key': LEAD_KEY, 'owner': OWNER, 'action': ACTION_ERASE, 'count': len(leads)},
            {'key': CALL_KEY, 'owner': OWNER, 'action': ACTION_ERASE, 'count': len(calls)},
            {'key': REFERENCE_KEY, 'owner': OWNER, 'action': ACTION_ERASE, 'count': len(references)},
        ]

    @api.model
    def _liwan_refuse_unseen_references(self, leads, references):
        """Replay the erase when an integration key stored a reference on ``leads`` that this snapshot cannot see.

        A first reference is an insert, which does not conflict with the erase at REPEATABLE READ and would survive it.
        Call it after every lead was written: the writes, flushed here, hold the rows a first reference locks, so one
        still running has committed by now and a later one fails (``liwan.crm.lead.reference._liwan_report``). A cursor
        of its own (a new snapshot, the same user and context, so the same ACLs and rules) then sees every reference
        there is. ``ConcurrencyError`` makes Odoo's ``retrying`` replay the request in a snapshot that sees them too.
        """
        if not leads:
            return
        leads.flush_recordset()
        with self.env.registry.cursor() as cr:
            fresh = api.Environment(cr, self.env.uid, self.env.context)['liwan.crm.lead.reference']
            stored = fresh.search([('lead_id', 'in', leads.ids)]).ids
        if set(stored) - set(references.ids):
            raise ConcurrencyError(REFERENCE_RACE)

    @api.model
    def _liwan_subject_erase(self, partners):
        leads, calls, references = self._liwan_crm_subject(partners)
        incomplete = [
            {'key': key, 'owner': OWNER, 'reason': 'caller_cannot_reach_all_records'}
            for key, records, operation in (
                (LEAD_KEY, leads, 'write'), (CALL_KEY, calls, 'write'), (REFERENCE_KEY, references, 'unlink'),
            )
            if records and not records.has_access(operation)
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
        self._liwan_refuse_unseen_references(leads, references)
        calls.with_context(tracking_disable=True).write({name: False for name in CALL_PERSONAL_FIELDS})
        references.unlink()
        return {**counts, LEAD_KEY: len(leads), CALL_KEY: len(calls), REFERENCE_KEY: len(references)}
