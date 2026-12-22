import { resumeSubscription } from '../commercial/suspension.js'
import { assertSubscriptionNotRetiring } from '../commercial/tenant-deletion-read.js'
import { parseArgs, uuid, type CliCommand } from './args.js'
import { tenantSubscription } from './tenant-subscription.js'

/** `resume <tenant-id> --reason ...`: lets a suspended tenant work again, by the vendor route's own rule. */
export const resume: CliCommand = async ({ pool, out }, args) => {
  const parsed = parseArgs(args, { positional: ['tenant-id'] })
  const tenantId = uuid(parsed.positional[0])
  const subscription = await tenantSubscription(pool, tenantId)
  const where = `tenant ${tenantId} subscription ${subscription.id}`
  if (subscription.state !== 'suspended') { out(`not suspended: ${where} (now ${subscription.state})`); return }
  await assertSubscriptionNotRetiring(pool, subscription.id)
  if (parsed.dryRun) { out(`dry run: would resume ${where}`); return }
  await resumeSubscription(pool, { subscription_id: subscription.id, reason: parsed.reason, actor: parsed.operator })
  out(`resumed ${where}`)
}
