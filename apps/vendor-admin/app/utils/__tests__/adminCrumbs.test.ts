import { describe, expect, it } from 'vitest'
import { adminCrumbs } from '../adminCrumbs'

const customers = { label: 'Customers', to: '/customers' }

describe('adminCrumbs', () => {
  it('shows only the section, unlinked, on its own page', () => {
    expect(adminCrumbs({ section: customers, title: 'Customers' })).toEqual([{ label: 'Customers', to: undefined }])
    expect(adminCrumbs({ section: customers, title: null })).toEqual([{ label: 'Customers', to: undefined }])
  })

  it('links the section once the page is deeper, and ends on the title', () => {
    expect(adminCrumbs({ section: customers, title: 'Noor Trading' })).toEqual([{ label: 'Customers', to: '/customers' }, { label: 'Noor Trading' }])
  })

  it('shows just the title when no section is active', () => {
    expect(adminCrumbs({ section: null, title: 'Anything' })).toEqual([{ label: 'Anything' }])
    expect(adminCrumbs({ section: null, title: null })).toEqual([])
  })
})
