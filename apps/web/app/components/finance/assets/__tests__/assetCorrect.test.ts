import { FinanceAssetCorrectSchema, FinanceAssetDetailSchema } from '@liwan/contracts'
import { describe, expect, it } from 'vitest'
import { financeAssetsPreviewData } from '../../../../../e2e/finance-assets-ui-preview-data.mjs'
import { assetCorrectDraft, buildAssetCorrection, latestPostedDepreciation, validateAssetCorrection } from '../assetCorrect'

const path = '/api/v1/finance/assets/1'
const asset = () => FinanceAssetDetailSchema.parse(financeAssetsPreviewData(path, new URL(`http://mock${path}`)))

describe('asset corrections', () => {
  it('sends only changed metadata without requiring a reason', () => {
    const initial = assetCorrectDraft(asset())
    const draft = { ...initial, name: ' Revised ', partnerId: null }
    expect(validateAssetCorrection(draft, initial, 12000)).toEqual({})
    expect(FinanceAssetCorrectSchema.parse(buildAssetCorrection(draft, initial))).toEqual({ name: 'Revised', partner_id: null })
  })

  it('requires a reason for prospective estimate changes but not equivalent formatting', () => {
    const initial = assetCorrectDraft(asset())
    const draft = { ...initial, methodNumber: '8', salvageValue: '500' }
    expect(validateAssetCorrection(draft, initial, 12000)).toHaveProperty('reason')
    expect(FinanceAssetCorrectSchema.parse(buildAssetCorrection({ ...draft, reason: ' Revised useful life ' }, initial)))
      .toEqual({ method_number: 8, salvage_value: 500, reason: 'Revised useful life' })
    expect(buildAssetCorrection({ ...initial, salvageValue: '0.00', reason: 'Not a change' }, initial)).toEqual({})
  })

  it('validates monetary, duration and degressive factor bounds', () => {
    const initial = assetCorrectDraft(asset())
    expect(validateAssetCorrection({ ...initial, method: 'degressive', methodProgressFactor: '1', methodNumber: '2.5', salvageValue: '12001', reason: 'Updated' }, initial, 12000))
      .toMatchObject({ methodProgressFactor: expect.any(String), methodNumber: expect.any(String), salvageValue: expect.any(String) })
    expect(buildAssetCorrection({ ...initial, method: 'linear', methodProgressFactor: '0.5' }, initial)).toEqual({})
  })

  it('preserves unsupported methods and inactive analytics unless explicitly edited', () => {
    const initial = assetCorrectDraft({ ...asset(), method: 'degr-linear', analytic_distribution: [{ account: { id: 2, name: 'Riyadh', code: '' }, percent: 100 }] })
    const draft = { ...initial, analyticShares: [], name: 'Renamed' }
    expect(buildAssetCorrection(draft, initial, false)).toEqual({ name: 'Renamed' })
    expect(buildAssetCorrection(draft, initial, true)).toEqual({ name: 'Renamed', analytic_distribution: {} })
  })
})

it('targets the latest posted depreciation, not acquisition, draft or disposal, breaking ties by id', () => {
  const lines = asset().lines
  const posted = lines.filter(line => line.posted && line.type === 'depreciate')
  const last = posted.at(-1)!
  expect(latestPostedDepreciation([{ ...last, id: last.id + 1 }, ...[...lines].reverse()])?.id).toBe(last.id + 1)
  expect(latestPostedDepreciation(lines.filter(line => line.type !== 'depreciate'))).toBeUndefined()
})
