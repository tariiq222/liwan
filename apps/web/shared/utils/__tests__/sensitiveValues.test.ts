import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import { withholdSensitive } from '../sensitiveValues'

// The cases the Python port (odoo-addons/liwan_platform/outbound_scan.py) is tested against, from the same file.
const CASES = JSON.parse(readFileSync(new URL('../../../../../odoo-addons/liwan_platform/tests/outbound_cases.json', import.meta.url), 'utf8')) as { name: string; text: string; withheld: string }[]

describe('sensitive value scan, cases shared with Odoo', () => {
  it.each(CASES)('$name', ({ text, withheld }) => {
    expect(withholdSensitive(text)).toBe(withheld)
  })

  it('scans long digit and group runs in linear time', () => {
    const started = performance.now()
    withholdSensitive('4111 '.repeat(20_000))
    withholdSensitive('+1 '.repeat(20_000))
    withholdSensitive(`GB82${' AAAA'.repeat(20_000)}`)
    expect(performance.now() - started).toBeLessThan(1000)
  })
})
