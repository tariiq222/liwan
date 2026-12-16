import type { FinanceAssetCreate, FinanceAssetDetail, FinanceAssetUpdate } from '@liwan/contracts'
import { assetAnalyticDistribution, assetAnalyticShares, changedAssetAnalyticDistribution, validAssetShare, type AssetAnalyticShareDraft } from './assetAnalyticShares'

export const ASSET_CODE_MAX = 32

export interface AssetMetadataDraft {
  name: string
  code: string
  partnerId: number | null
  note: string
  analyticShares: AssetAnalyticShareDraft[]
}

/** The new-asset form as typed: amounts stay strings until they are validated. */
export interface AssetFormDraft extends AssetMetadataDraft {
  profileId: number | null
  purchaseValue: string
  salvageValue: string
  dateStart: string | null
  openingDate: string | null
}

export type AssetFormField = 'profile' | 'name' | 'code' | 'purchaseValue' | 'salvageValue' | 'dateStart' | 'analyticShares'
export type AssetFormErrors = Partial<Record<AssetFormField, true>>

export function emptyAssetDraft(today: string): AssetFormDraft {
  return { profileId: null, name: '', code: '', purchaseValue: '', salvageValue: '', dateStart: today, openingDate: null, partnerId: null, note: '', analyticShares: [] }
}

export function validateAssetDraft(draft: AssetFormDraft, analyticEnabled = true): AssetFormErrors {
  const purchase = Number(draft.purchaseValue)
  const salvage = Number(draft.salvageValue)
  return {
    ...(draft.profileId ? {} : { profile: true as const }),
    ...(draft.name.trim() ? {} : { name: true as const }),
    ...(draft.code.trim().length <= ASSET_CODE_MAX ? {} : { code: true as const }),
    ...(purchase > 0 && Number.isFinite(purchase) ? {} : { purchaseValue: true as const }),
    ...(salvage >= 0 && Number.isFinite(salvage) ? {} : { salvageValue: true as const }),
    ...(draft.dateStart ? {} : { dateStart: true as const }),
    ...(analyticEnabled && draft.analyticShares.some(share => !validAssetShare(share.percent)) ? { analyticShares: true as const } : {}),
  }
}

export const hasAssetErrors = (errors: AssetFormErrors) => Object.keys(errors).length > 0

export function buildAssetCreate(draft: AssetFormDraft, canSetOpeningDate = false, analyticEnabled = true): FinanceAssetCreate {
  const code = draft.code.trim()
  const note = draft.note.trim()
  return {
    profile_id: draft.profileId!,
    name: draft.name.trim(),
    ...(code ? { code } : {}),
    purchase_value: Number(draft.purchaseValue),
    ...(draft.salvageValue.trim() ? { salvage_value: Number(draft.salvageValue) } : {}),
    date_start: draft.dateStart!,
    ...(canSetOpeningDate && draft.openingDate ? { opening_date: draft.openingDate } : {}),
    ...(draft.partnerId ? { partner_id: draft.partnerId } : {}),
    ...(note ? { note } : {}),
    ...(analyticEnabled && draft.analyticShares.length ? { analytic_distribution: assetAnalyticDistribution(draft.analyticShares) } : {}),
  }
}

/** The edit form of a draft asset, filled with what it holds now; a salvage value of zero shows blank, like a new one. */
export function assetMetadataFromRecord(asset: FinanceAssetDetail): AssetMetadataDraft {
  return {
    name: asset.name,
    code: asset.code,
    partnerId: asset.partner?.id ?? null,
    note: asset.note,
    analyticShares: assetAnalyticShares(asset.analytic_distribution),
  }
}

export function assetDraftFromRecord(asset: FinanceAssetDetail): AssetFormDraft {
  return {
    ...assetMetadataFromRecord(asset),
    profileId: asset.profile.id,
    purchaseValue: String(asset.purchase_value),
    salvageValue: asset.salvage_value ? String(asset.salvage_value) : '',
    dateStart: asset.date_start,
    openingDate: asset.opening_date,
  }
}

/** The edit body sends only changed fields; clearing a nullable field sends null. */
export function buildAssetUpdate(draft: AssetFormDraft, initial: AssetFormDraft, canSetOpeningDate = false, { billLinked = false, analyticEnabled = true } = {}): FinanceAssetUpdate {
  const openingDate = draft.openingDate || null
  return {
    ...changedAssetMetadata(draft, initial, analyticEnabled),
    ...(!billLinked && draft.profileId !== initial.profileId ? { profile_id: draft.profileId! } : {}),
    ...(!billLinked && Number(draft.purchaseValue) !== Number(initial.purchaseValue) ? { purchase_value: Number(draft.purchaseValue) } : {}),
    ...(Number(draft.salvageValue) !== Number(initial.salvageValue) ? { salvage_value: Number(draft.salvageValue) } : {}),
    ...(draft.dateStart !== initial.dateStart ? { date_start: draft.dateStart! } : {}),
    ...(canSetOpeningDate && openingDate !== (initial.openingDate || null) ? { opening_date: openingDate } : {}),
  }
}

export function changedAssetMetadata(draft: AssetMetadataDraft, initial: AssetMetadataDraft, analyticEnabled: boolean) {
  return {
    ...(draft.name.trim() !== initial.name.trim() ? { name: draft.name.trim() } : {}),
    ...(draft.code.trim() !== initial.code.trim() ? { code: draft.code.trim() } : {}),
    ...(draft.partnerId !== initial.partnerId ? { partner_id: draft.partnerId } : {}),
    ...(draft.note.trim() !== initial.note.trim() ? { note: draft.note.trim() } : {}),
    ...(analyticEnabled ? changedAssetAnalyticDistribution(draft.analyticShares, initial.analyticShares) : {}),
  }
}

export const assetDraftDirty = (draft: AssetFormDraft, initial: AssetFormDraft) => JSON.stringify(draft) !== JSON.stringify(initial)
