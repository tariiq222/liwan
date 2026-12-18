import type { MaybeRefOrGetter } from 'vue'
import { computed, toValue } from 'vue'
import { keepPreviousData, useMutation, useQuery, useQueryClient, type QueryClient } from '@tanstack/vue-query'
import {
  HrExpenseAttachmentSchema,
  HrExpenseCategoryListSchema,
  HrExpenseCategorySchema,
  HrExpenseClaimListSchema,
  HrExpenseClaimSchema,
  HrExpenseFinanceSettingsSchema,
  HrExpensePostingPreviewSchema,
  HrExpenseSettingsSchema,
  type HrExpenseAttachmentUpload,
  type HrExpenseCategoryCreate,
  type HrExpenseCategoryPatch,
  type HrExpenseClaim,
  type HrExpenseClaimCreate,
  type HrExpenseClaimPatch,
  type HrExpenseClaimPayment,
  type HrExpenseClaimState,
  type HrExpenseFinanceSettings,
  type HrExpenseFinanceSettingsPatch,
  type HrExpenseSettings,
  type HrExpenseSettingsPatch,
  type HrCustodyState,
} from '@liwan/contracts'
import { ApiError } from './useApi'

type Api = ReturnType<typeof useApi>['$api']

/** The page size the claim list asks for; the server caps it at 200. */
export const HR_EXPENSES_PAGE_SIZE = 25
const MAX_LIMIT = 100
const EXPENSES_PATH = '/api/v1/hr/expenses'
const CLAIMS_PATH = `${EXPENSES_PATH}/claims`

export const hrExpenseKeys = {
  claims: ['hr', 'expenses', 'claims'] as const,
  list: (query: HrExpenseClaimQuery) => ['hr', 'expenses', 'claims', 'list', query] as const,
  detail: (id: number) => ['hr', 'expenses', 'claims', 'detail', id] as const,
  preview: (id: number) => ['hr', 'expenses', 'claims', 'preview', id] as const,
  categories: ['hr', 'expenses', 'categories'] as const,
  settings: ['hr', 'expenses', 'settings'] as const,
  financeSettings: ['hr', 'expenses', 'finance-settings'] as const,
}

/** The custody cache keys live here, one way: a claim write refreshes custody, and the custody composable imports from this file. */
export const hrCustodyKeys = {
  all: ['hr', 'custody'] as const,
  list: (query: HrCustodyQuery) => ['hr', 'custody', 'list', query] as const,
  detail: (id: number) => ['hr', 'custody', 'detail', id] as const,
}

export interface HrCustodyQuery {
  state?: HrCustodyState
  employee_id?: number
  mine?: '1'
  limit?: number
  offset?: number
}

export interface HrExpenseClaimQuery {
  state?: HrExpenseClaimState
  employee_id?: number
  mine?: '1'
  limit?: number
  offset?: number
}

export interface HrExpenseClaimInput {
  state?: HrExpenseClaimState | 'all'
  employeeId?: number | null
  mine?: boolean
  limit?: number
  offset?: number
}

/** The query string of one claim list request: unset filters are absent and paging is clamped. */
export function hrExpenseClaimQuery(input: HrExpenseClaimInput): HrExpenseClaimQuery {
  const asked = input.limit
  const limit = Number.isFinite(asked) && (asked as number) > 0 ? Math.min(Math.trunc(asked as number), MAX_LIMIT) : HR_EXPENSES_PAGE_SIZE
  const offset = Number.isInteger(input.offset) && (input.offset as number) > 0 ? (input.offset as number) : 0
  return {
    state: input.state && input.state !== 'all' ? input.state : undefined,
    employee_id: input.employeeId ?? undefined,
    mine: input.mine ? '1' : undefined,
    limit,
    offset,
  }
}

/** A stale revision or a record in the wrong state answers 409. */
export function isHrExpenseConflict(error: unknown): boolean {
  return error instanceof ApiError && error.status === 409
}

