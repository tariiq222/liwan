import { readFileSync } from 'node:fs'
import { catalogApplicationsFromSolution } from '@liwan/commercial-contracts/server'
import type { Queryable } from '../mapping.js'

// The release catalog the control plane publishes, not a fixture: a sold line must compile against what is really for sale.
export const solution = JSON.parse(readFileSync(new URL('../../../../../deploy/catalog/solutions/platform_v5.json', import.meta.url), 'utf8'))

/** Answers the two reads of the compiler: the latest published release (of the given catalog), and the storage the tenant's packs added. */
export function clientOf(catalog: typeof solution): Queryable {
  const release = {
    id: '00000000-0000-4000-8000-000000000001', catalog_version: 'v1', source_digest: 'a'.repeat(64), artifact_digest: 'b'.repeat(64),
    base_modules: catalog.base_modules, applications: catalogApplicationsFromSolution(catalog, 'v1'), created_at: new Date(0),
  }
  return { query: async (sql: string) => ({ rows: sql.includes('catalog_releases') ? [release] : [{ total: '0' }] }) } as unknown as Queryable
}
