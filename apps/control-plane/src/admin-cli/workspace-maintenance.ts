import { z } from 'zod'
import { closeMaintenance, openMaintenance, type MaintenanceEnd } from '../shared/workspace-maintenance.js'
import { RegistryError } from '../shared/registry-store.js'
import { logText } from '../log-text.js'
import { parseArgs, uuid, type CliCommand, type ParsedArgs } from './args.js'

const REASON_SHOWN = 1000
/** What `--off` did about a trial deadline that could not be sent while the workspace was closed. */
const TRIAL_END = {
  sent: 'its trial deadline, kept back while it was closed, was sent now',
  with_order: 'its trial deadline, kept back while it was closed, goes out with the order being delivered',
  failed: 'its trial deadline, kept back while it was closed, could still not be sent (see trial.expiry_push_failed in the audit log): run the same command again',
} as const

/** Which way the command goes, with the options of that way only. */
function direction({ switches, options }: ParsedArgs): { on: true; artifactAt: string | null } | { on: false; outcome: MaintenanceEnd } {
  if (switches.size !== 1) throw new Error('exactly one of --on and --off required')
  const { 'artifact-time': artifactAt, outcome } = options
  if (switches.has('on')) {
    if (outcome !== undefined) throw new Error('--outcome belongs to --off')
    if (artifactAt !== undefined && !z.iso.datetime({ offset: true }).safeParse(artifactAt).success) throw new Error('--artifact-time takes an ISO 8601 time with its zone')
    return { on: true, artifactAt: artifactAt ?? null }
  }
  if (artifactAt !== undefined) throw new Error('--artifact-time belongs to --on')
  if (outcome !== undefined && outcome !== 'restored' && outcome !== 'reopened') throw new Error('--outcome restored|reopened required')
  return { on: false, outcome: outcome ?? 'reopened' }
}

/** Another writer held a row or lock of the tenant: the one refusal that a second run of the same command settles. */
const explainBusy = (error: unknown): never => {
  if (error instanceof RegistryError && error.code === 'tenant_busy') throw new Error('tenant_busy: another process is working on this tenant; nothing was changed, run the same command again')
  throw error
}

/**
 * `workspace-maintenance <tenant-id> --on [--artifact-time ISO] | --off [--outcome restored|reopened] --reason ...`: `--on` closes one workspace while its
 * database is switched and stops everything sent to it from here; `--off` opens it again. No other workspace is touched.
 */
export const workspaceMaintenance: CliCommand = async ({ pool, config, out }, args) => {
  const parsed = parseArgs(args, { positional: ['tenant-id'], options: ['artifact-time', 'outcome'], switches: ['on', 'off'] })
  const tenantId = uuid(parsed.positional[0])
  const way = direction(parsed)
  if (!config.tenantRegistryPath) throw new Error('registry_unavailable: LIWAN_TENANT_REGISTRY_PATH is not configured')
  const request = { tenantId, operator: parsed.operator, reason: parsed.reason, dryRun: parsed.dryRun }
  if (way.on) {
    const outcome = await openMaintenance(pool, config.tenantRegistryPath, { ...request, artifactAt: way.artifactAt }).catch(explainBusy)
    if (outcome.result === 'unchanged') {
      const { opened_at, operator, reason } = outcome.standing
      out(`already closed for maintenance: tenant ${tenantId}, since ${opened_at.toISOString()} by ${operator}: ${logText(reason, REASON_SHOWN)}`)
    } else out(parsed.dryRun ? `dry run: tenant ${tenantId} would be closed for maintenance` : `tenant ${tenantId} is now closed for maintenance`)
    return
  }
  const { result, trialEnd } = await closeMaintenance(pool, config.tenantRegistryPath, { ...request, outcome: way.outcome }).catch(explainBusy)
  if (result === 'unchanged') out(`no open maintenance: tenant ${tenantId}`)
  else out(parsed.dryRun ? `dry run: tenant ${tenantId} would be open again (${way.outcome})` : `tenant ${tenantId} is open again (${way.outcome})`)
  if (trialEnd) out(TRIAL_END[trialEnd])
}
