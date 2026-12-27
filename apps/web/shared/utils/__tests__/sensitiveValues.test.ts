import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import { carriesWithheld, withholdSensitive } from '../sensitiveValues'

// The cases the Python port (odoo-addons/liwan_platform/outbound_scan.py) is tested against, from the same file.
const CASES = JSON.parse(readFileSync(new URL('../../../../../odoo-addons/liwan_platform/tests/outbound_cases.json', import.meta.url), 'utf8')) as { name: string; text: string; withheld: string }[]

describe('sensitive value scan, cases shared with Odoo', () => {
  it.each(CASES)('$name', ({ text, withheld }) => {
    expect(withholdSensitive(text)).toBe(withheld)
  })

  it('withholds values only, never a sentence: error reports share this scan', () => {
    expect(withholdSensitive('الموظف مريض، هويته 1000000008')).toBe('الموظف مريض، هويته [national_id withheld]')
  })

  it('scans long digit and group runs in linear time', () => {
    const started = performance.now()
    withholdSensitive('4111 '.repeat(20_000))
    withholdSensitive('+1 '.repeat(20_000))
    withholdSensitive(`GB82${' AAAA'.repeat(20_000)}`)
    expect(performance.now() - started).toBeLessThan(1000)
  })
})

describe('carriesWithheld', () => {
  it.each(['[national_id withheld]', '[iban withheld]', '[card withheld]', '[sensitive text withheld]'])('knows %s', (marker) => {
    expect(carriesWithheld(`العقد جاهز. ${marker} غدا`)).toBe(true)
  })

  it.each(['', 'العقد جاهز', '[phone withheld]', '[email withheld]', '[phone:3q2-7wAAECAwQFBgcICQoLDA0ODw]', 'sensitive text withheld'])('takes %j for nothing withheld', (text) => {
    expect(carriesWithheld(text)).toBe(false)
  })
})
