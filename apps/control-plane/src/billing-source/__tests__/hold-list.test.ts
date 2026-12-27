import { readdirSync, readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import { PLATFORM_SUBSCRIPTION_HOLDS } from '@liwan/commercial-contracts/platform/read'

const MIGRATIONS = new URL('../../migrations/', import.meta.url)

/** The values of every CHECK on `hold`, oldest migration first: the last one is what the database holds. */
function holdChecks(): string[][] {
  return readdirSync(MIGRATIONS).filter(name => name.endsWith('.sql')).sort()
    .flatMap(name => [...readFileSync(new URL(name, MIGRATIONS), 'utf8').matchAll(/CHECK\s*\(\s*hold\s+IN\s*\(([^)]*)\)/g)])
    .map(match => [...match[1]!.matchAll(/'([^']*)'/g)].map(value => value[1]!))
}

describe('the holds of a subscription', () => {
  it('are the same in the contract, from which evaluate.ts takes its type, and in the newest CHECK of the migrations', () => {
    const newest = holdChecks().at(-1) ?? []
    // The list of schema_108 is broken over two lines: a pattern that reads only a part of it, or none, fails here.
    expect(newest).toHaveLength(12)
    expect([...newest].sort()).toEqual([...PLATFORM_SUBSCRIPTION_HOLDS].sort())
  })
})
