import type { MaybeRefOrGetter } from 'vue'
import { computed, toValue } from 'vue'
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import {
  FinanceEntryTemplateDetailSchema,
  FinanceEntryTemplateListSchema,
  FinanceInvoiceDetailSchema,
  JournalEntryDetailSchema,
  type FinanceEntryTemplateCreate,
  type FinanceEntryTemplatePatch,
  type FinanceInvoiceDetail,
  type FinanceScheduleInput,
  type FinanceTemplateEntryCreate,
  type JournalEntryDetail,
} from '@liwan/contracts'
import { financeEntryKeys } from './useFinanceEntries'
import { financeInvoiceKeys } from './useFinanceInvoices'
import { financeSettingsKey } from './useFinanceSettings'

export interface EntryTemplateListParams {
  q?: string
  limit: number
  offset: number
}

export type FinanceScheduleFamily = 'entries' | 'invoices'

export const financeRecurringKeys = {
  all: ['finance', 'entry-templates'] as const,
  list: (params: EntryTemplateListParams) => ['finance', 'entry-templates', 'list', params] as const,
  record: (id: number) => ['finance', 'entry-templates', 'record', id] as const,
}

export function useFinanceEntryTemplateList(params: MaybeRefOrGetter<EntryTemplateListParams>, enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => financeRecurringKeys.list(toValue(params))),
    enabled: computed(() => toValue(enabled)),
    placeholderData: keepPreviousData,
    queryFn: ({ queryKey, signal }) => $api('/api/v1/finance/entry-templates', {
      query: { ...queryKey[3] },
      signal,
      schema: FinanceEntryTemplateListSchema,
    }),
  })
}

export function useFinanceEntryTemplate(id: MaybeRefOrGetter<number | null>, enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  return useQuery({
    queryKey: computed(() => financeRecurringKeys.record(toValue(id) ?? 0)),
    enabled: computed(() => toValue(enabled) && !!toValue(id)),
    queryFn: ({ queryKey, signal }) => $api(`/api/v1/finance/entry-templates/${queryKey[3]}`, {
      signal,
      schema: FinanceEntryTemplateDetailSchema,
    }),
  })
}

/** A retry of the same idempotent request replays the response; a revised payload or target uses a fresh key. */
function idempotentKeyStore() {
  let attempt: { signature: string; key: string } | undefined
  return {
    keyFor(path: string, body: unknown): string {
      const signature = JSON.stringify([path, body])
      if (attempt?.signature !== signature) attempt = { signature, key: crypto.randomUUID() }
      return attempt.key
    },
    clear() { attempt = undefined },
  }
}

export function useCreateFinanceEntryTemplate() {
  const { $api } = useApi()
  const qc = useQueryClient()
  const keys = idempotentKeyStore()
  return useMutation({
    mutationFn: async (body: FinanceEntryTemplateCreate) => {
      const path = '/api/v1/finance/entry-templates'
      const saved = await $api(path, {
        method: 'POST',
        body,
        headers: { 'Idempotency-Key': keys.keyFor(path, body) },
        schema: FinanceEntryTemplateDetailSchema,
      })
      keys.clear()
      return saved
    },
    onSuccess: (detail) => {
      qc.setQueryData(financeRecurringKeys.record(detail.id), detail)
      return qc.invalidateQueries({ queryKey: financeRecurringKeys.all, predicate: query => query.queryKey[2] !== 'record' })
    },
  })
}

export function usePatchFinanceEntryTemplate() {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ id, body }: { id: number; body: FinanceEntryTemplatePatch }) =>
      $api(`/api/v1/finance/entry-templates/${id}`, { method: 'PATCH', body, schema: FinanceEntryTemplateDetailSchema }),
    onSuccess: (detail) => {
      qc.setQueryData(financeRecurringKeys.record(detail.id), detail)
      return qc.invalidateQueries({ queryKey: financeRecurringKeys.all, predicate: query => query.queryKey[2] !== 'record' })
    },
  })
}

export function useDeleteFinanceEntryTemplate() {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (id: number) => $api(`/api/v1/finance/entry-templates/${id}`, { method: 'DELETE' }),
    onSuccess: (_answer, id) => {
      qc.removeQueries({ queryKey: financeRecurringKeys.record(id) })
      return qc.invalidateQueries({ queryKey: financeRecurringKeys.all, predicate: query => query.queryKey[2] !== 'record' })
    },
  })
}

export function useGenerateFinanceTemplateEntry() {
  const { $api } = useApi()
  const qc = useQueryClient()
  const keys = idempotentKeyStore()
  return useMutation({
    mutationFn: async ({ templateId, body }: { templateId: number; body: FinanceTemplateEntryCreate }) => {
      const path = `/api/v1/finance/entry-templates/${templateId}/entries`
      const entry = await $api(path, {
        method: 'POST',
        body,
        headers: { 'Idempotency-Key': keys.keyFor(path, body) },
        schema: JournalEntryDetailSchema,
      })
      keys.clear()
      return entry
    },
    onSuccess: (entry, input) => {
      qc.setQueryData(financeEntryKeys.record(entry.id), entry)
      return Promise.all([
        qc.invalidateQueries({ queryKey: financeEntryKeys.all, predicate: query => query.queryKey[2] !== 'record' }),
        ...(input.body.schedule ? [qc.invalidateQueries({ queryKey: financeSettingsKey })] : []),
      ])
    },
  })
}

function syncScheduledRecord(
  qc: ReturnType<typeof useQueryClient>,
  family: FinanceScheduleFamily,
  record: JournalEntryDetail | FinanceInvoiceDetail,
) {
  if (family === 'entries') {
    qc.setQueryData(financeEntryKeys.record(record.id), record)
    return Promise.all([
      qc.invalidateQueries({ queryKey: financeEntryKeys.all, predicate: query => query.queryKey[2] !== 'record' }),
      qc.invalidateQueries({ queryKey: financeSettingsKey }),
    ])
  }
  qc.setQueryData(financeInvoiceKeys.record(record.id), record)
  return Promise.all([
    qc.invalidateQueries({ queryKey: financeInvoiceKeys.all, predicate: query => query.queryKey[2] !== 'record' }),
    qc.invalidateQueries({ queryKey: financeSettingsKey }),
  ])
}

export function useSetFinanceSchedule(family: FinanceScheduleFamily) {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async ({ id, body }: { id: number; body: FinanceScheduleInput }) => {
      const url = `/api/v1/finance/${family}/${id}/schedule`
      if (family === 'entries') {
        return await $api(url, { method: 'PUT', body, schema: JournalEntryDetailSchema })
      }
      return await $api(url, { method: 'PUT', body, schema: FinanceInvoiceDetailSchema })
    },
    onSuccess: record => syncScheduledRecord(qc, family, record),
  })
}

export function useClearFinanceSchedule(family: FinanceScheduleFamily) {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async (id: number) => {
      const url = `/api/v1/finance/${family}/${id}/schedule`
      if (family === 'entries') {
        return await $api(url, { method: 'DELETE', schema: JournalEntryDetailSchema })
      }
      return await $api(url, { method: 'DELETE', schema: FinanceInvoiceDetailSchema })
    },
    onSuccess: record => syncScheduledRecord(qc, family, record),
  })
}
