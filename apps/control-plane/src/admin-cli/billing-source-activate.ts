import { activateManually } from '../billing-source/activation.js'
import { liveManualActivation } from '../billing-source/activation-records.js'
import { wantedLifecycle } from '../billing-source/lifecycle.js'
import { runAudited } from './audit.js'
import { parseArgs, type CliCommand } from './args.js'
import { billingSourceContext, liwanSubscriptionId } from './billing-source-support.js'

/**
 * `billing-source-activate <liwan-subscription-id> --valid-until <YYYY-MM-DD> --reason ...`: keeps a suspended Liwan subscription
 * active until that day (`activateManually`; it never overrides an ended one). The date and the subscription are checked by
 * `activateManually` inside the transaction that also holds the audit row, which is kept only when it changed something.
 */
export const billingSourceActivate: CliCommand = async ({ pool, config, out }, args) => {
  const parsed = parseArgs(args, { positional: ['liwan-subscription-id'], options: ['valid-until'] })
  const subscriptionId = liwanSubscriptionId(parsed.positional[0])
  const validUntil = parsed.options['valid-until']
  if (!validUntil) throw new Error('--valid-until <YYYY-MM-DD> required')
  const ctx = billingSourceContext(config)
  const stored = (await pool.query('SELECT snapshot FROM billing_source_subscriptions WHERE subscription_id=$1', [subscriptionId])).rows[0]
  if (stored && stored.snapshot.status !== 'ended') {
    if (wantedLifecycle(stored.snapshot, false) === 'active') { out(`already active: subscription ${subscriptionId} is kept active by the source`); return }
    if ((await liveManualActivation(pool, subscriptionId))?.validUntil === validUntil) { out(`already activated: subscription ${subscriptionId} until ${validUntil}`); return }
  }
  const audit = { action: 'subscription.billing_source_activated', subject: subscriptionId, metadata: { valid_until: validUntil } }
  const activated = await runAudited(pool, parsed, audit, handle => activateManually(handle, { subscriptionId, actor: parsed.operator, reason: parsed.reason, validUntil }, ctx), result => !('already' in result))
  if ('already' in activated) throw new Error('subscription became active meanwhile; nothing was activated')
  out(parsed.dryRun ? `dry run: would activate subscription ${subscriptionId} until ${validUntil}` : `activated subscription ${subscriptionId} until ${validUntil}`)
}
