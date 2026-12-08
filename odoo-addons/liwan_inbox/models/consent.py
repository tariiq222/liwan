# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Marketing consent of a contact (an append-only audit trail) and the stop and start keywords of a company."""
from odoo import api, fields, models
from odoo.exceptions import ValidationError

from .campaign_constants import CONSENT_SOURCES, KEYWORD_KINDS
from .normalization import normalize_text

NOTE_LENGTH = 256
KEYWORD_LENGTH = 64


class LiwanInboxContactConsent(models.Model):
    """One consent decision about marketing messages: an opt-in with its proof, or an opt-out and where it came from."""
    _name = 'liwan.inbox.contact.consent'
    _description = 'Customer Messages marketing consent event'
    _order = 'date desc, id desc'
    _liwan_scope = 'company'

    contact_id = fields.Many2one('liwan.inbox.contact', required=True, index=True, ondelete='cascade')
    company_id = fields.Many2one(related='contact_id.company_id', store=True, index=True)
    state = fields.Selection([('opted_in', 'Opted in'), ('opted_out', 'Opted out')], required=True)
    source = fields.Selection(CONSENT_SOURCES, required=True)
    note = fields.Char(size=NOTE_LENGTH)
    author_id = fields.Many2one('res.users', ondelete='set null')
    date = fields.Datetime(required=True, default=fields.Datetime.now, index=True)
    # The campaign whose message a stop answered.
    campaign_id = fields.Many2one('liwan.inbox.campaign', ondelete='set null')
    # A WhatsApp opt-out the customer later withdrew in WhatsApp: it no longer decides the state, and stays in the history.
    resumed = fields.Boolean(default=False)
    # The provider timestamp of the decision that created this event, and of the resume that withdrew it. A delivery
    # re-run after a partial failure applies its items again; these two values make that replay idempotent.
    provider_at = fields.Datetime(copy=False, index=True)
    resumed_at = fields.Datetime(copy=False)


class LiwanInboxOptKeyword(models.Model):
    """A word that, sent alone by a customer, stops or resumes their marketing messages."""
    _name = 'liwan.inbox.opt.keyword'
    _description = 'Customer Messages opt-out keyword'
    _order = 'kind, id'
    _liwan_scope = 'company'

    company_id = fields.Many2one('res.company', required=True, index=True, ondelete='cascade',
                                 default=lambda self: self.env.company)
    kind = fields.Selection(KEYWORD_KINDS, required=True)
    value = fields.Char(required=True, size=KEYWORD_LENGTH)
    # Computed before the insert, so the row meets the unique constraint when it is created, not at a later flush.
    normalized = fields.Char(compute='_compute_normalized', store=True, precompute=True, index=True)

    # The whole rule of a keyword: one row per company, whatever its kind, so a word never both stops and resumes.
    # The database holds it because a search in a constraint reads its own snapshot and misses a concurrent insert.
    _normalized_unique = models.Constraint(
        'UNIQUE(company_id, normalized)',
        'A keyword is listed once per company: it cannot both stop and resume marketing messages.',
    )

    @api.depends('value')
    def _compute_normalized(self):
        for keyword in self:
            keyword.normalized = normalize_text(keyword.value)

    @api.constrains('normalized')
    def _check_keyword(self):
        for keyword in self:
            if not keyword.normalized:
                raise ValidationError(self.env._('A keyword needs at least one letter.'))

    @api.model
    def _liwan_match(self, company, text):
        """'stop', 'start' or None: what the whole of `text` (normalized) asks for."""
        normalized = normalize_text(text)
        if not normalized:
            return None
        return self.search([('company_id', '=', company.id), ('normalized', '=', normalized)], limit=1).kind or None
