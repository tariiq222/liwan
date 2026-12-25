import { exportLine, exportTenant } from '../shared/tenant-move.js'
import { uuid, type CliCommand } from './args.js'

/** `tenant-export <tenant-id>`: prints what another control plane needs to adopt the workspace, one JSON line without a secret. It reads only, so it takes no reason. */
export const tenantExport: CliCommand = async ({ pool, out }, args) => {
  if (args.length !== 1) throw new Error('tenant-export takes exactly one argument: the tenant id')
  out(exportLine(await exportTenant(pool, uuid(args[0]))))
}
