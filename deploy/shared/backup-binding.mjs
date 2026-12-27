// Resolve the capture source from the same published registry the guard trusts.
// The operator supplies the registry path; no user-supplied DB or filestore name.
// `<registry> <tenantId>` resolves one tenant; `--list <registry>` prints every non-retired tenant;
// `--databases <registry>` prints every database the registry binds, retired tenants included, one per line.
// Exit 2 is a registry that cannot be read. The one-tenant form exits 40 when a readable registry does not bind the tenant
// (Node.js never exits with 40 by itself, so a broken runtime cannot give that answer).
import { readTenantRegistrySnapshot } from '../../apps/web/server/utils/tenantRegistry.ts'

const EXIT_UNAVAILABLE = 2
const EXIT_UNBOUND = 40

const args = process.argv.slice(2)
const mode = ['--list', '--databases'].includes(args[0]) ? args[0] : null
const [registryPath, tenantId] = mode ? args.slice(1) : args
try {
  const { hosts } = readTenantRegistrySnapshot(registryPath)
  if (mode === '--databases') {
    // A retired tenant keeps its database until the drop step, so the database is still bound.
    const bound = Object.values(hosts).map(row => row.database).sort()
    process.stdout.write(bound.map(database => `${database}\n`).join(''))
  } else if (mode === '--list') {
    // A tenant owns one database however many hostnames point at it; a retired tenant is not a backup target.
    const live = new Map()
    for (const row of Object.values(hosts)) {
      if (row.retired !== true && !live.has(row.tenantId)) live.set(row.tenantId, { tenantId: row.tenantId, database: row.database, filestore: row.filestore, enabled: row.enabled })
    }
    process.stdout.write(JSON.stringify([...live.values()]))
  } else {
    // Suspension blocks requests, not protection of the tenant’s existing data: `enabled` is deliberately ignored.
    const target = Object.values(hosts).find(row => row.tenantId === tenantId)
    if (target) {
      // A retired tenant (its workspace is being or has been deleted) is still resolved so the pipeline can name the outcome; only the pipeline refuses it.
      process.stdout.write(JSON.stringify({ database: target.database, filestore: target.filestore, retired: target.retired === true }))
    } else {
      process.stderr.write('the tenant has no published binding\n')
      process.exitCode = EXIT_UNBOUND
    }
  }
} catch {
  process.stderr.write('tenant registry is unavailable\n')
  process.exitCode = EXIT_UNAVAILABLE
}
