# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Read-only AI facts for the offline restore contract; no reconciliation writer.

Equal local ledgers cannot prove service drain or stable cross-copy subjects.
Until those authorities exist this owner deliberately supplies no AI proof.
"""
import hashlib
import json
from dataclasses import dataclass

from odoo import fields, models
from odoo.exceptions import ValidationError

from odoo.addons.liwan_platform.models.restore_handover import RestoreBinding
from odoo.addons.liwan_platform.models.usage_window import month_window

# Only accounting metadata enters the digest, never prompts, tool inputs,
# drafts, approval payloads, user names, account keys or other personal data.
AUDIT_METADATA = ('id', 'kind', 'result', 'billing', 'create_date')
USAGE_METADATA = (
    'id', 'call_id', 'kind', 'capability', 'billing', 'provider', 'model', 'outcome',
    'input_tokens', 'output_tokens', 'tokens_reported', 'cost', 'cost_reported',
    'charge', 'charge_reported', 'charge_paid', 'allowance_window_start', 'called_at',
)
AI_LIMITS = (
    'ai.messages.monthly', 'ai.assist.monthly', 'ai.tokens.monthly',
    'ai.output_tokens.per_run', 'ai.tool_calls.per_run', 'ai.allowance.trial',
    'ai.allowance.monthly',
)


@dataclass(frozen=True)
class AiRestoreFacts:
    binding: RestoreBinding
    version: int
    commercial_mode: str
    trial: tuple
    granted: int | None
    paid_total: int
    allowance: tuple
    month: tuple
    settings: tuple
    limits: tuple
    audit_count: int
    audit_digest: str
    receipt_count: int
    receipt_digest: str


def _ledger_facts(records, metadata):
    """A comparison fingerprint, never a cross-copy authority or a lineage proof.

    Numeric relations are hashed together with the original conversation/call
    identity to detect a change, but are never accepted as stable subjects.
    Usage does not persist its admitted turn_id, so that lineage is unproved.
    """
    digest = hashlib.sha256()
    count = 0
    for row in records:
        values = [row[field] for field in metadata]
        values.extend((row.user_id.id, row.company_id.id, row.conversation_id))
        digest.update(json.dumps(values, default=str, ensure_ascii=True, separators=(',', ':')).encode())
        digest.update(b'\n')
        count += 1
    return count, digest.hexdigest()


class LiwanAiRestoreProfile(models.Model):
    _inherit = 'liwan.tenant.profile'

    def _liwan_ai_restore_facts(self, binding):
        self._liwan_restore_validate_binding(binding)
        entitlement = self.env['liwan.entitlement.service']
        balance = self.env['liwan.ai.balance']
        settings = self.env['liwan.ai.settings']._liwan_current()
        at = fields.Datetime.now()
        window_key, window_start, window_reset = balance._liwan_ai_window(at)
        allowance, left, _start, _reset = balance._liwan_ai_allowance(at)
        month_start, month_reset = month_window(at)
        audits = _ledger_facts(self.env['liwan.ai.audit'].search([], order='id'), AUDIT_METADATA)
        receipts = _ledger_facts(self.env['liwan.ai.usage'].search([], order='id'), USAGE_METADATA)
        return AiRestoreFacts(
            binding=binding, version=1, commercial_mode=self.commercial_mode,
            trial=(self.ai_trial_start or None, self.ai_trial_end or None),
            granted=balance._liwan_ai_granted(), paid_total=balance._liwan_ai_paid_total(),
            allowance=(window_key, window_start, window_reset, allowance, left),
            month=(month_start, month_reset, balance._liwan_ai_paid_between(month_start, month_reset)),
            settings=(settings.revision, settings.provider_mode, settings.messages_per_user_monthly,
                      settings.input_tokens_per_run, settings.monthly_spend_ceiling,
                      settings.external_send, settings.knowledge_enabled),
            limits=tuple((key, entitlement._liwan_limit_value(key)) for key in AI_LIMITS),
            audit_count=audits[0], audit_digest=audits[1], receipt_count=receipts[0], receipt_digest=receipts[1],
        )

    def _liwan_restore_owner_facts(self, binding):
        self._liwan_restore_validate_binding(binding)
        owners = super()._liwan_restore_owner_facts(binding)
        if 'ai' in owners:
            raise ValidationError(self.env._('AI restore facts have more than one owner.'))
        return {**owners, 'ai': self._liwan_ai_restore_facts(binding)}

    def _liwan_restore_validate_owner_facts(self, binding, facts):
        self._liwan_restore_validate_binding(binding)
        if (not self.restore_hold or type(facts) is not tuple
                or any(type(row) is not tuple or len(row) != 2 or type(row[0]) is not str for row in facts)
                or len({row[0] for row in facts}) != len(facts)):
            raise ValidationError(self.env._('Held, unambiguous AI restore facts are required.'))
        ai = dict(facts).get('ai')
        if (type(ai) is not AiRestoreFacts or type(ai.binding) is not RestoreBinding
                or ai.binding != binding or type(ai.version) is not int or ai.version != 1):
            raise ValidationError(self.env._('Bound, typed AI restore facts are missing or unsupported.'))
        if ai != self._liwan_ai_restore_facts(binding):
            raise ValidationError(self.env._('AI usage, balance or spend policy changed and needs authoritative reconciliation.'))
        # Even an empty Odoo ledger cannot certify that an AI service database,
        # provider call or durable receipt spool contains no pending work. Never
        # return 'ai' from equality, a timeout heuristic, or caller assertions.
        raise ValidationError(self.env._(
            'AI restore requires authoritative service drain and immutable actor, company and turn/receipt lineage proof.',
        ))
