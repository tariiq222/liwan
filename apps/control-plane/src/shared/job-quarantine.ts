import { randomUUID } from 'node:crypto'
import type { PoolClient } from 'pg'
import { isTransientDatabaseError } from '../db.js'

/** Non-secret refusal codes the provision, backup and restore effects may report; all others are opaque.
 * Mirrors the codes `classify_error` (tools/shared_saas_lifecycle/odoo_effect.py) allows across the IPC boundary. */
export const PROVISION_ERROR_CODES = new Set(['target_mismatch', 'profile_invalid', 'classification_conflict', 'policy_already_initialized', 'modules_mismatch', 'features_mismatch', 'snapshot_invalid', 'policy_script_failed', 'catalog_source_unavailable', 'catalog_source_ambiguous', 'policy_invalid', 'policy_too_large', 'policy_duplicate_key', 'policy_channel_mismatch', 'commercial_mode_unsupported', 'catalog_reference_invalid', 'catalog_unavailable', 'catalog_digest_mismatch', 'catalog_invalid', 'policy_composition_mismatch', 'runtime_writer_present', 'runtime_writer_after_effect', 'backup_key_unavailable',
  'artifact_limit', 'archive_limit', 'storage_insufficient', 'artifact_stalled', 'backup_format_retired', 'object_storage_unsupported', 'stage_ceiling', 'shared_effect_timeout', 'ai_password_missing', 'ai_data_without_role', 'ai_archive_unreadable'])

/** What the subscription effect answers by name: its own refusals and those of the runner it shares with `odoo_effect.py`. */
const SUBSCRIPTION_EFFECT_CODES = [
  'attempt_invalid', 'authority_lost', 'branch_binding_conflict', 'branch_binding_invalid', 'branch_not_found', 'branches_duplicate', 'branches_invalid',
  'commercial_expiry_revision_stale', 'commercial_valid_until_invalid', 'database_invalid', 'database_missing', 'database_observation_invalid',
  'downgrade_below_usage', 'entitlement_invalid', 'feature_not_included', 'features_invalid', 'input_invalid', 'journal_conflict', 'modules_invalid',
  'observation_invalid', 'observed_mismatch', 'operation_unavailable', 'order_invalid', 'resource_reserved', 'restore_target_unverified', 'revision_invalid', 'operation_invalid',
  'runtime_command_failed', 'runtime_invalid', 'runtime_path_invalid', 'runtime_timeout', 'stale_target', 'subscription_script_failed', 'tenant_invalid', 'tenant_upgrade_required',
]
/** The effect gate's refusals of a request no effect ran for (tools/shared_saas_lifecycle/effect_gate.py). */
const GATE_CODES = ['config_forbidden', 'effect_scope_refused', 'effect_start_failed', 'effect_unknown', 'gate_internal', 'network_secrets_present', 'request_invalid', 'runtime_unconfigured', 'runtime_untrusted']
/** The control plane's own refusals. `observed_<state>` is a read-back that does not prove the effect. */
const WORKER_CODES = [
  'applied_order_missing', 'catalog_mismatch', 'commercial_lifecycle_authority_unavailable', 'commercial_reconcile_failed', 'effect_conflict', 'effect_identity_mismatch', 'enrollment_authority_invalid', 'idempotency_conflict', 'lease_expired', 'observe_aborted',
  'observed_absent', 'observed_partial', 'observed_present', 'observed_unknown', 'order_not_released', 'receipt_not_verified', 'recovery_predecessor_invalid',
  'restore_approval_unavailable', 'restore_readback_mismatch', 'restore_target_not_empty', 'restore_target_reserved', 'runtime_writer_contended',
  'shared_adapter_unavailable', 'shared_artifact_invalid', 'shared_artifact_mismatch', 'shared_claim_missing', 'shared_effect_authority_changed', 'shared_effect_unverified',
  'shared_job_forbidden', 'shared_job_identity_corrupt', 'shared_job_unavailable', 'shared_lease_lost', 'shared_onboarding_missing', 'shared_protocol_invalid',
  'shared_restore_approval_unavailable', 'shared_sequence_invalid', 'shared_worker_stopping', 'stale_fence', 'tenant_binding_mismatch', 'tenant_ended', 'tenant_operations_unavailable', 'tenant_unavailable',
]
export const QUARANTINE_CODES: ReadonlySet<string> = new Set([...PROVISION_ERROR_CODES, ...SUBSCRIPTION_EFFECT_CODES, ...GATE_CODES, ...WORKER_CODES])

/** The known code of what stopped a job. Any other text (a database message, command output, a path) is never passed on. */
export function quarantineCode(error: unknown): string {
  if (isTransientDatabaseError(error)) return 'database_unavailable'
  const code = error instanceof Error ? error.message : error
  return typeof code === 'string' && QUARANTINE_CODES.has(code) ? code : 'unrecognized_error'
}

/** The audit name of each shared operation; its event is `operation.<type>.<status>`, like any other operation's. */
const AUDIT_TYPES: Record<string, string> = { provision: 'tenant.create', backup: 'backup', restore: 'restore', reconfigure: 'tenant.entitle' }

/** Writes the reason of a quarantine in the transaction that quarantines the job. */
export async function auditQuarantine(client: PoolClient, id: string, operation: keyof typeof AUDIT_TYPES, code: string) {
  await client.query('INSERT INTO audit_events(id,actor,action,subject,reason) VALUES($1,$2,$3,$4,$5)',
    [randomUUID(), 'shared-worker', `operation.${AUDIT_TYPES[operation]}.needs_intervention`, id, code])
}

export function logQuarantine(id: string, code: string) {
  console.error('[shared-worker] job %s quarantined: %s', id, code)
}
