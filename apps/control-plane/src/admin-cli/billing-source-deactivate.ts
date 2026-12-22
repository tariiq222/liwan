import { revokeActivation } from '../billing-source/activation.js'
import { auditedTransactionPool } from './audit.js'
import { parseArgs, uuid, type CliCommand } from './args.js'
import { billingSourceContext } from './billing-source-support.js'

/**
 * `billing-source-deactivate <activation-id> --reason ...`: ends a live manual activation (`revokeActivation`); the subscription
 * is evaluated again and is suspended through the gate when the source says so.
 */
export const billingSourceDeactivate: CliCommand = async ({ pool, config, out }, args) => {
  const parsed = parseArgs(args, { positional: ['activation-id'] })
  const activationId = uuid(parsed.positional[0])
  const ctx = billingSourceContext(config)
  const found = (await pool.query("SELECT subscription_id::text,ended_at FROM billing_source_activations WHERE id=$1 AND kind='manual'", [activationId])).rows[0]
  if (!found) throw new Error('activation_not_found')
  if (found.ended_at) { out(`already revoked: activation ${activationId}`); return }
  const audit = { action: 'subscription.billing_source_deactivated', subject: activationId, metadata: { subscription_id: found.subscription_id } }
  await revokeActivation(auditedTransactionPool(pool, parsed, audit), { activationId, actor: parsed.operator, reason: parsed.reason }, ctx)
  out(parsed.dryRun ? `dry run: would revoke activation ${activationId} (subscription ${found.subscription_id})` : `revoked activation ${activationId} (subscription ${found.subscription_id})`)
}
