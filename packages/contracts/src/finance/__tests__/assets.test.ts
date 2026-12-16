import {
  FinanceAssetComputeInputSchema,
  FinanceAssetComputeResultSchema,
  FinanceAssetCorrectSchema,
  FinanceAssetCreateSchema,
  FinanceAssetDetailSchema,
  FinanceAssetListSchema,
  FinanceAssetProfileListSchema,
  FinanceAssetReverseLineSchema,
  FinanceAssetUpdateSchema,
} from '..'

const REF = { id: 4, name: 'Furniture' }
const ASSET = {
  id: 3,
  name: 'Meeting table',
  code: 'FUR-1',
  state: 'open',
  profile: REF,
  partner: null,
  date_start: '2026-01-01',
  currency: 'SAR',
  purchase_value: 12000,
  salvage_value: 0,
  depreciation_base: 12000,
  value_depreciated: 2400,
  value_residual: 9600,
}
const LINE = {
  id: 8, type: 'depreciate', date: '2026-12-31', amount: 2400, depreciated_value: 0, remaining_value: 9600,
  posted: true, entry: { id: 70, name: 'TA/2026/12/0001' },
}
const PROFILE = {
  id: 4, name: 'Furniture 5 years', method: 'linear', method_time: 'year', method_number: 5, method_period: 'year',
  prorata: false, asset_account: REF, depreciation_account: REF, expense_account: REF, journal: REF,
  plus_value_account: null, min_value_account: null, active: true,
}

describe('finance asset schemas', () => {
  it('parse the list, the profiles and the detail with its board, and are strict', () => {
    expect(FinanceAssetListSchema.parse({ items: [ASSET], total: 1 })).toEqual({ items: [ASSET], total: 1 })
    expect(FinanceAssetProfileListSchema.parse({ items: [PROFILE], total: 1 })).toEqual({ items: [PROFILE], total: 1 })
    const detail = {
      ...ASSET, note: '', date_remove: null, opening_date: null, method: 'linear', method_time: 'year', method_number: 5, method_period: 'year', method_progress_factor: 0.3, prorata: false,
      analytic_distribution: [{ account: { id: 12, name: 'HQ', code: 'CC-1' }, percent: 100 }],
      bill_linked: false,
      lines: [LINE, { ...LINE, id: 9, type: 'create', posted: false, entry: null }],
      allowed_actions: ['dispose', 'correct', 'reverse_last_depreciation'],
      blocked_actions: [{ action: 'reset_to_draft', reason: 'has_posted_depreciation' }],
    }
    expect(FinanceAssetDetailSchema.parse(detail)).toEqual(detail)
    expect(() => FinanceAssetDetailSchema.parse({ ...detail, state: 'lost' })).toThrow()
    expect(() => FinanceAssetDetailSchema.parse({ ...detail, allowed_actions: ['edit_lines'] })).toThrow()
    expect(() => FinanceAssetDetailSchema.parse({ ...detail, lines: [{ ...LINE, type: 'sell' }] })).toThrow()
    expect(() => FinanceAssetListSchema.parse({ items: [{ ...ASSET, secret: 1 }], total: 1 })).toThrow()
  })

  it('accept an edit body of any creation keys, a null partner, and reject an empty or unknown one', () => {
    expect(FinanceAssetUpdateSchema.parse({ name: 'Table' })).toEqual({ name: 'Table' })
    expect(FinanceAssetUpdateSchema.parse({
      partner_id: null, salvage_value: 0, date_start: '2026-02-01', opening_date: '2025-12-31', profile_id: 4,
    })).toEqual({
      partner_id: null, salvage_value: 0, date_start: '2026-02-01', opening_date: '2025-12-31', profile_id: 4,
    })
    expect(FinanceAssetUpdateSchema.parse({ opening_date: null })).toEqual({ opening_date: null })
    expect(FinanceAssetUpdateSchema.parse({ analytic_distribution: { '12': 100 } })).toEqual({ analytic_distribution: { '12': 100 } })
    expect(FinanceAssetUpdateSchema.parse({ analytic_distribution: {} })).toEqual({ analytic_distribution: {} })
    expect(() => FinanceAssetUpdateSchema.parse({})).toThrow()
    expect(() => FinanceAssetUpdateSchema.parse({ state: 'open' })).toThrow()
    expect(() => FinanceAssetUpdateSchema.parse({ purchase_value: 0 })).toThrow()
    expect(() => FinanceAssetUpdateSchema.parse({ date_start: '01/02/2026' })).toThrow()
    expect(() => FinanceAssetUpdateSchema.parse({ opening_date: '31/12/2025' })).toThrow()
  })

  it('accept a create body and reject an unknown key, a zero value and a bad date', () => {
    const body = { profile_id: 4, name: 'Table', purchase_value: 12000, date_start: '2026-01-01' }
    expect(FinanceAssetCreateSchema.parse({ ...body, code: 'T-1', salvage_value: 0, opening_date: '2025-12-31', partner_id: null, note: 'x', analytic_distribution: { '12': 100 } }))
      .toEqual({ ...body, code: 'T-1', salvage_value: 0, opening_date: '2025-12-31', partner_id: null, note: 'x', analytic_distribution: { '12': 100 } })
    expect(FinanceAssetCreateSchema.parse({ ...body, opening_date: null })).toEqual({ ...body, opening_date: null })
    expect(() => FinanceAssetCreateSchema.parse({ ...body, state: 'open' })).toThrow()
    expect(() => FinanceAssetCreateSchema.parse({ ...body, purchase_value: 0 })).toThrow()
    expect(() => FinanceAssetCreateSchema.parse({ ...body, purchase_value: '12000' })).toThrow()
    expect(() => FinanceAssetCreateSchema.parse({ ...body, date_start: '01/01/2026' })).toThrow()
    expect(() => FinanceAssetCreateSchema.parse({ ...body, code: 'x'.repeat(33) })).toThrow()
    expect(() => FinanceAssetCreateSchema.parse({ profile_id: 4, name: 'Table' })).toThrow()
  })

  it('parse the depreciation run', () => {
    expect(FinanceAssetComputeInputSchema.parse({ date: '2026-12-31' })).toEqual({ date: '2026-12-31' })
    expect(() => FinanceAssetComputeInputSchema.parse({})).toThrow()
    expect(FinanceAssetComputeResultSchema.parse({ date: '2026-12-31', entries: [REF] }))
      .toEqual({ date: '2026-12-31', entries: [REF] })
  })
})

