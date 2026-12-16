import type { MaybeRefOrGetter } from 'vue'
import { computed, toValue } from 'vue'
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import {
  FinanceApprovalProcessBindingSchema,
  FinanceApprovalProcessEditorSchema,
  FinanceApprovalResolverListSchema,
  FinanceInvoiceDetailSchema,
  FinancePaymentDetailSchema,
  JournalEntryDetailSchema,
  type FinanceApprovalApprove,
  type FinanceApprovalProcessEditorPatch,
  type FinanceApprovalReject,
  type FinanceApprovalSubmit,
  type FinanceApprovalWithdraw,
  type FinanceInvoiceDetail,
  type FinancePaymentDetail,
  type FinancePostingKind,
  type JournalEntryDetail,
} from '@liwan/contracts'
import { financeSetupScopeToken } from './financeFiscalSetup'
import { financeEntryKeys } from './useFinanceEntries'
import { financeInvoiceKeys } from './useFinanceInvoices'
import { financePaymentKeys } from './useFinancePayments'
import { financePresetsKey, financeSettingsKey } from './useFinanceSettings'
import { useFinanceSetupScope } from './useFinanceSetup'

export type FinanceApprovalFamily = 'invoices' | 'entries' | 'payments'

export const financeApprovalKeys = {
  all: ['finance', 'approvals'] as const,
  process: (kind: FinancePostingKind, scope: string) => ['finance', 'approvals', 'process', kind, scope] as const,
  editor: (kind: FinancePostingKind, processId: number | null, scope: string) =>
    ['finance', 'approvals', 'editor', kind, processId, scope] as const,
  resolvers: (kind: FinancePostingKind, scope: string) => ['finance', 'approvals', 'resolvers', kind, scope] as const,
}

const scopeToken = (scope: ReturnType<typeof useFinanceSetupScope>['scope']) =>
  scope.value ? financeSetupScopeToken(scope.value) : 'none'

/** Current local approval process binding and selectable publications for one Finance posting kind. */
export function useFinanceApprovalProcessBinding(
  kind: MaybeRefOrGetter<FinancePostingKind>,
  enabled: MaybeRefOrGetter<boolean> = true,
) {
  const { $api } = useApi()
  const { scope } = useFinanceSetupScope()
  return useQuery({
    queryKey: computed(() => financeApprovalKeys.process(toValue(kind), scopeToken(scope))),
    enabled: computed(() => toValue(enabled) && scope.value !== null),
    queryFn: () => $api(`/api/v1/finance/approval-processes/${toValue(kind)}`, {
      schema: FinanceApprovalProcessBindingSchema,
    }),
  })
}

/** Creates, publishes and binds the default Finance approval process for `kind` at the settings revision. */
export function useCreateDefaultFinanceApprovalProcess() {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ kind, revision }: { kind: FinancePostingKind; revision: number }) =>
      $api(`/api/v1/finance/approval-processes/${kind}/default`, {
        method: 'POST',
        body: { revision },
        schema: FinanceApprovalProcessBindingSchema,
      }),
    onSuccess: async () => {
      await Promise.all([
        qc.invalidateQueries({ queryKey: financeApprovalKeys.all }),
        qc.invalidateQueries({ queryKey: financeSettingsKey }),
        qc.invalidateQueries({ queryKey: financePresetsKey }),
      ])
    },
  })
}

/** Archives an unbound Finance approval process for `kind` using its process revision. */
export function useArchiveFinanceApprovalProcess() {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ kind, processId, revision }: { kind: FinancePostingKind; processId: number; revision: number }) =>
      $api(`/api/v1/finance/approval-processes/${kind}/${processId}`, {
        method: 'DELETE',
        body: { revision },
        schema: FinanceApprovalProcessBindingSchema,
      }),
    onSuccess: async () => {
      await Promise.all([
        qc.invalidateQueries({ queryKey: financeApprovalKeys.all }),
        qc.invalidateQueries({ queryKey: financeSettingsKey }),
      ])
    },
  })
}

/** Loads the published Finance approval process definition for the process editor page. */
export function useFinanceApprovalProcessEditor(
  kind: MaybeRefOrGetter<FinancePostingKind | null>,
  processId: MaybeRefOrGetter<number | null>,
  enabled: MaybeRefOrGetter<boolean> = true,
) {
  const { $api } = useApi()
  const { scope } = useFinanceSetupScope()
  return useQuery({
    queryKey: computed(() =>
      financeApprovalKeys.editor(toValue(kind) ?? 'customer_invoice', toValue(processId), scopeToken(scope)),
    ),
    enabled: computed(() => toValue(enabled) && toValue(kind) !== null && toValue(processId) !== null && scope.value !== null),
    queryFn: () => $api(`/api/v1/finance/approval-processes/${toValue(kind)}/editor`, {
      query: { process_id: toValue(processId) },
      schema: FinanceApprovalProcessEditorSchema,
    }),
  })
}

