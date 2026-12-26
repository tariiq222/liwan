import { describe, expect, it } from 'vitest'
import { SALES_SUBSCRIPTION_LIMITS, type SalesSubscriptionTerms } from '@liwan/contracts'
import {
  hasSalesSubscriptionDraftErrors,
  salesSubscriptionDraftFromTerms,
  salesSubscriptionDraftSnapshot,
  salesSubscriptionPutBody,
  validateSalesSubscriptionDraft,
} from '../salesSubscriptionDraft'

const TODAY = '2026-12-26'
const TERMS: SalesSubscriptionTerms = {
  cycle: 'quarterly',
  founding_ends_on: '2027-01-15',
  admin_name: 'Sara',
  admin_login: 'sara@example.com',
  workspace_slug: 'al-nakheel',
  currency: 'SAR',
  lines: [{ product_id: 1, name: 'Plan', quantity: 2, unit_price: 100 }],
}

describe('salesSubscriptionDraft', () => {
  it('starts empty for a quotation without terms and loads existing terms when present', () => {
    expect(salesSubscriptionDraftFromTerms(null)).toEqual({
      cycle: 'monthly',
      foundingEndsOn: null,
      adminName: '',
      adminLogin: '',
      workspaceSlug: '',
    })
    expect(salesSubscriptionDraftFromTerms(TERMS)).toEqual({
      cycle: 'quarterly',
      foundingEndsOn: '2027-01-15',
      adminName: 'Sara',
      adminLogin: 'sara@example.com',
      workspaceSlug: 'al-nakheel',
    })
    expect(salesSubscriptionDraftFromTerms({ ...TERMS, admin_name: null, admin_login: null, workspace_slug: null })).toMatchObject({
      adminName: '',
      adminLogin: '',
      workspaceSlug: '',
    })
  })

  it('validates every field with SalesOrderSubscriptionPutSchema and rejects dates before today', () => {
    const empty = validateSalesSubscriptionDraft(salesSubscriptionDraftFromTerms(null), TODAY)
    expect(empty).toEqual({
      cycle: false,
      foundingEndsOn: true,
      adminName: true,
      adminLogin: true,
      workspaceSlug: false,
    })
    expect(hasSalesSubscriptionDraftErrors(empty)).toBe(true)

    const valid = salesSubscriptionDraftFromTerms(TERMS)
    expect(hasSalesSubscriptionDraftErrors(validateSalesSubscriptionDraft(valid, TODAY))).toBe(false)
    expect(validateSalesSubscriptionDraft({ ...valid, foundingEndsOn: TODAY }, TODAY).foundingEndsOn).toBe(false)
    expect(validateSalesSubscriptionDraft({ ...valid, foundingEndsOn: '2026-12-25' }, TODAY).foundingEndsOn).toBe(true)
    expect(validateSalesSubscriptionDraft({ ...valid, adminName: 'x'.repeat(SALES_SUBSCRIPTION_LIMITS.adminName + 1) }, TODAY).adminName).toBe(true)
    expect(validateSalesSubscriptionDraft({ ...valid, adminLogin: 'not-an-email' }, TODAY).adminLogin).toBe(true)
    expect(validateSalesSubscriptionDraft({ ...valid, workspaceSlug: '1234' }, TODAY).workspaceSlug).toBe(true)
    expect(validateSalesSubscriptionDraft({ ...valid, workspaceSlug: 'ab' }, TODAY).workspaceSlug).toBe(true)
    expect(validateSalesSubscriptionDraft({ ...valid, workspaceSlug: '   ' }, TODAY).workspaceSlug).toBe(false)
  })

  it('builds a clean PUT body, trimming fields, lowercasing the slug, and omitting a blank slug', () => {
    const body = salesSubscriptionPutBody({
      cycle: 'yearly',
      foundingEndsOn: '2027-01-15',
      adminName: '  Sara  ',
      adminLogin: '  sara@example.com ',
      workspaceSlug: '  Al-Nakheel ',
    })
    expect(body).toEqual({
      cycle: 'yearly',
      founding_ends_on: '2027-01-15',
      admin_name: 'Sara',
      admin_login: 'sara@example.com',
      workspace_slug: 'al-nakheel',
    })

    const withoutSlug = salesSubscriptionPutBody({
      cycle: 'monthly',
      foundingEndsOn: '2027-01-15',
      adminName: 'Sara',
      adminLogin: 'sara@example.com',
      workspaceSlug: '   ',
    })
    expect(withoutSlug).toEqual({
      cycle: 'monthly',
      founding_ends_on: '2027-01-15',
      admin_name: 'Sara',
      admin_login: 'sara@example.com',
    })
    expect(withoutSlug).not.toHaveProperty('workspace_slug')
  })

  it('detects unsaved changes through its snapshot', () => {
    const initial = salesSubscriptionDraftFromTerms(TERMS)
    expect(salesSubscriptionDraftSnapshot(initial)).toBe(salesSubscriptionDraftSnapshot({ ...initial }))
    expect(salesSubscriptionDraftSnapshot({ ...initial, workspaceSlug: 'other-slug' })).not.toBe(salesSubscriptionDraftSnapshot(initial))
  })
})
