import { transaction } from '../db.js'
import { requestFoundingRetry, stopFoundingRetry } from '../billing-source/founding-retry.js'
import { hostOperatorActor } from '../shared/registry-store.js'
import { runAudited } from './audit.js'
import { parseArgs, type CliCommand } from './args.js'
import { billingSourceContext, liwanSubscriptionId } from './billing-source-support.js'

const refuse = (code: string): never => { throw new Error(`billing_source_founding_${code}`) }

/**
 * `billing-source-founding <liwan-subscription-id> --confirm | --by-hand | --retry | --stop-retry --reason ...`: decides whether an unbound Liwan subscription may
 * create its workspace. `--confirm` allows it and skips only the check for a workspace the customer already has; `--by-hand` keeps it for
 * the team to bind. Those two modes refuse a bound or ended subscription. `--retry` records a request for the worker,
 * with its own private source key and physical adapter, to reconcile the same bound founding. `--stop-retry` stops only a pending request.
 */
export const billingSourceFounding: CliCommand = async ({ pool, config, out }, args) => {
  const parsed = parseArgs(args, { positional: ['liwan-subscription-id'], switches: ['confirm', 'by-hand', 'retry', 'stop-retry'] })
  const subscriptionId = liwanSubscriptionId(parsed.positional[0])
  if (parsed.switches.size !== 1) throw new Error('exactly one of --confirm, --by-hand, --retry or --stop-retry required')
  billingSourceContext(config) // refuses while the source is off, as every billing-source command does
  const request = { subscriptionId, actor: hostOperatorActor(), operator: parsed.operator, reason: parsed.reason, dryRun: parsed.dryRun }
  if (parsed.switches.has('stop-retry')) {
    const result = await stopFoundingRetry(pool, request)
    out(result.replay ? `${parsed.dryRun ? 'dry run: ' : ''}already stopped: pending founding retry request for job ${result.job_id}`
      : parsed.dryRun ? `dry run: would stop pending founding retry request for job ${result.job_id}` : `stopped pending founding retry request for job ${result.job_id}`)
    return
  }
  if (parsed.switches.has('retry')) {
    const result = await requestFoundingRetry(pool, config, request)
    out(result.replay ? `${parsed.dryRun ? 'dry run: ' : ''}already requested: recovery of original founding job ${result.job_id} (${result.state})`
      : parsed.dryRun ? `dry run: would request recovery of the original founding job ${result.job_id}; the worker must verify its effect and source deadline`
        : `requested recovery of original founding job ${result.job_id}; the worker must verify its effect and source deadline`)
    return
  }
  const mode = parsed.switches.has('confirm') ? 'confirmed' : 'by_hand'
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
