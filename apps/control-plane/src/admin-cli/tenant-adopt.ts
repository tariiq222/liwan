import { sharedOnboardingEnabled } from '../shared/onboarding.js'
import { RegistryError } from '../shared/registry-store.js'
import { adoptTenant, MAX_EXPORT_BYTES, parseExport } from '../shared/tenant-move.js'
import { parseArgs, uuid, type CliCommand } from './args.js'

/** The export file on standard input, whole; a longer input than an export can be is refused before it is read to its end. */
async function readExport(): Promise<Buffer> {
  const chunks: Buffer[] = []
  let size = 0
  for await (const chunk of process.stdin as AsyncIterable<Buffer>) {
    size += chunk.length
    if (size > MAX_EXPORT_BYTES) throw new RegistryError('export_invalid')
    chunks.push(chunk)
  }
  return Buffer.concat(chunks)
}

/**
 * `tenant-adopt <tenant-id> --sha256 <hex> --reason ... < move.json`: records a workspace another control plane exported and publishes its
 * route here. It arrives suspended; `resume` opens it once its database is restored.
 */
export const tenantAdopt: CliCommand = async ({ pool, config, out }, args) => {
  const parsed = parseArgs(args, { positional: ['tenant-id'], options: ['sha256'] })
  const tenantId = uuid(parsed.positional[0])
  const { sha256 } = parsed.options
  if (!sha256 || !/^[a-f0-9]{64}$/.test(sha256)) throw new Error('--sha256 <64 hex characters> required')
  if (!config.tenantRegistryPath || !await sharedOnboardingEnabled(config)) throw new Error('shared_adapter_unavailable')
  const exported = parseExport(await readExport(), sha256)
  if (exported.tenant.id !== tenantId) throw new RegistryError('export_tenant_mismatch')
  const outcome = await adoptTenant(pool, config.tenantRegistryPath, { exported, sha256, operator: parsed.operator, reason: parsed.reason, dryRun: parsed.dryRun })
  if (outcome === 'unchanged') { out(`already adopted: tenant ${tenantId}`); return }
  out(parsed.dryRun ? `dry run: would adopt tenant ${tenantId}` : `adopted tenant ${tenantId}, suspended`)
}
