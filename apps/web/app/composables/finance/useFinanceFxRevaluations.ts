import type { MaybeRefOrGetter } from 'vue'
import { computed, toValue } from 'vue'
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import {
  FxRevaluationDetailSchema,
  FxRevaluationListSchema,
  FxRevaluationPreviewSchema,
  type FxRevaluationCancel,
  type FxRevaluationCreate,
} from '@liwan/contracts'
import { financeClosingKeys } from './useFinanceClosing'
import { financeEntryKeys } from './useFinanceEntries'

/** One page of a list or of a run's basis lines. */
export interface FxPage {
  limit: number
  offset: number
}

export const financeFxKeys = {
  all: ['finance', 'fx-revaluations'] as const,
  list: (page: FxPage) => ['finance', 'fx-revaluations', 'list', page] as const,
  preview: (date: string, page: FxPage) => ['finance', 'fx-revaluations', 'preview', date, page] as const,
  record: (id: number, page: FxPage) => ['finance', 'fx-revaluations', 'record', id, page] as const,
}

/** The revaluation runs of the current company, newest first. */
export function useFinanceFxRevaluations(page: MaybeRefOrGetter<FxPage>, enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => financeFxKeys.list(toValue(page))),
    enabled: computed(() => toValue(enabled)),
    placeholderData: keepPreviousData,
    queryFn: () => $api('/api/v1/finance/fx-revaluations', { query: { ...toValue(page) }, schema: FxRevaluationListSchema }),
  })
}

/** What a run on `date` would post, with the digest the post must repeat; read only while a valid day is chosen. */
export function useFinanceFxPreview(date: MaybeRefOrGetter<string | null>, page: MaybeRefOrGetter<FxPage>, enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => financeFxKeys.preview(toValue(date) ?? '', toValue(page))),
    enabled: computed(() => !!toValue(date) && toValue(enabled)),
    placeholderData: keepPreviousData,
    queryFn: () => $api('/api/v1/finance/fx-revaluations/preview', { query: { date: toValue(date), ...toValue(page) }, schema: FxRevaluationPreviewSchema }),
  })
}

export function useFinanceFxRevaluation(
  id: MaybeRefOrGetter<number | null>,
  page: MaybeRefOrGetter<FxPage>,
  enabled: MaybeRefOrGetter<boolean> = true,
) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => financeFxKeys.record(toValue(id) ?? 0, toValue(page))),
    enabled: computed(() => !!toValue(id) && toValue(enabled)),
    placeholderData: keepPreviousData,
    queryFn: () => $api(`/api/v1/finance/fx-revaluations/${toValue(id)}`, { query: { ...toValue(page) }, schema: FxRevaluationDetailSchema }),
  })
}

/** A post or a cancel books entries and changes what locks and the year-end close allow, so those read again too. */
function useFxWrite<T, R>(request: (input: T) => Promise<R>) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: request,
    onSuccess: () => Promise.all([
      qc.invalidateQueries({ queryKey: financeFxKeys.all }),
      qc.invalidateQueries({ queryKey: financeEntryKeys.all }),
      qc.invalidateQueries({ queryKey: financeClosingKeys.all }),
    ]),
  })
}

export function usePostFxRevaluation() {
  const { $api } = useApi()
  return useFxWrite((body: FxRevaluationCreate) =>
    $api('/api/v1/finance/fx-revaluations', { method: 'POST', body, schema: FxRevaluationDetailSchema }))
}

export function useCancelFxRevaluation() {
  const { $api } = useApi()
  return useFxWrite(({ id, body }: { id: number; body: FxRevaluationCancel }) =>
    $api(`/api/v1/finance/fx-revaluations/${id}/cancel`, { method: 'POST', body, schema: FxRevaluationDetailSchema }))
}
