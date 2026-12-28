import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import { loadMapping, mapLines } from '../mapping.js'
import { compileRelease } from '../release-compiler.js'
import { clientOf, solution } from './catalog-fixture.js'

// The example the operator copies must be a mapping the code accepts, and it must name only invented codes.
const EXAMPLE = new URL('../../../../../deploy/control-plane/billing-source-mapping.example.json', import.meta.url)

// Expected roots are explicit: application ids and feature namespaces are not interchangeable.
const SELLABLE = [
  ['crm', 'crm.enabled'], ['inbox', 'inbox.enabled'], ['projects', 'pmo.enabled'],
  ['people', 'hr.enabled'], ['finance', 'finance.enabled'], ['appointments', 'appointments.enabled'],
  ['sales', 'sales.enabled'], ['helpdesk', 'helpdesk.enabled'], ['telephony', 'telephony.enabled'],
  ['inventory', 'inventory.enabled'], ['subscriptions', 'subscriptions.enabled'],
] as const

describe('billing-source-mapping.example.json', () => {
  it('parses with the mapping schema', () => {
    const mapping = loadMapping(EXAMPLE.pathname)
    expect(Object.keys(mapping.products).length).toBeGreaterThan(5)
    expect(new Set(Object.values(mapping.products).map(product => product.kind))).toEqual(new Set(['app', 'ignored', 'users', 'branches', 'storage', 'ai_pack', 'storage_pack']))
  })
  it('maps every sellable application and no unsold application', () => {
    const mapping = loadMapping(EXAMPLE.pathname)
    const sellable = solution.tiers.filter((tier: { sellable?: boolean }) => tier.sellable === true).map((tier: { id: string }) => tier.id)
    expect(sellable.sort()).toEqual(SELLABLE.map(([app]) => app).sort())
    expect(Object.fromEntries(Object.entries(mapping.products).filter(([, product]) => product.kind === 'app'))).toEqual(
      Object.fromEntries(SELLABLE.map(([app]) => [`APP-${app.toUpperCase()}`, { kind: 'app', app }])),
    )
  })

  it.each(SELLABLE)('compiles a sold %s alone against platform_v5', async (app, root) => {
    const mapping = loadMapping(EXAMPLE.pathname)
    const lines = mapLines(mapping, [{ product_code: `APP-${app.toUpperCase()}`, quantity: 1 }])
    expect(lines.unmapped).toEqual([])
    const entitlement = await compileRelease(clientOf(solution), mapping, lines.mapped, '00000000-0000-4000-8000-000000000002', undefined)
    expect(entitlement.features[root]).toBe(true)
    for (const [other, otherRoot] of SELLABLE) if (other !== app) expect(entitlement.features[otherRoot]).toBe(false)
    expect(entitlement.features['healthcare.enabled']).toBe(false)
  })

  it('carries no secret or address', () => {
    expect(readFileSync(EXAMPLE, 'utf8')).not.toMatch(/liwan_[sp]k_|https?:|@/)
  })
})
