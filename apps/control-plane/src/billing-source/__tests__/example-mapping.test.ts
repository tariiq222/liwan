import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import { loadMapping } from '../mapping.js'

// The example the operator copies must be a mapping the code accepts, and it must name only invented codes.
const EXAMPLE = new URL('../../../../../deploy/control-plane/billing-source-mapping.example.json', import.meta.url)

describe('billing-source-mapping.example.json', () => {
  it('parses with the mapping schema', () => {
    const mapping = loadMapping(EXAMPLE.pathname)
    expect(Object.keys(mapping.products).length).toBeGreaterThan(5)
    expect(new Set(Object.values(mapping.products).map(product => product.kind))).toEqual(new Set(['app', 'ignored', 'users', 'branches', 'storage', 'ai_pack', 'storage_pack']))
  })
  it('carries no secret or address', () => {
    expect(readFileSync(EXAMPLE, 'utf8')).not.toMatch(/liwan_[sp]k_|https?:|@/)
  })
})
