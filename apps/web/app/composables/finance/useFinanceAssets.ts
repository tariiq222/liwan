import type { MaybeRefOrGetter } from 'vue'
import { computed, toValue } from 'vue'
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import {
  FinanceAssetComputeResultSchema,
  FinanceAssetDetailSchema,
  FinanceAssetListSchema,
  FinanceAssetProfileListSchema,
  type FinanceAssetCorrect,
  type FinanceAssetCreate,
  type FinanceAssetDetail,
  type FinanceAssetDispose,
  type FinanceAssetReverseLine,
  type FinanceAssetUpdate,
} from '@liwan/contracts'
import { financeEntryKeys } from './useFinanceEntries'
import type { AssetListParams } from '@/components/finance/assets/assetListParams'

export const financeAssetKeys = {
  all: ['finance', 'assets'] as const,
  list: (params: AssetListParams) => ['finance', 'assets', 'list', params] as const,
  record: (id: number) => ['finance', 'assets', 'record', id] as const,
  profiles: ['finance', 'asset-profiles'] as const,
}

/** One page of assets; the KPI counts ask for the same list with `limit=1` and read only its total. */
export function useFinanceAssetList(params: MaybeRefOrGetter<AssetListParams>, enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => financeAssetKeys.list(toValue(params))),
    enabled: computed(() => toValue(enabled)),
    placeholderData: keepPreviousData,
    queryFn: () => $api('/api/v1/finance/assets', { query: { ...toValue(params) }, schema: FinanceAssetListSchema }),
  })
}

export function useFinanceAsset(id: MaybeRefOrGetter<number | null>) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => financeAssetKeys.record(toValue(id) ?? 0)),
    enabled: computed(() => !!toValue(id)),
    queryFn: () => $api(`/api/v1/finance/assets/${toValue(id)}`, { schema: FinanceAssetDetailSchema }),
  })
}

/** The asset profiles: the list filter and the create form choose among them. */
export function useFinanceAssetProfiles(enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  return useQuery({
    queryKey: financeAssetKeys.profiles,
    enabled: computed(() => toValue(enabled)),
    queryFn: () => $api('/api/v1/finance/asset-profiles', { query: { limit: 100 }, schema: FinanceAssetProfileListSchema }),
  })
}

function useAssetWrite<T, R>(request: (input: T) => Promise<R>) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: request,
    // A write waits for the server: every list, KPI count and record refreshes from the answer.
    onSuccess: () => qc.invalidateQueries({ queryKey: financeAssetKeys.all }),
  })
}

/** The key stays with the form instance: saving again after a lost answer replays the first asset instead of creating a second one. */
export function useCreateFinanceAsset() {
  const { $api } = useApi()
  const key = crypto.randomUUID()
  return useAssetWrite((body: FinanceAssetCreate) =>
    $api('/api/v1/finance/assets', { method: 'POST', body, headers: { 'Idempotency-Key': key }, schema: FinanceAssetDetailSchema }))
}

export function useUpdateFinanceAsset() {
  const { $api } = useApi()
  return useAssetWrite(({ id, body }: { id: number; body: FinanceAssetUpdate }) =>
    $api(`/api/v1/finance/assets/${id}`, { method: 'PATCH', body, schema: FinanceAssetDetailSchema }))
}

export function useDeleteFinanceAsset() {
  const { $api } = useApi()
  return useAssetWrite((id: number) => $api(`/api/v1/finance/assets/${id}`, { method: 'DELETE' }))
}

export function useValidateFinanceAsset() {
  const { $api } = useApi()
  return useAssetWrite((id: number) => $api(`/api/v1/finance/assets/${id}/validate`, { method: 'POST', body: {}, schema: FinanceAssetDetailSchema }))
}

function useAssetTransition<T>(request: (input: T) => Promise<FinanceAssetDetail>, changesEntries = false) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: request,
    onSuccess: (asset) => {
      qc.setQueryData(financeAssetKeys.record(asset.id), asset)
      return Promise.all([
        qc.invalidateQueries({ queryKey: financeAssetKeys.all }),
        ...(changesEntries ? [qc.invalidateQueries({ queryKey: financeEntryKeys.all })] : []),
      ])
    },
  })
}

/** A retry of the same request replays the response; a revised payload or target needs a different key. */
function useIdempotentAssetTransition<T>(request: (input: T) => { path: string; body: object }, changesEntries = false) {
  const { $api } = useApi()
  let attempt: { signature: string; key: string } | undefined
  return useAssetTransition((input: T) => {
    const { path, body } = request(input)
    const signature = JSON.stringify([path, body])
    if (attempt?.signature !== signature) attempt = { signature, key: crypto.randomUUID() }
    return $api(path, { method: 'POST', body, headers: { 'Idempotency-Key': attempt.key }, schema: FinanceAssetDetailSchema }).then(asset => {
      attempt = undefined
      return asset
    })
  }, changesEntries)
}

export function useCorrectFinanceAsset() {
  return useIdempotentAssetTransition(({ id, body }: { id: number; body: FinanceAssetCorrect }) => ({ path: `/api/v1/finance/assets/${id}/correct`, body }))
}

export function useResetFinanceAssetToDraft() {
  const { $api } = useApi()
  return useAssetTransition((id: number) => $api(`/api/v1/finance/assets/${id}/reset-to-draft`, { method: 'POST', body: {}, schema: FinanceAssetDetailSchema }))
}

export function useReverseFinanceAssetLine() {
  return useIdempotentAssetTransition(({ id, lineId, body }: { id: number; lineId: number; body: FinanceAssetReverseLine }) => ({ path: `/api/v1/finance/assets/${id}/lines/${lineId}/reverse`, body }), true)
}

/** Posts the due depreciation of every running asset up to `date`: the assets' boards and the journal entries change. */
export function useComputeFinanceDepreciation() {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (date: string) => $api('/api/v1/finance/assets/compute-depreciation', { method: 'POST', body: { date }, schema: FinanceAssetComputeResultSchema }),
    onSuccess: () => Promise.all([
      qc.invalidateQueries({ queryKey: financeAssetKeys.all }),
      qc.invalidateQueries({ queryKey: financeEntryKeys.all }),
    ]),
  })
}

/**
 * Sells or scraps a running asset: the removal entry is posted, so the entries and the reports refresh too.
 * The key stays with the form instance, so a retry after a lost answer replays the first removal instead of booking a second one.
 */
export function useDisposeFinanceAsset() {
  const { $api } = useApi()
  const qc = useQueryClient()
  const key = crypto.randomUUID()
  return useMutation({
    mutationFn: ({ id, body }: { id: number; body: FinanceAssetDispose }) =>
      $api(`/api/v1/finance/assets/${id}/dispose`, { method: 'POST', body, headers: { 'Idempotency-Key': key }, schema: FinanceAssetDetailSchema }),
    onSuccess: () => Promise.all([
      qc.invalidateQueries({ queryKey: financeAssetKeys.all }),
      qc.invalidateQueries({ queryKey: financeEntryKeys.all }),
    ]),
  })
}
