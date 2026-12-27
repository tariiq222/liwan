# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import UserError

from odoo.addons.liwan_ai.models import consent_text
from odoo.addons.liwan_api.models.ai_agent_registry import AI_SERVICE_FEATURE

REVOCATION_FIELDS = frozenset({'revoked_at', 'revoked_by_id'})
# Set to the token by `LiwanAiConsent.write` around the revocation it has just validated and the index reset that follows
# it: the one write of this model a read-only tenant, seat or branch keeps (`liwan.entitlement.service._liwan_read_only_allowances`).
REVOCATION_CONTEXT = 'liwan_ai.consent_revocation'
REVOCATION_TOKEN = object()


class LiwanAiConsent(models.Model):
    """One signed AI acknowledgement: who signed which text, when, and whether it was revoked.

    The tenant's AI runs, on any provider and any key, exactly while a non-revoked consent of the current text version
    exists (spec 2026-11-04 §6.8). A signed row is a record: only its revocation can be written afterwards.
    """
    _name = 'liwan.ai.consent'
    _description = 'LiwanOS AI acknowledgement'
    # Every run of every employee reads it (the run policy), whichever company they work in.
    _liwan_scope = 'tenant'
    _order = 'signed_at desc, id desc'

    user_id = fields.Many2one('res.users', required=True, ondelete='restrict')
    signed_at = fields.Datetime(required=True)
    text_version = fields.Char(required=True)
    text_hash = fields.Char(required=True)
    revoked_at = fields.Datetime()
    revoked_by_id = fields.Many2one('res.users', ondelete='restrict')

    # One live consent per text version: two concurrent signatures cannot leave a second row behind a revocation.
    _one_live_consent = models.UniqueIndex('(text_version) WHERE revoked_at IS NULL')

    @api.model_create_multi
    def create(self, vals_list):
        # The acknowledgement is the tenant's own signature, never vendor support's.
        self.env['liwan.access.service']._liwan_require_decider()
        # Signing is the tenant's own write, not a read's bookkeeping: the read-only allowance covers the revocation below
        # only, so a signature needs a tenant that may write and a policy that includes the assistant, and the platform's
        # fence refuses it from a read-only seat or in a read-only branch like any other write.
        self.env['liwan.entitlement.service'].require(AI_SERVICE_FEATURE)
        return super().create(vals_list)

    def write(self, vals):
        # Withdrawing the acknowledgement is the tenant's decision too, whatever may be written otherwise.
        self.env['liwan.access.service']._liwan_require_decider()
        if not self:
            # A revocation of nothing revokes nothing: the pass through the read-only fence and the index reset are for a
            # live consent only, never for an empty write that would reset the index under it.
            raise UserError(self.env._('There is no consent to revoke.'))
        if set(vals) - REVOCATION_FIELDS or not vals.get('revoked_at') or any(consent.revoked_at for consent in self):
            # The one write is the revocation of a live consent: nothing clears or restamps it afterwards, so a withdrawn
            # acknowledgement comes back only as a new signature (`create`, which needs a tenant that may write).
            raise UserError(self.env._('A signed consent cannot be changed, only revoked.'))
        # Withdrawing the acknowledgement is open to whoever may manage it, whatever may be written otherwise (a PDPL
        # withdrawal): the pass through the read-only fence covers this validated write and the reset below, nothing else.
        revoking = self.with_context(**{REVOCATION_CONTEXT: REVOCATION_TOKEN})
        result = super(LiwanAiConsent, revoking).write(vals)
        # Revoked: no text may stay queued for a provider, and the index is dropped until the next signature.
        revoking.env['liwan.ai.knowledge.indexer']._liwan_rebuild()
        return result

    @api.model
    def _liwan_valid(self):
        """The non-revoked consent of the current text version, or an empty recordset."""
        return self._liwan_valid_all()[:1]

    @api.model
    def _liwan_valid_all(self):
        return self.search([('text_version', '=', consent_text.CONSENT_VERSION), ('revoked_at', '=', False)])