/** A write answers with the full claim: replace it in the cache, then refresh every claim list. */
function replaceClaim(qc: QueryClient, claim: HrExpenseClaim) {
  qc.setQueryData(hrExpenseKeys.detail(claim.id), claim)
  void qc.invalidateQueries({ queryKey: hrExpenseKeys.claims })
}

/** A 409 means the cached revision is stale: refresh the claims, then let the caller show the message. */
async function refreshOnConflict<T>(qc: QueryClient, run: () => Promise<T>): Promise<T> {
  try {
    return await run()
  } catch (error) {
    if (isHrExpenseConflict(error)) void qc.invalidateQueries({ queryKey: hrExpenseKeys.claims })
    throw error
  }
}

function writeClaim($api: Api, qc: QueryClient, path: string, method: 'POST' | 'PATCH', body: object) {
  return refreshOnConflict(qc, async () => {
    const claim = await $api(path, { method, body, schema: HrExpenseClaimSchema })
    replaceClaim(qc, claim)
    return claim
  })
}

export async function createHrExpenseClaim($api: Api, qc: QueryClient, body: HrExpenseClaimCreate) {
  const claim = await $api(CLAIMS_PATH, { method: 'POST', body, schema: HrExpenseClaimSchema })
  replaceClaim(qc, claim)
  return claim
}

export const patchHrExpenseClaim = ($api: Api, qc: QueryClient, id: number, body: HrExpenseClaimPatch) =>
  writeClaim($api, qc, `${CLAIMS_PATH}/${id}`, 'PATCH', body)

/** The steps that need only the revision the caller read. */
export type HrExpenseClaimStep = 'submit' | 'withdraw' | 'cancel' | 'approve'

export const stepHrExpenseClaim = ($api: Api, qc: QueryClient, id: number, step: HrExpenseClaimStep, revision: number) =>
  writeClaim($api, qc, `${CLAIMS_PATH}/${id}/${step}`, 'POST', { revision })
export const refuseHrExpenseClaim = ($api: Api, qc: QueryClient, id: number, revision: number, reason: string) =>
  writeClaim($api, qc, `${CLAIMS_PATH}/${id}/refuse`, 'POST', { revision, reason })

/** Posting moves the custody balance (a custody claim) and the accounting links, so custody lists refresh too. */
export async function postHrExpenseClaim($api: Api, qc: QueryClient, id: number, revision: number) {
  const claim = await writeClaim($api, qc, `${CLAIMS_PATH}/${id}/post`, 'POST', { revision })
  void qc.invalidateQueries({ queryKey: hrCustodyKeys.all })
  return claim
}
export const payHrExpenseClaim = ($api: Api, qc: QueryClient, id: number, body: HrExpenseClaimPayment) =>
  writeClaim($api, qc, `${CLAIMS_PATH}/${id}/payment`, 'POST', body)

function receiptsPath(claimId: number, lineId: number) {
  return `${CLAIMS_PATH}/${claimId}/lines/${lineId}/attachments`
}

/** A receipt is part of the claim's line, so the claim is read again after an upload or a delete. */
export async function uploadHrExpenseReceipt($api: Api, qc: QueryClient, claimId: number, lineId: number, body: HrExpenseAttachmentUpload) {
  const attachment = await $api(receiptsPath(claimId, lineId), { method: 'POST', body, schema: HrExpenseAttachmentSchema })
  await qc.invalidateQueries({ queryKey: hrExpenseKeys.detail(claimId) })
  return attachment
}

export async function deleteHrExpenseReceipt($api: Api, qc: QueryClient, claimId: number, lineId: number, attachmentId: number) {
  await $api(`${receiptsPath(claimId, lineId)}/${attachmentId}`, { method: 'DELETE' })
  await qc.invalidateQueries({ queryKey: hrExpenseKeys.detail(claimId) })
}

export async function createHrExpenseCategory($api: Api, qc: QueryClient, body: HrExpenseCategoryCreate) {
  const category = await $api(`${EXPENSES_PATH}/categories`, { method: 'POST', body, schema: HrExpenseCategorySchema })
  void qc.invalidateQueries({ queryKey: hrExpenseKeys.categories })
  return category
}