describe('asset disposal body', () => {
  it('accepts a sale with its proceeds account and a scrapping', async () => {
    const { FinanceAssetDisposeSchema } = await import('../assets')
    const sale = { date_remove: '2026-01-01', sale_value: 8000, sale_account_id: 3 }
    expect(FinanceAssetDisposeSchema.parse(sale)).toEqual(sale)
    expect(FinanceAssetDisposeSchema.parse({ date_remove: '2026-01-01', min_account_id: 9 })).toEqual({ date_remove: '2026-01-01', min_account_id: 9 })
  })

  it('refuses a sale without the proceeds account, a negative value and unknown keys', async () => {
    const { FinanceAssetDisposeSchema } = await import('../assets')
    expect(() => FinanceAssetDisposeSchema.parse({ date_remove: '2026-01-01', sale_value: 10 })).toThrow()
    expect(() => FinanceAssetDisposeSchema.parse({ date_remove: '2026-01-01', sale_value: -1, sale_account_id: 3 })).toThrow()
    expect(() => FinanceAssetDisposeSchema.parse({ date_remove: '2026-01-01', colour: 1 })).toThrow()
  })
})

describe('asset correction and line reversal bodies', () => {
  it('accepts metadata and estimate correction fields and enforces strict bounds', () => {
    expect(FinanceAssetCorrectSchema.parse({ name: 'Renamed table' })).toEqual({ name: 'Renamed table' })
    expect(FinanceAssetCorrectSchema.parse({
      code: 'FUR-2',
      partner_id: null,
      note: 'Revised useful life',
      analytic_distribution: { '12': 60, '13': 40 },
      salvage_value: 1200,
      method: 'degressive',
      method_number: 8,
      method_progress_factor: 0.35,
      reason: 'Annual IAS 16.51 useful life review',
    })).toEqual({
      code: 'FUR-2',
      partner_id: null,
      note: 'Revised useful life',
      analytic_distribution: { '12': 60, '13': 40 },
      salvage_value: 1200,
      method: 'degressive',
      method_number: 8,
      method_progress_factor: 0.35,
      reason: 'Annual IAS 16.51 useful life review',
    })
    expect(() => FinanceAssetCorrectSchema.parse({})).toThrow()
    expect(() => FinanceAssetCorrectSchema.parse({ reason: 'Only a reason' })).toThrow()
    expect(() => FinanceAssetCorrectSchema.parse({ purchase_value: 15000 })).toThrow()
    expect(() => FinanceAssetCorrectSchema.parse({ date_start: '2026-01-01' })).toThrow()
    expect(() => FinanceAssetCorrectSchema.parse({ profile_id: 4 })).toThrow()
    expect(() => FinanceAssetCorrectSchema.parse({ method: 'linear-limit' })).toThrow()
    expect(() => FinanceAssetCorrectSchema.parse({ method_number: 0 })).toThrow()
    expect(() => FinanceAssetCorrectSchema.parse({ method_number: 1201 })).toThrow()
    expect(() => FinanceAssetCorrectSchema.parse({ method_progress_factor: 0 })).toThrow()
    expect(() => FinanceAssetCorrectSchema.parse({ method_progress_factor: 1 })).toThrow()
    expect(() => FinanceAssetCorrectSchema.parse({ salvage_value: -1 })).toThrow()
    expect(() => FinanceAssetCorrectSchema.parse({ name: '' })).toThrow()
    expect(() => FinanceAssetCorrectSchema.parse({ code: 'x'.repeat(33) })).toThrow()
  })

  it('accepts an optional reversal date and reason and rejects unknown keys or bad dates', () => {
    expect(FinanceAssetReverseLineSchema.parse({})).toEqual({})
    expect(FinanceAssetReverseLineSchema.parse({ date: '2026-12-31', reason: 'Posted by mistake' }))
      .toEqual({ date: '2026-12-31', reason: 'Posted by mistake' })
    expect(() => FinanceAssetReverseLineSchema.parse({ date: '31/12/2026' })).toThrow()
    expect(() => FinanceAssetReverseLineSchema.parse({ extra: true })).toThrow()
  })
})
