import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import { catalogApplicationsFromSolution } from '@liwan/commercial-contracts/server'
import { billingSourceMappingSchema, mapLines, type Queryable } from '../mapping.js'
import { compileRelease } from '../release-compiler.js'

// The release catalog the control plane publishes, not a fixture: a sold line must compile against what is really for sale.
const solution = JSON.parse(readFileSync(new URL('../../../../../deploy/catalog/solutions/platform_v5.json', import.meta.url), 'utf8'))

/** Answers the two reads of the compiler: the latest published release (of the given catalog), and the storage the tenant's packs added. */
function clientOf(catalog: typeof solution): Queryable {
  const release = {
    id: '00000000-0000-4000-8000-000000000001', catalog_version: 'v1', source_digest: 'a'.repeat(64), artifact_digest: 'b'.repeat(64),
    base_modules: catalog.base_modules, applications: catalogApplicationsFromSolution(catalog, 'v1'), created_at: new Date(0),
  }
  return { query: async (sql: string) => ({ rows: sql.includes('catalog_releases') ? [release] : [{ total: '0' }] }) } as unknown as Queryable
}

const mapping = billingSourceMappingSchema.parse({
  version: 1,
  base: { users: 3, storage_mb: 10240, extra_branches: 0 },
  platform_limits: { 'ai.messages.monthly': 500, 'ai.tokens.monthly': 2500000, 'ai.assist.monthly': 100, 'ai.tool_calls.per_run': 8, 'ai.output_tokens.per_run': 2000 },
  products: { 'APP-INVENTORY': { kind: 'app', app: 'inventory' }, 'APP-SUBSCRIPTIONS': { kind: 'app', app: 'subscriptions' } },
})

const compile = (catalog: typeof solution, code: string) => compileRelease(clientOf(catalog), mapping, mapLines(mapping, [{ product_code: code, quantity: 1 }]).mapped, '00000000-0000-4000-8000-000000000002')

describe('compileRelease against the release catalog', () => {
  it.each([['inventory', 'APP-INVENTORY', 'liwan_inventory', 'subscriptions'], ['subscriptions', 'APP-SUBSCRIPTIONS', 'liwan_subscriptions', 'inventory']])('grants a sold %s line its key and module', async (app, code, module, other) => {
    const entitlement = await compile(solution, code)
    expect(entitlement.features[`${app}.enabled`]).toBe(true)
    expect(entitlement.features[`${other}.enabled`]).toBe(false)
    expect(entitlement.modules).toContain(module)
  })

  it('refuses a line of an application the release does not sell', async () => {
    const unsold = { ...solution, tiers: solution.tiers.map((tier: { id: string }) => tier.id === 'inventory' ? { ...tier, sellable: false } : tier) }
    await expect(compile(unsold, 'APP-INVENTORY')).rejects.toThrow('app_not_selectable')
  })
})