export function patchHrExpenseCategory($api: Api, qc: QueryClient, id: number, body: HrExpenseCategoryPatch) {
  return refreshOnConflict(qc, async () => {
    const category = await $api(`${EXPENSES_PATH}/categories/${id}`, { method: 'PATCH', body, schema: HrExpenseCategorySchema })
    void qc.invalidateQueries({ queryKey: hrExpenseKeys.categories })
    return category
  })
}

export async function patchHrExpenseSettings($api: Api, qc: QueryClient, body: HrExpenseSettingsPatch) {
  const settings = await $api(`${EXPENSES_PATH}/settings`, { method: 'PATCH', body, schema: HrExpenseSettingsSchema })
  qc.setQueryData(hrExpenseKeys.settings, settings)
  // The mapping lives on the same row: its revision moved with this save.
  qc.setQueryData(hrExpenseKeys.financeSettings, (mapping?: HrExpenseFinanceSettings) => mapping && { ...mapping, revision: settings.revision })
  return settings
}

export async function patchHrExpenseFinanceSettings($api: Api, qc: QueryClient, body: HrExpenseFinanceSettingsPatch) {
  const settings = await $api(`${EXPENSES_PATH}/finance-settings`, { method: 'PATCH', body, schema: HrExpenseFinanceSettingsSchema })
  qc.setQueryData(hrExpenseKeys.financeSettings, settings)
  qc.setQueryData(hrExpenseKeys.settings, (policy?: HrExpenseSettings) => policy && { ...policy, revision: settings.revision })
  return settings
}

export function useHrExpenseClaims(input: MaybeRefOrGetter<HrExpenseClaimInput>, enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => hrExpenseKeys.list(hrExpenseClaimQuery(toValue(input)))),
    placeholderData: keepPreviousData,
    enabled: computed(() => toValue(enabled)),
    queryFn: () => $api(CLAIMS_PATH, { query: { ...hrExpenseClaimQuery(toValue(input)) }, schema: HrExpenseClaimListSchema }),
  })
}

export function useHrExpenseClaim(id: MaybeRefOrGetter<number | null>) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => hrExpenseKeys.detail(toValue(id) ?? 0)),
    enabled: computed(() => !!toValue(id)),
    queryFn: () => $api(`${CLAIMS_PATH}/${toValue(id)}`, { schema: HrExpenseClaimSchema }),
  })
}

/** The expense categories; `all` includes the archived ones. */
export function useHrExpenseCategories(active: MaybeRefOrGetter<'true' | 'all'> = 'true', enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => [...hrExpenseKeys.categories, toValue(active)]),
    enabled: computed(() => toValue(enabled)),
    queryFn: () => $api(`${EXPENSES_PATH}/categories`, {
      query: { active: toValue(active) === 'all' ? 'all' : undefined },
      schema: HrExpenseCategoryListSchema,
    }),
  })
}

/** The company's expense policy, read by everyone who works with claims. */
export function useHrExpenseSettings(enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  return useQuery({
    queryKey: hrExpenseKeys.settings,
    enabled: computed(() => toValue(enabled)),
    queryFn: () => $api(`${EXPENSES_PATH}/settings`, { schema: HrExpenseSettingsSchema }),
  })
}

/**
 * The accounting mapping of expenses. A 404 or 403 (bridge absent, or no finance access) is the answer the page reads as
 * "no finance section", so it is not retried.
 */
export function useHrExpenseFinanceSettings(enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  return useQuery({
    queryKey: hrExpenseKeys.financeSettings,
    enabled: computed(() => toValue(enabled)),
    retry: false,
    queryFn: () => $api(`${EXPENSES_PATH}/finance-settings`, { schema: HrExpenseFinanceSettingsSchema }),
  })
}

