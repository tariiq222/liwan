import { handOver } from '../billing-source/handover.js'
import { fedTenant } from '../entitlements/vendor-suspension.js'
import { runAudited } from './audit.js'
import { parseArgs, uuid, type CliCommand } from './args.js'
import { billingSourceContext, liwanSubscriptionId } from './billing-source-support.js'

/**
 * `billing-source-adopt <tenant-id> <liwan-subscription-id> --reason ...`: hands a workspace to the Liwan instance as its billing
 * source (`handOver`): the subscription feeds the tenant from now on. The refusals (a tenant with money in billing, an ended or
 * foreign subscription) are `handOver`'s own and leave nothing written. The audit row is written in its transaction.
 */
export const billingSourceAdopt: CliCommand = async ({ pool, config, out }, args) => {
  const parsed = parseArgs(args, { positional: ['tenant-id', 'liwan-subscription-id'] })
  const tenantId = uuid(parsed.positional[0])
  const subscriptionId = liwanSubscriptionId(parsed.positional[1])
  const ctx = billingSourceContext(config)
  const { source } = await fedTenant(pool, tenantId)
  const bound = (await pool.query('SELECT control_tenant_id FROM billing_source_subscriptions WHERE subscription_id=$1', [subscriptionId])).rows[0]?.control_tenant_id
  const where = `tenant ${tenantId} subscription ${subscriptionId}`
  if (source === 'billing_source' && bound === tenantId) { out(`already adopted: ${where}`); return }
  const audit = { action: 'tenant.billing_source_adopted', subject: tenantId, metadata: { subscription_id: subscriptionId, from_source: source } }
  await runAudited(pool, parsed, audit, handle => handOver(handle, { tenantId, subscriptionId, actor: parsed.operator, reason: parsed.reason }, ctx))
  out(parsed.dryRun ? `dry run: would adopt ${where} (from ${source})` : `adopted ${where} (from ${source})`)
}
