import { describe, expect, it } from 'vitest'
import { orderKindSchema } from '@liwan/commercial-contracts'
import ar from '../../../i18n/locales/ar/vendor.json'
import en from '../../../i18n/locales/en/vendor.json'

// The timeline and the pending-order card name an order by its kind; a kind without words would show the key.
describe('the words for an order kind', () => {
  it('exist in Arabic and English for every kind the contract names', () => {
    for (const [name, locale] of [['ar', ar], ['en', en]] as const) {
      const words = locale.vendor.customers.order.kind as Record<string, string>
      for (const kind of orderKindSchema.options) expect(words[kind], `${name} ${kind}`).toBeTruthy()
      expect(Object.keys(words).sort(), name).toEqual([...orderKindSchema.options].sort())
    }
  })
})
