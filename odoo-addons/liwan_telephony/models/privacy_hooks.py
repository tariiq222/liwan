# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models
from odoo.exceptions import AccessError
from odoo.fields import Domain

from odoo.addons.liwan_customers.models.privacy_hooks import (
    ACTION_ERASE,
    ACTION_RETAIN,
    refuse_incomplete,
)

OWNER = 'liwan_telephony'
CALL_KEY = 'telephony_calls'
SHARED_CALL_KEY = 'telephony_shared_calls'
MANAGE_CAPABILITY = 'telephony.manage'
READ_ALL_CAPABILITY = 'telephony.calls.read_all'
EXPORT_HEADER = (
    'id', 'linkedid', 'customer_id', 'direction', 'state', 'remote_number',
    'started_at', 'answered_at', 'ended_at', 'duration_seconds', 'recording_state',
    'line_id', 'queue_id', 'wait_seconds', 'abandoned',
)


def customers_with_numbers(env, numbers):
    """The customers, archived included, who have one of the E.164 ``numbers`` today, as ``env`` sees them."""
    return env['res.partner'].with_context(active_test=False).search([
        ('liwan_party', '=', True), ('phone_sanitized', 'in', sorted(numbers)),
    ])


def unlinked_call_domains(partners):
    """``(own, shared)``: the domains of the unlinked calls carrying a normalized phone number of ``partners``.

    Each party's calls stay within that party's own company (or any company when that party is tenant-wide shared,
    ``company_id=False``), so a parent and child belonging to different companies never cross-match unlinked calls.
    A call is ``shared``, and nobody's, when a customer outside ``partners`` (archived included) has the same number in
    the call's scope: that customer has no company, or the call's company. Every other call is the parties' ``own``.
    """
    held = {(party.phone_sanitized, party.company_id.id) for party in partners if party.phone_sanitized}
    holder_companies = {}
    for holder in customers_with_numbers(partners.env, {number for number, _company_id in held}) - partners:
        holder_companies.setdefault(holder.phone_sanitized, set()).add(holder.company_id.id)
    own, shared = Domain.FALSE, Domain.FALSE
    for number, company_id in sorted(held):
        calls = Domain('partner_id', '=', False) & Domain('remote_number', '=', number)
        if company_id:
            calls &= Domain('company_id', '=', company_id)
        others = holder_companies.get(number, set())
        taken = Domain.TRUE if False in others else Domain('company_id', 'in', sorted(others))
        shared |= calls & taken
        own |= calls & ~taken
    return own, shared


def call_domain(partners):
    """The calls linked to ``partners``, plus the unlinked calls that carry a phone number only they have.

    Unlinked calls match strictly when ``partner_id`` is unset, so a call explicitly linked to another customer who
    happens to share a phone number is never touched.
    """
    own, _shared = unlinked_call_domains(partners)
    return Domain('partner_id', 'in', partners.ids) | own


class LiwanTelephonyPrivacyHooks(models.AbstractModel):
    """What Telephony holds about a customer: calls linked to them and unlinked calls matching their normalized numbers.

    Erasing runs ``_liwan_anonymise`` on each matched call: it clears ``remote_number`` and ``partner_id``, marks
    ``anonymised_at``, preserves the call row and its append-only recording listen trail (``ondelete='restrict'``), and
    triggers the recording retention job so any audio file on the agent is deleted without waiting for retention expiry.

    An unlinked call whose number another customer has too belongs to nobody: it is neither exported nor erased. The
    preview always names such calls among what an erase does not cover, and counts them for a caller who reads the whole
    call log. Once one customer is left with the number, the call is that customer's.

    Reads and writes run as the caller. A caller without ``telephony.calls.read_all`` misses other users' calls and
    unlinked calls, so the privacy service marks ``telephony_calls`` incomplete; a caller who can read the calls but
    lacks ``telephony.manage`` is refused with 409 ``erase_incomplete`` before any hook writes.
    """
    _inherit = 'liwan.customers.privacy.hooks'

    @api.model
    def _liwan_subject_coverage(self):
        return {
            **super()._liwan_subject_coverage(),
            CALL_KEY: ('liwan.telephony.call', call_domain),
            SHARED_CALL_KEY: ('liwan.telephony.call', self._liwan_shared_call_domain),
        }

    @api.model
    def _liwan_search_calls(self, domain):
        """The calls of ``domain`` visible to the caller; none when the caller holds no read ACL."""
        try:
            return self.env['liwan.telephony.call'].search(domain)
        except AccessError:
            return self.env['liwan.telephony.call']

    @api.model
    def _liwan_telephony_calls(self, partners):
        return self._liwan_search_calls(call_domain(partners))

    @api.model
    def _liwan_subject_not_covered(self):
        return [*super()._liwan_subject_not_covered(), SHARED_CALL_KEY]

    @api.model
    def _liwan_shared_calls(self, partners):
        """The shared calls in the companies whose whole call log the caller reads: a caller who sees only their own
        calls would get a partial count that looks like all of them."""
        _own, shared = unlinked_call_domains(partners)
        companies = self.env['liwan.access.service']._liwan_operation_capability_company_ids(READ_ALL_CAPABILITY)
        return self._liwan_search_calls(shared & Domain('company_id', 'in', companies))

    @api.model
    def _liwan_shared_call_domain(self, partners):
        """The shared calls the preview counts, and only those: they are not the parties' data, so one the caller
        cannot reach never makes the erase incomplete."""
        return [('id', 'in', self._liwan_shared_calls(partners).ids)]

    @api.model
    def _liwan_subject_export(self, partners):
        calls = self._liwan_telephony_calls(partners)
        return [
            *super()._liwan_subject_export(partners),
            {
                'key': CALL_KEY, 'title': 'Telephony calls', 'header': list(EXPORT_HEADER),
                'rows': [
                    [
                        call.id, call.linkedid, call.partner_id.id or None, call.direction, call.state,
                        call.remote_number or None, call.started_at, call.answered_at, call.ended_at,
                        call.duration_seconds, call.recording_state,
                        call.line_id.id or None, call.queue_id.id or None,
                        call.wait_seconds if call.queue_id else None, call.abandoned,
                    ]
                    for call in calls
                ],
            },
        ]

    @api.model
    def _liwan_subject_erase_preview(self, partners):
        items = [
            *super()._liwan_subject_erase_preview(partners),
            {
                'key': CALL_KEY, 'owner': OWNER, 'action': ACTION_ERASE,
                'count': len(self._liwan_telephony_calls(partners)),
            },
        ]
        shared = self._liwan_shared_calls(partners)
        if shared:
            items.append({'key': SHARED_CALL_KEY, 'owner': OWNER, 'action': ACTION_RETAIN, 'count': len(shared)})
        return items

    @api.model
    def _liwan_subject_erase(self, partners):
        # Resolve matched calls before super() clears the parties' phone numbers, and verify write reach before any
        # other hook mutates data so a refusal leaves nothing changed.
        calls = self._liwan_telephony_calls(partners)
        service = self.env['liwan.access.service']
        if calls and not all(
            service._liwan_has_capability(self.env.user, MANAGE_CAPABILITY, company=company)
            for company in calls.company_id
        ):
            refuse_incomplete([{'key': CALL_KEY, 'owner': OWNER, 'reason': 'caller_cannot_reach_all_records'}])
        counts = super()._liwan_subject_erase(partners)
        calls._liwan_anonymise()
        return {**counts, CALL_KEY: len(calls)}
