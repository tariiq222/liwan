import { SUSPENDABLE, suspendSubscription } from '../commercial/suspension.js'
import { assertSubscriptionNotRetiring } from '../commercial/tenant-deletion-read.js'
import { parseArgs, uuid, type CliCommand } from './args.js'
import { tenantSubscription } from './tenant-subscription.js'

/** `suspend <tenant-id> --reason ...`: the vendor's suspension, from the host (a payment does not lift it; `resume` does). */
export const suspend: CliCommand = async ({ pool, out }, args) => {
  const parsed = parseArgs(args, { positional: ['tenant-id'] })
  const tenantId = uuid(parsed.positional[0])
  const subscription = await tenantSubscription(pool, tenantId)
  const where = `tenant ${tenantId} subscription ${subscription.id}`
  if (subscription.state === 'suspended' && subscription.manual_suspension) { out(`already suspended: ${where}`); return }
  if (!SUSPENDABLE.includes(subscription.state)) throw new Error(`subscription is ${subscription.state}; it cannot be suspended`)
  await assertSubscriptionNotRetiring(pool, subscription.id)
  if (parsed.dryRun) { out(`dry run: would suspend ${where} (now ${subscription.state})`); return }
  await suspendSubscription(pool, { subscription_id: subscription.id, reason: parsed.reason, actor: parsed.operator })
  out(`suspended ${where}`)
}
