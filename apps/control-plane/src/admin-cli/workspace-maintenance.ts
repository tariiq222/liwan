import { z } from 'zod'
import { closeMaintenance, effectsOver, openMaintenance, type MaintenanceEnd } from '../shared/workspace-maintenance.js'
import type { MissedTrialEnd } from '../commercial/trial-checkout.js'
import { logText } from '../log-text.js'
import { parseArgs, uuid, type CliCommand, type ParsedArgs } from './args.js'

const REASON_SHOWN = 1000
/** What `--off` did about a trial deadline that could not be sent while the workspace was closed. */
const TRIAL_END: Record<MissedTrialEnd, string> = {
  sent: 'its trial deadline, kept back while it was closed, was sent now',
  with_order: 'its trial deadline, kept back while it was closed, goes out with the order being delivered; if that order is cancelled, run --off again to send it, unless the workspace is closed for another maintenance by then: the --off that ends that one sends it',
  failed: 'its trial deadline, kept back while it was closed, could still not be sent (see trial.expiry_push_failed in the audit log): run the same command again',
  closed_again: 'its trial deadline, kept back while it was closed, was not sent: the workspace is closed for another maintenance by now, and the --off that ends it sends the deadline',
}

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

/** What holds the command back for a moment only: each of these refusals is settled by a second run of the same command. */
const PASSING: Record<string, string> = {
  tenant_busy: 'another process is working on this tenant',
  registry_lock_unavailable: 'the registry is being published',
  tenant_status_push_running: "the workspace's status is being pushed",
  tenant_admin_password_running: "an administrator's password is being set in the workspace",
}
const explainPassing = (error: unknown): never => {
  const code = error instanceof Error ? error.message : ''
  if (Object.hasOwn(PASSING, code)) throw new Error(`${code}: ${PASSING[code]}; nothing was changed, run the same command again`)
  throw error
}

/** What the wait cannot see from here: an effect whose gate was killed, or a step that runs inside a service's own container. */
const HOST_CHECK = 'before you touch its database, check on the host that no effect is running (deploy/control-plane/OPERATIONS.md, "Before the database is switched")'
const sleep = (seconds: number) => new Promise<void>(resolve => { setTimeout(resolve, seconds * 1000) })
const explainEnded = (error: unknown): never => {
  if (error instanceof Error && error.message === 'workspace_maintenance_ended')
    throw new Error('workspace_maintenance_ended: someone ended this maintenance while the command waited; do not touch the database, run the same command again to close the workspace')
  throw error
}

/**
 * `workspace-maintenance <tenant-id> --on [--artifact-time ISO] | --off [--outcome restored|reopened] --reason ...`: `--on` closes one workspace while its
 * database is switched, stops everything sent to it from here and returns only once what was sent before has ended; `--off` opens it again. No other workspace is touched.
 */
export const workspaceMaintenance: CliCommand = async ({ pool, config, out, wait = sleep }, args) => {
  const parsed = parseArgs(args, { positional: ['tenant-id'], options: ['artifact-time', 'outcome'], switches: ['on', 'off'] })
  const tenantId = uuid(parsed.positional[0])
  const way = direction(parsed)
  if (!config.tenantRegistryPath) throw new Error('registry_unavailable: LIWAN_TENANT_REGISTRY_PATH is not configured')
  const request = { tenantId, operator: parsed.operator, reason: parsed.reason, dryRun: parsed.dryRun }
  if (way.on) {
    const { result, standing } = await openMaintenance(pool, config.tenantRegistryPath, { ...request, artifactAt: way.artifactAt }).catch(explainPassing)
    if (!parsed.dryRun) await effectsOver(pool, standing.id, seconds => {
      out(`waiting ${seconds} seconds: what was started in tenant ${tenantId} before its route was closed may still be running, do not touch its database yet`)
      return wait(seconds)
    }).catch(explainEnded)
    if (result === 'unchanged') {
      const { opened_at, operator, reason } = standing
      out(`already closed for maintenance: tenant ${tenantId}, since ${opened_at.toISOString()} by ${operator}: ${logText(reason, REASON_SHOWN)}`)
    } else out(parsed.dryRun ? `dry run: tenant ${tenantId} would be closed for maintenance` : `tenant ${tenantId} is now closed for maintenance`)
    if (!parsed.dryRun) out(HOST_CHECK)
    return
  }
  const { result, trialEnd } = await closeMaintenance(pool, config.tenantRegistryPath, { ...request, outcome: way.outcome }).catch(explainPassing)
  if (result === 'unchanged') out(`no open maintenance: tenant ${tenantId}`)
  else out(parsed.dryRun ? `dry run: tenant ${tenantId} would be open again (${way.outcome})` : `tenant ${tenantId} is open again (${way.outcome})`)
  if (trialEnd) out(TRIAL_END[trialEnd])
}
