import { describe, expect, it } from 'vitest'
import { ProductInvoicePolicySchema } from '@liwan/contracts'
import { INVOICE_POLICIES, invoicePolicyOffered } from '../productInvoicePolicy'

describe('invoicePolicyOffered', () => {
  it('offers the select for a saved goods product that carries the key', () => {
    expect(invoicePolicyOffered({ invoice_policy: 'ordered' }, 'goods')).toBe(true)
    expect(invoicePolicyOffered({ invoice_policy: 'delivered' }, 'goods')).toBe(true)
  })

  it('does not offer it without the key, for a service, or for a new product', () => {
    expect(invoicePolicyOffered({}, 'goods')).toBe(false)
    expect(invoicePolicyOffered({ invoice_policy: 'ordered' }, 'service')).toBe(false)
    expect(invoicePolicyOffered(null, 'goods')).toBe(false)
    expect(invoicePolicyOffered(undefined, 'goods')).toBe(false)
  })
})

describe('INVOICE_POLICIES', () => {
  it('lists exactly the wire values', () => {
    expect([...INVOICE_POLICIES]).toEqual(ProductInvoicePolicySchema.options)
  })
})
