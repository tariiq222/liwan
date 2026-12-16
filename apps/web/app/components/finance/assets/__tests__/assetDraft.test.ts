import { describe, expect, it } from 'vitest'
import { FinanceAssetUpdateSchema, FinanceAssetCreateSchema, type FinanceAssetDetail } from '@liwan/contracts'
import { assetDraftDirty, assetDraftFromRecord, buildAssetCreate, buildAssetUpdate, emptyAssetDraft, hasAssetErrors, validateAssetDraft } from '../assetDraft'

function valid() {
  return { ...emptyAssetDraft('2026-10-20'), profileId: 2, name: ' Laptops ', code: ' AST-1 ', purchaseValue: '12000.50', salvageValue: '500', partnerId: 3, note: ' new ' }
}

describe('asset form validation', () => {
  it('starts on the given day and asks for the profile, the name and the purchase value', () => {
    const errors = validateAssetDraft(emptyAssetDraft('2026-10-20'))
    expect(errors).toEqual({ profile: true, name: true, purchaseValue: true })
  })

  it('accepts a filled form and a blank salvage value', () => {
    expect(hasAssetErrors(validateAssetDraft(valid()))).toBe(false)
    expect(hasAssetErrors(validateAssetDraft({ ...valid(), salvageValue: '' }))).toBe(false)
  })

  it('refuses a purchase value of zero, a negative salvage value, a long code and a cleared date', () => {
    expect(validateAssetDraft({ ...valid(), purchaseValue: '0' })).toEqual({ purchaseValue: true })
    expect(validateAssetDraft({ ...valid(), salvageValue: '-1' })).toEqual({ salvageValue: true })
    expect(validateAssetDraft({ ...valid(), code: 'x'.repeat(33) })).toEqual({ code: true })
    expect(validateAssetDraft({ ...valid(), dateStart: null })).toEqual({ dateStart: true })
  })
})

describe('asset form payload', () => {
  it('builds a payload the contract accepts, trimmed', () => {
    const payload = buildAssetCreate(valid())
    expect(payload).toEqual({ profile_id: 2, name: 'Laptops', code: 'AST-1', purchase_value: 12000.5, salvage_value: 500, date_start: '2026-10-20', partner_id: 3, note: 'new' })
    expect(FinanceAssetCreateSchema.safeParse(payload).success).toBe(true)
  })

  it('leaves out what was not typed', () => {
    const payload = buildAssetCreate({ ...valid(), code: '', salvageValue: '', partnerId: null, note: ' ' })
    expect(payload).toEqual({ profile_id: 2, name: 'Laptops', purchase_value: 12000.5, date_start: '2026-10-20' })
  })

  it('includes an opening date on create only for a setup manager', () => {
    const draft = { ...valid(), openingDate: '2026-10-31' }
    expect(FinanceAssetCreateSchema.parse(buildAssetCreate(draft, true)).opening_date).toBe('2026-10-31')
    expect(buildAssetCreate(draft, false)).not.toHaveProperty('opening_date')
    expect(buildAssetCreate({ ...draft, openingDate: '' }, true)).not.toHaveProperty('opening_date')
  })

  it('tells a changed draft from the baseline', () => {
    const baseline = emptyAssetDraft('2026-10-20')
    expect(assetDraftDirty({ ...baseline }, baseline)).toBe(false)
    expect(assetDraftDirty({ ...baseline, name: 'x' }, baseline)).toBe(true)
  })
})

const stored: FinanceAssetDetail = {
  id: 7, name: 'Table', code: 'FUR-1', state: 'draft', profile: { id: 2, name: 'Furniture' }, partner: { id: 3, name: 'Vendor' },
  date_start: '2026-01-01', currency: 'SAR', purchase_value: 12000, salvage_value: 0, depreciation_base: 12000, value_depreciated: 0,
  value_residual: 12000, note: 'Boardroom', opening_date: null, date_remove: null, method: 'linear', method_time: 'year', method_number: 5, method_period: 'year',
  method_progress_factor: 0.3, prorata: false, analytic_distribution: [], bill_linked: false, lines: [], allowed_actions: ['edit'], blocked_actions: [],
}

