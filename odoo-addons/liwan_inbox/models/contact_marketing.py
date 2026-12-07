# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Marketing consent and segment tags of a contact."""
from odoo import api, fields, models
from odoo.exceptions import ValidationError

from .campaign_constants import CONSENT_SOURCES, CONSENT_STATES

HISTORY_LENGTH = 20


class LiwanInboxContactMarketing(models.Model):
    _inherit = 'liwan.inbox.contact'

    # Customer segments, distinct from the conversation tags (a topic) by meaning.
    tag_ids = fields.Many2many('liwan.inbox.tag', 'liwan_inbox_contact_tag_rel', 'contact_id', 'tag_id')
    recipient_ids = fields.One2many('liwan.inbox.campaign.recipient', 'contact_id')
    # The last time the contact was imported or decided something; the retention window counts from it.
    last_activity_at = fields.Datetime(default=fields.Datetime.now)
    consent_ids = fields.One2many('liwan.inbox.contact.consent', 'contact_id')
    marketing_consent = fields.Selection(CONSENT_STATES, compute='_compute_marketing_consent', store=True, index=True)
    marketing_consent_at = fields.Datetime(compute='_compute_marketing_consent', store=True)
    marketing_consent_source = fields.Selection(CONSENT_SOURCES, compute='_compute_marketing_consent', store=True)

    @api.constrains('tag_ids', 'company_id')
    def _check_tag_company(self):
        for contact in self:
            if contact.tag_ids.company_id - contact.company_id:
                raise ValidationError(self.env._('A contact is tagged with the tags of its own company.'))

    @api.depends('consent_ids.state', 'consent_ids.source', 'consent_ids.date', 'consent_ids.resumed')
    def _compute_marketing_consent(self):
        for contact in self:
            decisive = contact.consent_ids.filtered(lambda event: not event.resumed).sorted(lambda event: (event.date, event.id))[-1:]
            contact.marketing_consent = decisive.state or 'unknown'
            contact.marketing_consent_at = decisive.date or False
            contact.marketing_consent_source = decisive.source or False

    def _liwan_record_consent(self, state, source, note=None, author=None, campaign=None, provider_at=None):
        """Add a consent event; an import never overrides an opt-out. Returns the event (empty when refused).

        A delivery is re-run after a partial failure, so a channel decision carries the provider's own timestamp and is
        recorded once: the replay finds the same decision and changes nothing.
        """
        self.ensure_one()
        Consent = self.env['liwan.inbox.contact.consent']
        if provider_at and self.consent_ids.filtered(
            lambda event: event.source == source and event.state == state and event.provider_at == provider_at,
        ):
            return Consent
        if source == 'import' and state == 'opted_in' and self.marketing_consent == 'opted_out':
            return Consent
        return Consent.create({
            'contact_id': self.id, 'state': state, 'source': source, 'note': note or False,
            'author_id': author.id if author else False, 'campaign_id': campaign.id if campaign else False,
            'provider_at': provider_at or False,
        })

    def _liwan_record_import_consent(self, note):
        """An opt-in event with source ``import`` on each contact that has no decision yet, in one create.

        A contact already opted in gets no second event and an opted-out one is never overridden, as in
        ``_liwan_record_consent``.
        """
        return self.env['liwan.inbox.contact.consent'].create([
            {'contact_id': contact.id, 'state': 'opted_in', 'source': 'import', 'note': note or False}
            for contact in self if contact.marketing_consent == 'unknown'
        ])

    def _liwan_history(self):
        """The newest consent events, newest first."""
        self.ensure_one()
        return self.consent_ids.sorted(lambda event: (event.date, event.id), reverse=True)[:HISTORY_LENGTH]

    @api.model
    def _liwan_apply_preference(self, channel, item):
        """A customer's stop or resume of marketing messages from inside WhatsApp (the `user_preferences` webhook).

        The channel's company owns the decision: an identity of another company's contact is skipped like an unknown
        number, so a row written before this rule can never carry consent across companies.
        """
        identity = self.env['liwan.inbox.contact.identity'].search([
            ('company_id', '=', channel.owner_company_id.id), ('channel_kind', '=', channel.kind), ('address', '=', item.wa_id),
        ], limit=1)
        contact = identity.contact_id
        if not contact or contact.company_id != identity.company_id:
            return
        if item.value == 'stop':
            recipient = self.env['liwan.inbox.campaign.recipient']._liwan_latest_for_contact(contact)
            contact._liwan_record_consent('opted_out', 'whatsapp', campaign=recipient.campaign_id, provider_at=item.at)
            recipient._liwan_mark_unsubscribed(item.at)
            return
        contact._liwan_withdraw_opt_out('whatsapp', at=item.at)

    def _liwan_withdraw_opt_out(self, source, at=None):
        """Restore the state before the customer's own opt-out through `source`; True when there was one to withdraw.

        Only the newest decision can be withdrawn, and only an opt-out the customer made through the same channel: a later
        decision, an agent's opt-out or a delivery error is never undone this way, and nothing is ever opted in from unknown.
        A replayed resume (same provider timestamp) is a no-op, so it never withdraws an older opt-out.
        """
        self.ensure_one()
        if at and self.consent_ids.filtered(lambda event: event.resumed_at == at):
            return True  # already applied by an earlier attempt of the same delivery
        newest = self.consent_ids.filtered(lambda event: not event.resumed).sorted(lambda event: (event.date, event.id))[-1:]
        if newest and (newest.source, newest.state) == (source, 'opted_out'):
            newest.write({'resumed': True, 'resumed_at': at or fields.Datetime.now()})
            return True
        return False

    def _liwan_anonymize_suppression(self):
        """Reduce an opted-out contact to a suppression record: its number and the opt-out, no name, tags, notes or history.

        Anonymizing counts as activity so the record leaves the aged query: a bounded pass must advance past the rows
        it already reduced, or the same first `PURGE_BATCH` would be selected on every run and starve the rest.
        """
        self.ensure_one()
        now = fields.Datetime.now()
        decisive = self.consent_ids.filtered(lambda event: not event.resumed).sorted(lambda event: (event.date, event.id))[-1:]
        placeholder = self.phone or ''
        if self.name == placeholder and not self.email and not self.tag_ids and self.consent_ids == decisive and not decisive.note:
            self.last_activity_at = now
            return
        (self.consent_ids - decisive).unlink()
        decisive.write({'note': False, 'author_id': False, 'campaign_id': False})
        self.write({
            'name': placeholder or self.identity_ids.address or '-', 'email': False, 'tag_ids': [(5, 0, 0)],
            'last_activity_at': now,
        })
