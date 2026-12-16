import type { FinanceAssetCorrect, FinanceAssetDetail } from '@liwan/contracts'
import { validAssetShare } from './assetAnalyticShares'
import { ASSET_CODE_MAX, assetMetadataFromRecord, changedAssetMetadata, type AssetMetadataDraft } from './assetDraft'

export interface AssetCorrectDraft extends AssetMetadataDraft {
  salvageValue: string
  method: FinanceAssetDetail['method']
  methodNumber: string
  methodProgressFactor: string
  reason: string
}

export type AssetCorrectErrors = Partial<Record<keyof AssetCorrectDraft, string>>

export function assetCorrectDraft(asset: FinanceAssetDetail): AssetCorrectDraft {
  return {
    ...assetMetadataFromRecord(asset),
    salvageValue: String(asset.salvage_value),
    method: asset.method,
    methodNumber: String(asset.method_number),
    methodProgressFactor: String(asset.method_progress_factor),
    reason: '',
  }
}

export function changedAssetEstimates(draft: AssetCorrectDraft, initial: AssetCorrectDraft) {
  const { method } = draft
  return {
    ...(Number(draft.salvageValue) !== Number(initial.salvageValue) ? { salvage_value: Number(draft.salvageValue) } : {}),
    ...(method !== initial.method && (method === 'linear' || method === 'degressive') ? { method } : {}),
    ...(Number(draft.methodNumber) !== Number(initial.methodNumber) ? { method_number: Number(draft.methodNumber) } : {}),
    ...(method === 'degressive' && Number(draft.methodProgressFactor) !== Number(initial.methodProgressFactor)
      ? { method_progress_factor: Number(draft.methodProgressFactor) } : {}),
  }
}

export function buildAssetCorrection(draft: AssetCorrectDraft, initial: AssetCorrectDraft, analyticEnabled = true): FinanceAssetCorrect {
  const body = { ...changedAssetMetadata(draft, initial, analyticEnabled), ...changedAssetEstimates(draft, initial) }
  const reason = draft.reason.trim()
  return reason && Object.keys(body).length ? { ...body, reason } : body
}

export function validateAssetCorrection(draft: AssetCorrectDraft, initial: AssetCorrectDraft, purchaseValue: number, analyticEnabled = true): AssetCorrectErrors {
  const errors: AssetCorrectErrors = {}
  const salvage = Number(draft.salvageValue)
  const duration = Number(draft.methodNumber)
  const factor = Number(draft.methodProgressFactor)
  const changed = changedAssetEstimates(draft, initial)
  if (draft.name.trim() !== initial.name.trim() && !draft.name.trim()) errors.name = 'financeAssets.form.nameRequired'
  if (draft.code.trim() !== initial.code.trim() && draft.code.trim().length > ASSET_CODE_MAX) errors.code = 'financeAssets.form.codeTooLong'
  if ('salvage_value' in changed && !(salvage >= 0 && salvage <= purchaseValue)) errors.salvageValue = 'financeAssets.correct.salvageInvalid'
  if ('method_number' in changed && !(Number.isInteger(duration) && duration >= 1 && duration <= 1200)) errors.methodNumber = 'financeAssets.correct.durationInvalid'
  if (draft.method === 'degressive' && ('method' in changed || 'method_progress_factor' in changed) && !(factor > 0 && factor < 1)) errors.methodProgressFactor = 'financeAssets.correct.factorInvalid'
  if (analyticEnabled && draft.analyticShares.some(share => !validAssetShare(share.percent))) errors.analyticShares = 'financeAssets.analytic.percentInvalid'
  if (Object.keys(changed).length && !draft.reason.trim()) errors.reason = 'financeAssets.errors.reasonRequired'
  return errors
}

export function latestPostedDepreciation(lines: FinanceAssetDetail['lines']) {
  return lines.reduce<FinanceAssetDetail['lines'][number] | undefined>((latest, line) => {
    if (line.type !== 'depreciate' || !line.posted || !line.entry) return latest
    return !latest || line.date > latest.date || (line.date === latest.date && line.id > latest.id) ? line : latest
  }, undefined)
}
