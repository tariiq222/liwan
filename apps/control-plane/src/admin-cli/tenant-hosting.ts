import { changeHosting, type Hosting } from '../shared/tenant-move.js'
import { parseArgs, uuid, type CliCommand } from './args.js'

const WHERE: Record<Hosting, string> = { dedicated: 'hosted elsewhere', shared: 'hosted here' }

function hostingOption(text: string | undefined): Hosting {
  if (text !== 'dedicated' && text !== 'shared') throw new Error('--to dedicated|shared required')
  return text
}

/**
 * `tenant-hosting <tenant-id> --to dedicated|shared --reason ...`: `dedicated` hands a suspended workspace over to its own host and stops
 * serving, upgrading and backing up the copy here; `shared` takes it back, still suspended. No data is moved or deleted.
 */
export const tenantHosting: CliCommand = async ({ pool, config, out }, args) => {
  const parsed = parseArgs(args, { positional: ['tenant-id'], options: ['to'] })
  const tenantId = uuid(parsed.positional[0])
  const to = hostingOption(parsed.options.to)
  if (!config.tenantRegistryPath) throw new Error('registry_unavailable: LIWAN_TENANT_REGISTRY_PATH is not configured')
  const outcome = await changeHosting(pool, config.tenantRegistryPath, { tenantId, to, operator: parsed.operator, reason: parsed.reason, dryRun: parsed.dryRun })
  if (outcome === 'unchanged') { out(`already ${WHERE[to]}: tenant ${tenantId}`); return }
  out(parsed.dryRun ? `dry run: tenant ${tenantId} would be ${WHERE[to]}` : `tenant ${tenantId} is now ${WHERE[to]}`)
}
