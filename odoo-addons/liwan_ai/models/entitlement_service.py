# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

from .ai_audit import HELP_TRAIL_CONTEXT, HELP_TRAIL_TOKEN
from .ai_consent import REVOCATION_CONTEXT, REVOCATION_TOKEN
from .ai_usage import USAGE_SERVICE_PATH

# The assistant's POSTs that are not business writes, so a read-only tenant keeps them: the audit trail of the caller's own
# run and the withdrawal of the tenant's AI consent (a PDPL erase of that consent). Each stays bound to its own checks: the
# audit route decides per kind whether a run may start, and the consent route only stamps revoked_at.
NON_WRITE_PATHS = frozenset({
    '/api/v1/ai/audit',
    '/api/v1/ai/consent/revoke',
})

# The tenant's AI bookkeeping a read-only tenant still writes: the usage rows, which carry the reported user, not the recorder.
PLUMBING_READ_ONLY_MODELS = frozenset({'liwan.ai.usage'})


class LiwanAiEntitlementService(models.AbstractModel):
    _inherit = 'liwan.entitlement.service'

    @api.model
    def _liwan_api_write_allowed(self, path):
        return path in NON_WRITE_PATHS or super()._liwan_api_write_allowed(path)

    @api.model
    def _liwan_api_receipt_path(self, path):
        # The recorder the AI service reports the tokens of a run to: the recorder account over a bearer derived per
        # database, admitted row by row in `liwan.ai.usage._liwan_ai_require_turns`.
        return path == USAGE_SERVICE_PATH or super()._liwan_api_receipt_path(path)

    @api.model
    def _liwan_read_only_allowances(self):
        allowances = super()._liwan_read_only_allowances()
        return {
            **allowances,
            'plumbing': allowances['plumbing'] | PLUMBING_READ_ONLY_MODELS,
            # Two writes a read-only tenant, seat or branch keeps, each admitted by its own model before its token is set:
            # the free help run's trail (`liwan.ai.audit.create`), whose token the bridge `liwan_ai_notify` also sets around
            # the limit warning that trail triggers, and the one-way withdrawal of the tenant's AI acknowledgement with the
            # knowledge index reset it causes (`liwan.ai.consent.write`). The acknowledgement is tenant-wide, so any manager
            # withdraws it, not only the signer; a signature is never covered.
            'seed': {**allowances['seed'], HELP_TRAIL_CONTEXT: HELP_TRAIL_TOKEN, REVOCATION_CONTEXT: REVOCATION_TOKEN},
        }
