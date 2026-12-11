import { describe, expect, it } from 'vitest'
import { isTestDocument } from '../invoiceTones'

describe('test document badge', () => {
  it('marks a document of the sandbox or the simulation, never a production or a non-ZATCA one', () => {
    expect(isTestDocument('sandbox')).toBe(true)
    expect(isTestDocument('preprod')).toBe(true)
    expect(isTestDocument('prod')).toBe(false)
    expect(isTestDocument(null)).toBe(false)
  })
})