describe('editing a draft asset', () => {
  it('fills the form from the record, a salvage value of zero blank', () => {
    expect(assetDraftFromRecord(stored)).toEqual({
      profileId: 2, name: 'Table', code: 'FUR-1', purchaseValue: '12000', salvageValue: '', dateStart: '2026-01-01', openingDate: null, partnerId: 3, note: 'Boardroom', analyticShares: [],
    })
    expect(assetDraftFromRecord({ ...stored, salvage_value: 500.5 }).salvageValue).toBe('500.5')
    expect(hasAssetErrors(validateAssetDraft(assetDraftFromRecord(stored)))).toBe(false)
  })

  it('sends nothing for an untouched form and only what changed otherwise', () => {
    const initial = assetDraftFromRecord(stored)
    expect(buildAssetUpdate(structuredClone(initial), initial)).toEqual({})
    const body = buildAssetUpdate({ ...initial, name: ' Desk ', purchaseValue: '9000', dateStart: '2026-03-01' }, initial)
    expect(body).toEqual({ name: 'Desk', purchase_value: 9000, date_start: '2026-03-01' })
    expect(FinanceAssetUpdateSchema.safeParse(body).success).toBe(true)
  })

  it('clears an emptied code, note, partner and salvage value instead of leaving them out', () => {
    const initial = assetDraftFromRecord({ ...stored, salvage_value: 500 })
    const body = buildAssetUpdate({ ...initial, code: '', note: ' ', partnerId: null, salvageValue: '' }, initial)
    expect(body).toEqual({ code: '', note: '', partner_id: null, salvage_value: 0 })
    expect(FinanceAssetUpdateSchema.safeParse(body).success).toBe(true)
  })

  it('moves to another profile only when it was chosen', () => {
    const initial = assetDraftFromRecord(stored)
    expect(buildAssetUpdate({ ...initial, profileId: 4 }, initial)).toEqual({ profile_id: 4 })
  })

  it('never writes bill-owned cost and profile on a draft', () => {
    const initial = assetDraftFromRecord({ ...stored, bill_linked: true })
    expect(buildAssetUpdate({ ...initial, profileId: 4, purchaseValue: '1', name: 'Desk' }, initial, false, { billLinked: true })).toEqual({ name: 'Desk' })
  })

  it('builds analytic shares on create and clears existing shares on edit only while analytics is enabled', () => {
    const analyticShares = [{ accountId: 3, label: 'Riyadh', percent: '50' }]
    expect(FinanceAssetCreateSchema.parse(buildAssetCreate({ ...valid(), analyticShares })).analytic_distribution).toEqual({ 3: 50 })
    expect(buildAssetCreate({ ...valid(), analyticShares }, false, false)).not.toHaveProperty('analytic_distribution')
    const initial = { ...valid(), analyticShares }
    expect(buildAssetUpdate({ ...initial, analyticShares: [] }, initial)).toEqual({ analytic_distribution: {} })
    expect(buildAssetUpdate({ ...initial, analyticShares: [] }, initial, false, { analyticEnabled: false })).toEqual({})
  })

  it('loads an opening date and lets a setup manager change or clear it', () => {
    const initial = assetDraftFromRecord({ ...stored, opening_date: '2026-02-01' })
    expect(initial.openingDate).toBe('2026-02-01')
    expect(buildAssetUpdate(initial, initial, true)).toEqual({})
    expect(buildAssetUpdate({ ...initial, openingDate: '2026-03-01' }, initial, true)).toEqual({ opening_date: '2026-03-01' })
    expect(FinanceAssetUpdateSchema.parse(buildAssetUpdate({ ...initial, openingDate: '' }, initial, true))).toEqual({ opening_date: null })
    expect(buildAssetUpdate({ ...initial, openingDate: null, name: 'Desk' }, initial, false)).toEqual({ name: 'Desk' })
  })
})

describe('a formatting-only asset edit', () => {
  it('builds an empty body, so the form treats it as unchanged', () => {
    const initial = assetDraftFromRecord(stored)
    const typed = { ...initial, purchaseValue: '12000.00', salvageValue: '0', name: 'Table ', note: 'Boardroom  ' }
    expect(assetDraftDirty(typed, initial)).toBe(true)
    expect(buildAssetUpdate(typed, initial)).toEqual({})
  })
})
