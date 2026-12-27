import { transaction } from '../db.js'
import { runAudited } from './audit.js'
import { parseArgs, type CliCommand } from './args.js'
import { billingSourceContext, liwanSubscriptionId } from './billing-source-support.js'

const refuse = (code: string): never => { throw new Error(`billing_source_founding_${code}`) }

/**
 * `billing-source-founding <liwan-subscription-id> --confirm | --by-hand --reason ...`: decides whether an unbound Liwan subscription may
 * create its workspace. `--confirm` allows it and skips only the check for a workspace the customer already has; `--by-hand` keeps it for
 * the team to bind. The mode is all it writes: the worker's next pass acts on it. Refused once the subscription is bound or has ended.
 */
export const billingSourceFounding: CliCommand = async ({ pool, config, out }, args) => {
  const parsed = parseArgs(args, { positional: ['liwan-subscription-id'], switches: ['confirm', 'by-hand'] })
  const subscriptionId = liwanSubscriptionId(parsed.positional[0])
  if (parsed.switches.size !== 1) throw new Error('exactly one of --confirm or --by-hand required')
  const mode = parsed.switches.has('confirm') ? 'confirmed' : 'by_hand'
  billingSourceContext(config) // refuses while the source is off, as every billing-source command does
  const audit = { action: 'subscription.billing_source_founding_mode_changed', subject: subscriptionId, metadata: { mode } }
  const changed = await runAudited(pool, parsed, audit, handle => transaction(handle, async client => {
    // The row lock is the one a founding and an adoption take, so the mode never changes under either.
    const row = (await client.query('SELECT founding_mode,control_tenant_id,status FROM billing_source_subscriptions WHERE subscription_id=$1 FOR UPDATE', [subscriptionId])).rows[0]
    if (!row) return refuse('subscription_missing')
    if (row.control_tenant_id) return refuse('subscription_bound')
    if (row.status === 'ended') return refuse('subscription_ended')
    if (row.founding_mode === mode) return false
    await client.query('UPDATE billing_source_subscriptions SET founding_mode=$2 WHERE subscription_id=$1', [subscriptionId, mode])
    return true
  }), result => result)
  const what = `founding mode ${mode} on subscription ${subscriptionId}`
  if (!changed) { out(`already set: ${what}`); return }
  out(parsed.dryRun ? `dry run: would set ${what}` : `set ${what}`)
}