/** Loads the scoped reviewer resolvers available for a Finance posting kind. */
export function useFinanceApprovalResolvers(
  kind: MaybeRefOrGetter<FinancePostingKind | null>,
  enabled: MaybeRefOrGetter<boolean> = true,
) {
  const { $api } = useApi()
  const { scope } = useFinanceSetupScope()
  return useQuery({
    queryKey: computed(() => financeApprovalKeys.resolvers(toValue(kind) ?? 'customer_invoice', scopeToken(scope))),
    enabled: computed(() => toValue(enabled) && toValue(kind) !== null && scope.value !== null),
    queryFn: () => $api(`/api/v1/finance/approval-processes/${toValue(kind)}/editor/resolvers`, {
      schema: FinanceApprovalResolverListSchema,
    }),
  })
}

/** Updates and atomically republishes a Finance approval process from the Finance editor. */
export function useSaveFinanceApprovalProcessEditor() {
  const { $api } = useApi()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ kind, body }: { kind: FinancePostingKind; body: FinanceApprovalProcessEditorPatch }) =>
      $api(`/api/v1/finance/approval-processes/${kind}/editor`, {
        method: 'PATCH',
        body,
        schema: FinanceApprovalProcessEditorSchema,
      }),
    onSuccess: async () => {
      await Promise.all([
        qc.invalidateQueries({ queryKey: financeApprovalKeys.all }),
        qc.invalidateQueries({ queryKey: financeSettingsKey }),
      ])
    },
  })
}

type FamilyDetailMap = {
  invoices: FinanceInvoiceDetail
  entries: JournalEntryDetail
  payments: FinancePaymentDetail
}

export type FinanceDocumentApprovalMutation =
  | { id: number; action: 'submit'; body: FinanceApprovalSubmit }
  | { id: number; action: 'approve'; body: FinanceApprovalApprove }
  | { id: number; action: 'reject'; body: FinanceApprovalReject }
  | { id: number; action: 'withdraw'; body: FinanceApprovalWithdraw }

/**
 * Runs submit, approve, reject or withdraw against a Finance document and replaces the cached record detail
 * directly from the server's committed response.
 */
export function useFinanceDocumentApprovalAction<F extends FinanceApprovalFamily>(family: F) {
  const { $api } = useApi()
  const qc = useQueryClient()
  const { me } = useMe()
  const identity = () => (me.value ? `${me.value.company.id}:${me.value.id}` : 'anonymous')

  return useMutation({
    mutationFn: async (input: FinanceDocumentApprovalMutation): Promise<FamilyDetailMap[F]> => {
      const url = `/api/v1/finance/${family}/${input.id}/approval/${input.action}`
      if (family === 'invoices') {
        const result = await $api(url, { method: 'POST', body: input.body, schema: FinanceInvoiceDetailSchema })
        return result as FamilyDetailMap[F]
      }
      if (family === 'entries') {
        const result = await $api(url, { method: 'POST', body: input.body, schema: JournalEntryDetailSchema })
        return result as FamilyDetailMap[F]
      }
      const result = await $api(url, { method: 'POST', body: input.body, schema: FinancePaymentDetailSchema })
      return result as FamilyDetailMap[F]
    },
    onMutate: () => identity(),
    onSuccess: async (detail, _input, owner) => {
      if (owner !== undefined && owner !== identity()) return
      if (family === 'invoices') {
        void qc.cancelQueries({ queryKey: financeInvoiceKeys.record(detail.id) })
        qc.setQueryData(financeInvoiceKeys.record(detail.id), detail)
        void qc.invalidateQueries({ queryKey: financeInvoiceKeys.all, predicate: q => q.queryKey[2] !== 'record' })
      } else if (family === 'entries') {
        void qc.cancelQueries({ queryKey: financeEntryKeys.record(detail.id) })
        qc.setQueryData(financeEntryKeys.record(detail.id), detail)
        void qc.invalidateQueries({ queryKey: financeEntryKeys.all, predicate: q => q.queryKey[2] !== 'record' })
      } else {
        void qc.cancelQueries({ queryKey: financePaymentKeys.record(detail.id) })
        qc.setQueryData(financePaymentKeys.record(detail.id), detail)
        void qc.invalidateQueries({ queryKey: financePaymentKeys.all, predicate: q => q.queryKey[2] !== 'record' })
        void qc.invalidateQueries({ queryKey: financeInvoiceKeys.all })
      }
      void qc.invalidateQueries({ queryKey: financeSettingsKey })
    },
  })
}