/** The posting preview of an approved claim; asked for only while `enabled` holds (the page shows it). */
export function useHrExpensePostingPreview(claimId: MaybeRefOrGetter<number>, enabled: MaybeRefOrGetter<boolean>) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => hrExpenseKeys.preview(toValue(claimId))),
    enabled: computed(() => toValue(enabled)),
    gcTime: 0,
    retry: false,
    queryFn: () => $api(`${CLAIMS_PATH}/${toValue(claimId)}/posting-preview`, { schema: HrExpensePostingPreviewSchema }),
  })
}

export function useCreateHrExpenseClaim() {
  const qc = useQueryClient()
  const { $api } = useApi()
  return useMutation({ mutationFn: (body: HrExpenseClaimCreate) => createHrExpenseClaim($api, qc, body) })
}

export function usePatchHrExpenseClaim() {
  const qc = useQueryClient()
  const { $api } = useApi()
  return useMutation({ mutationFn: ({ id, body }: { id: number; body: HrExpenseClaimPatch }) => patchHrExpenseClaim($api, qc, id, body) })
}

export function useStepHrExpenseClaim() {
  const qc = useQueryClient()
  const { $api } = useApi()
  return useMutation({
    mutationFn: ({ id, step, revision }: { id: number; step: HrExpenseClaimStep; revision: number }) => stepHrExpenseClaim($api, qc, id, step, revision),
  })
}

export function useRefuseHrExpenseClaim() {
  const qc = useQueryClient()
  const { $api } = useApi()
  return useMutation({
    mutationFn: ({ id, revision, reason }: { id: number; revision: number; reason: string }) => refuseHrExpenseClaim($api, qc, id, revision, reason),
  })
}

export function usePostHrExpenseClaim() {
  const qc = useQueryClient()
  const { $api } = useApi()
  return useMutation({ mutationFn: ({ id, revision }: { id: number; revision: number }) => postHrExpenseClaim($api, qc, id, revision) })
}

export function usePayHrExpenseClaim() {
  const qc = useQueryClient()
  const { $api } = useApi()
  return useMutation({ mutationFn: ({ id, body }: { id: number; body: HrExpenseClaimPayment }) => payHrExpenseClaim($api, qc, id, body) })
}

export function useUploadHrExpenseReceipt() {
  const qc = useQueryClient()
  const { $api } = useApi()
  return useMutation({
    mutationFn: ({ claimId, lineId, body }: { claimId: number; lineId: number; body: HrExpenseAttachmentUpload }) => uploadHrExpenseReceipt($api, qc, claimId, lineId, body),
  })
}

export function useDeleteHrExpenseReceipt() {
  const qc = useQueryClient()
  const { $api } = useApi()
  return useMutation({
    mutationFn: ({ claimId, lineId, attachmentId }: { claimId: number; lineId: number; attachmentId: number }) => deleteHrExpenseReceipt($api, qc, claimId, lineId, attachmentId),
  })
}

export function useCreateHrExpenseCategory() {
  const qc = useQueryClient()
  const { $api } = useApi()
  return useMutation({ mutationFn: (body: HrExpenseCategoryCreate) => createHrExpenseCategory($api, qc, body) })
}

export function usePatchHrExpenseCategory() {
  const qc = useQueryClient()
  const { $api } = useApi()
  return useMutation({ mutationFn: ({ id, body }: { id: number; body: HrExpenseCategoryPatch }) => patchHrExpenseCategory($api, qc, id, body) })
}

export function usePatchHrExpenseSettings() {
  const qc = useQueryClient()
  const { $api } = useApi()
  return useMutation({ mutationFn: (body: HrExpenseSettingsPatch) => refreshOnConflict(qc, () => patchHrExpenseSettings($api, qc, body)) })
}

export function usePatchHrExpenseFinanceSettings() {
  const qc = useQueryClient()
  const { $api } = useApi()
  return useMutation({ mutationFn: (body: HrExpenseFinanceSettingsPatch) => patchHrExpenseFinanceSettings($api, qc, body) })
}
