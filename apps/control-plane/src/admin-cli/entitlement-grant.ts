import { grantPermanentEntitlement, type ManualGrantInput } from '../entitlements/manual.js'
import { parseArgs, uuid, type CliCommand } from './args.js'

const REPLACEABLE: readonly string[] = ['billing', 'billing_source']
const APP_ID = /^[a-z][a-z0-9_]*$/

/** `--apps all` or a comma-separated list of application ids, which may hold `all` too (`all,subscriptions`); an empty or malformed entry is refused here, an unknown id by the catalog. */
function appsOption(text: string | undefined): ManualGrantInput['apps'] {
  if (!text) throw new Error('--apps all|<comma-separated application ids> required')
  if (text === 'all') return 'all'
  const ids = text.split(',').map(id => id.trim())
  if (!ids.every(id => APP_ID.test(id))) throw new Error('--apps takes all or application ids separated by commas')
  return ids
}

/** `--permanent` is a flag without a value, which `parseArgs` does not know: it is taken out before the rest is parsed. */
function takePermanent(args: string[]): string[] {
  const given = args.filter(arg => arg === '--permanent').length
  if (given === 0) throw new Error('--permanent is required: a grant with no end is the only kind this command makes; a dated grant is not available here')
  if (given > 1) throw new Error('--permanent given twice')
  return args.filter(arg => arg !== '--permanent')
}

/**
 * `entitlement-grant <tenant-id> --permanent --apps all|a,b|all,a [--replaces billing|billing_source] --reason ...`: the workspace of
 * the team's own, or any workspace the team keeps by hand, runs the chosen applications with no end date and no billing record.
 * A tenant another source feeds changes hands only when `--replaces` names that source; replacing billing ends a running trial.
 */
export const entitlementGrant: CliCommand = async ({ pool, out }, args) => {
  const parsed = parseArgs(takePermanent(args), { positional: ['tenant-id'], options: ['apps', 'replaces'] })
  const tenantId = uuid(parsed.positional[0])
  const apps = appsOption(parsed.options.apps)
  const replaces = parsed.options.replaces
  if (replaces !== undefined && !REPLACEABLE.includes(replaces)) throw new Error('--replaces takes billing or billing_source')
  const result = await grantPermanentEntitlement(pool, { tenantId, apps, replaces: replaces as ManualGrantInput['replaces'], actor: parsed.operator, reason: parsed.reason, dryRun: parsed.dryRun })
  const digest = result.digest.slice(0, 12)
  switch (result.outcome) {
    case 'already_granted': out(`already granted: tenant ${tenantId} (digest ${digest})`); return
    case 'already_queued': out(`already granted, delivery is queued: tenant ${tenantId} (digest ${digest})`); return
    case 'would_grant':
      out(`dry run: would grant tenant ${tenantId} ${result.apps.length} applications, no end date (digest ${digest})${result.replaced ? `, replacing ${result.replaced}` : ''}`)
      out(`dry run: applications: ${result.apps.join(', ')}`)
      if (result.endedTrial) out(`dry run: ends the trial that would have run until ${result.endedTrial.toISOString()}`)
      if (result.stoppedRenewal) out("dry run: stops billing's renewal")
      if (result.stoppedAutoRenew) out('dry run: turns off automatic renewal by saved card')
      if (result.liftedNonPayment) out('dry run: lifts the read-only state for non-payment')
      return
    case 'granted': out(`granted tenant ${tenantId} ${result.apps.length} applications, no end date (digest ${digest})${result.replaced ? `, replacing ${result.replaced}` : ''}${
      result.endedTrial ? `, ended the trial that would have run until ${result.endedTrial.toISOString()}` : ''}`); return
  }
}
