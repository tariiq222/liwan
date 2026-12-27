import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { PurchaseSettings, PurchaseSettingsPreset } from '@liwan/contracts'
import { ApiError } from '../../useApi'
import { formatThresholdInput, parseThresholdInput } from '../purchaseSettingsInput'
import { purchasePresetChanges, purchasePresetPatch } from '../purchasePresetPreview'

// The shared settings form is replaced by the options the card hands it, so the save it wraps can be run directly.
type FormOptions = { save: (draft: object, latest: { revision: number }) => Promise<unknown> }
let formOptions: FormOptions
vi.mock('../../settings/useSettingsForm', () => ({ useSettingsForm: (options: FormOptions) => { formOptions = options; return {} } }))
const saveSettings = vi.fn()
vi.mock('../usePurchaseSettings', () => ({ useSavePurchaseSettings: () => ({ mutateAsync: saveSettings }) }))

const { usePurchaseSettingsCard } = await import('../usePurchaseSettingsCard')
const settings: PurchaseSettings = {
  order_approval: 'off', order_threshold: 0, currency: { id: 2, name: 'SAR', symbol: 'ر.س' }, receipt_mode: 'manual', receipt_mode_effective: 'manual',
  approval: { process: null, ready: false, blocked_companies: [] }, revision: 1, can_manage: true,
}

beforeEach(() => saveSettings.mockReset())

describe('purchase settings card', () => {
  it('saves its own fields with the revision of the latest settings', async () => {
    usePurchaseSettingsCard(['order_approval', 'order_threshold'] as const, { settings: () => settings, reload: async () => settings })
    saveSettings.mockResolvedValueOnce(settings)
    await formOptions.save({ order_approval: 'above_threshold', order_threshold: 500 }, { revision: 3 })
    expect(saveSettings).toHaveBeenCalledWith({ order_approval: 'above_threshold', order_threshold: 500, revision: 3 })
  })

  it('names what a 422 refused and clears it on the next save', async () => {
    const card = usePurchaseSettingsCard(['order_approval'] as const, { settings: () => settings, reload: async () => settings })
    saveSettings.mockRejectedValueOnce(new ApiError(422, 'approval_process_missing', 'no process', 'order_approval', { companies: [{ id: 4, name: 'Jeddah' }] }))
    await expect(formOptions.save({ order_approval: 'always' }, { revision: 1 })).rejects.toBeInstanceOf(ApiError)
    expect(card.refusal.value).toEqual({ field: 'order_approval', code: 'approval_process_missing', details: { companies: [{ id: 4, name: 'Jeddah' }] } })
    saveSettings.mockResolvedValueOnce(settings)
    await formOptions.save({ order_approval: 'off' }, { revision: 1 })
    expect(card.refusal.value).toBeNull()
  })

  it('leaves the refusal empty for a conflict, which the form handles', async () => {
    const card = usePurchaseSettingsCard(['order_approval'] as const, { settings: () => settings, reload: async () => settings })
    saveSettings.mockRejectedValueOnce(new ApiError(409, 'conflict', 'stale'))
    await expect(formOptions.save({ order_approval: 'always' }, { revision: 1 })).rejects.toBeInstanceOf(ApiError)
    expect(card.refusal.value).toBeNull()
  })
})

describe('the approval limit input', () => {
  it('reads a plain amount of zero or more and nothing else', () => {
    expect(parseThresholdInput('25000')).toBe(25000)
    expect(parseThresholdInput(' 1500.50 ')).toBe(1500.5)
    expect(parseThresholdInput('0')).toBe(0)
    for (const bad of ['', '  ', '-5', '1e3', '12,5', 'abc', '1.']) expect(parseThresholdInput(bad)).toBeNull()
  })

  it('writes a saved limit back as plain text', () => {
    expect(formatThresholdInput(25000)).toBe('25000')
    expect(formatThresholdInput(0)).toBe('0')
  })
})

describe('purchase presets', () => {
  // The contract holds one preset value today; the helper is generic over the keys the contract adds.
  const preset = { key: 'trading', values: { receipt_mode: 'manual' }, matches: false } as PurchaseSettingsPreset

  it('lists no change while the settings already hold the preset', () => {
    expect(purchasePresetChanges(preset, settings)).toEqual([])
  })

  it('lists and writes a value the settings do not hold, with the revision read', () => {
    const other = { ...settings, receipt_mode: 'stock', revision: 5 } as unknown as PurchaseSettings
    expect(purchasePresetChanges(preset, other)).toEqual([{ key: 'receipt_mode', from: 'stock', to: 'manual' }])
    expect(purchasePresetPatch(preset, other)).toEqual({ receipt_mode: 'manual', revision: 5 })
  })

  it('never writes the approval policy', () => {
    expect(Object.keys(purchasePresetPatch(preset, settings)).sort()).toEqual(['revision'])
  })
})
