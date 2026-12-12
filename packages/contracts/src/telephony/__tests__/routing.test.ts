import { describe, expect, it } from 'vitest'
import { TelephonyMyRoutingWriteSchema } from '../routing'

const base = { doNotDisturb: false, ringSeconds: 20, dndDestination: null, noAnswerDestination: null }
describe('personal routing writes', () => {
  it('accepts explicit defaults and internal references', () => {
    expect(TelephonyMyRoutingWriteSchema.parse(base)).toEqual(base)
    expect(TelephonyMyRoutingWriteSchema.safeParse({ ...base, dndDestination: { type: 'queue', id: 2 } }).success).toBe(true)
  })
  it('rejects raw targets, external destinations, partial writes and invalid timeouts', () => {
    for (const value of [{ ...base, target: '123' }, { ...base, ringSeconds: 4 }, { ...base, ringSeconds: 61 },
      { ...base, ringSeconds: true }, { doNotDisturb: true },
      { ...base, dndDestination: { type: 'external', id: 2 } },
      { ...base, dndDestination: { type: 'extension', id: true } },
      { ...base, dndDestination: { type: 'extension', id: 1, target: '123' } }]) {
      expect(TelephonyMyRoutingWriteSchema.safeParse(value).success).toBe(false)
    }
  })
})
