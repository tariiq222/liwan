# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""One external record attached to a lead, written by an integration key (``controllers/lead_references.py``).

A lead holds one reference of each ``kind``. ``title`` and ``detail`` are the caller's display text, never interpreted
or translated, and the newest ``reported_at`` wins.
"""
from psycopg2.errors import UniqueViolation

from odoo import api, fields, models
from odoo.exceptions import ConcurrencyError, LockError

STATES = ('pending', 'active', 'ended', 'failed', 'refused')
KIND_MAX = 64
EXTERNAL_ID_MAX = 128
TITLE_MAX = 200
DETAIL_MAX = 500
URL_MAX = 2048
FIRST_WRITE_RACE = 'another request stored the first reference of this kind on the lead; the request is replayed'
LEAD_BUSY = 'another request is changing the lead; the request is replayed'


class LiwanCrmLeadReference(models.Model):
    _name = 'liwan.crm.lead.reference'
    _description = 'CRM lead reference'
    _liwan_scope = 'company'
    _order = 'kind, id'

    lead_id = fields.Many2one('crm.lead', required=True, ondelete='cascade')
    company_id = fields.Many2one(related='lead_id.company_id', store=True, index=True)
    kind = fields.Char(required=True)
    external_id = fields.Char(required=True)
    title = fields.Char(required=True)
    state = fields.Selection([(value, value) for value in STATES], required=True)
    detail = fields.Char()
    url = fields.Char()
    expires_at = fields.Datetime()
    reported_at = fields.Datetime(required=True)

    _lead_kind_unique = models.Constraint('UNIQUE(lead_id, kind)', 'a lead holds one reference of a kind')
    _bounded_text = models.Constraint(
        f'CHECK(char_length(kind) <= {KIND_MAX} AND char_length(external_id) <= {EXTERNAL_ID_MAX}'
        f' AND char_length(title) <= {TITLE_MAX} AND char_length(detail) <= {DETAIL_MAX}'
        f' AND char_length(url) <= {URL_MAX})',
        'a text of the reference is too long',
    )
    # The link is followed from the lead page: no other scheme is stored.
    _web_url = models.Constraint("CHECK(url ~* '^https?://')", 'a reference link is an http or https address')

    @api.model
    def _liwan_report(self, lead, values):
        """Store ``values`` as the reference of their kind on ``lead``; False when a report as new or newer is stored.

        The write replaces the whole reference, so an optional value the caller left out is cleared. Two first writes
        of one kind at once meet the unique constraint: the loser is replayed (Odoo's ``retrying``) in a snapshot
        that sees the winner's row, as the lead intake does.

        A first write only inserts, so it locks the lead's row before: a privacy erase writes that row. An erase that is
        running or that committed after this snapshot opened makes the lock fail, and the replay no longer reaches the
        lead. An erase that comes second waits for this commit and then looks for the row in a new snapshot
        (``privacy_hooks._liwan_refuse_unseen_references``). A lock and not a write, because the key's identity may
        report on a won or lost lead but not write it, and has no elevated path.
        """
        reference = self.search([('lead_id', '=', lead.id), ('kind', '=', values['kind'])], limit=1)
        if reference:
            if values['reported_at'] <= reference.reported_at:
                return False
            reference.write(values)
            return True
        try:
            lead.lock_for_update(allow_referencing=True)
        except LockError as error:
            raise ConcurrencyError(LEAD_BUSY) from error
        try:
            with self.env.cr.savepoint():
                self.create({**values, 'lead_id': lead.id})
                self.env.flush_all()
        except UniqueViolation as error:
            raise ConcurrencyError(FIRST_WRITE_RACE) from error
        return True
