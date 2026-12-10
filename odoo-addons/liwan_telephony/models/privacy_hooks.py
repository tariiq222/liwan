# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models
from odoo.exceptions import AccessError
from odoo.fields import Domain

from odoo.addons.liwan_customers.models.privacy_hooks import (
    ACTION_ERASE,
    refuse_incomplete,
)

OWNER = 'liwan_telephony'
CALL_KEY = 'telephony_calls'
MANAGE_CAPABILITY = 'telephony.manage'
EXPORT_HEADER = (
    'id', 'linkedid', 'customer_id', 'direction', 'state', 'remote_number',
    'started_at', 'answered_at', 'ended_at', 'duration_seconds', 'recording_state',
    'line_id', 'queue_id', 'wait_seconds', 'abandoned',
)


def call_domain(partners):
    """The calls linked to ``partners``, plus unlinked calls carrying one of their normalized phone numbers.

    Unlinked calls match strictly when ``partner_id`` is unset, so a call explicitly linked to another customer who
    happens to share a phone number is never touched. Each party's unlinked-number clause stays within that party's
    own company (or any company when that party is tenant-wide shared, ``company_id=False``), so a parent and child
    belonging to different companies never cross-match unlinked calls.
    """
    domain = Domain('partner_id', 'in', partners.ids)
    numbers_by_company = {}
    for partner in partners:
        if partner.phone_sanitized:
            numbers_by_company.setdefault(partner.company_id.id or False, set()).add(partner.phone_sanitized)
    for company_id, numbers in sorted(numbers_by_company.items(), key=lambda item: item[0] or 0):
        unlinked = Domain('partner_id', '=', False) & Domain('remote_number', 'in', sorted(numbers))
        if company_id:
            unlinked &= Domain('company_id', '=', company_id)
        domain |= unlinked
    return domain


class LiwanTelephonyPrivacyHooks(models.AbstractModel):
    """What Telephony holds about a customer: calls linked to them and unlinked calls matching their normalized numbers.

    Erasing runs ``_liwan_anonymise`` on each matched call: it clears ``remote_number`` and ``partner_id``, marks
    ``anonymised_at``, preserves the call row and its append-only recording listen trail (``ondelete='restrict'``), and
    triggers the recording retention job so any audio file on the agent is deleted without waiting for retention expiry.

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
        }

    @api.model
    def _liwan_telephony_calls(self, partners):
        """The calls of ``partners`` visible to the caller; none when the caller holds no read ACL."""
        try:
            return self.env['liwan.telephony.call'].with_context(active_test=False).search(call_domain(partners))
        except AccessError:
            return self.env['liwan.telephony.call']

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
        calls = self._liwan_telephony_calls(partners)
        return [
            *super()._liwan_subject_erase_preview(partners),
            {'key': CALL_KEY, 'owner': OWNER, 'action': ACTION_ERASE, 'count': len(calls)},
        ]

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
