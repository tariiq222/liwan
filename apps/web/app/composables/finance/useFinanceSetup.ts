import type { ComputedRef, MaybeRefOrGetter, Ref } from 'vue'
import { computed, toValue } from 'vue'
import { financeIdentityOf } from './financeIdentityGeneration'
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import { FinanceSetupSchema, type FinanceHardLockInput, type FinanceSetup, type FinanceSetupFiscalInput } from '@liwan/contracts'
import {
  financeExpectedContextHeaders,
  financeSetupScopeToken,
  sameFinanceSetupScope,
  type FinanceSetupScope,
} from './financeFiscalSetup'

export type { FinanceSetup }

export const financeSetupKey = ['finance', 'setup'] as const

/** The cache leaf of one identity. The prefix stays, so the existing closing and audit invalidations still
 * reach every setup cache, while a leaf never moves between users, companies or observed generations. */
export function financeSetupScopeKey(scope: FinanceSetupScope | null) {
  return [...financeSetupKey, 'scope', scope ? financeSetupScopeToken(scope) : 'none']
}

/** The identity the signed-in session presents, or null while it is unknown (before `me` is read, or after
 * logout). The epoch is a finance-owned generation of the observed identity, not a server revision: a view
 * that returns to the same user and company after any gap in between is a new view, so a request sent for the
 * earlier one can never be taken for it. Returns the reactive scope and a reader of the scope right now,
 * which stays valid after the calling component is gone (a queued write checks it when it dispatches). */
export function useFinanceSetupScope() {
  const { me } = useMe()
  const generation = useNuxtApp().$financeIdentityGeneration as Ref<number>
  const read = (): FinanceSetupScope | null => {
    const identity = financeIdentityOf(me.value)
    return identity ? { ...identity, epoch: generation.value } : null
  }
  return { scope: computed(read), read }
}

export function useFinanceSetup(enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  const { scope } = useFinanceSetupScope()
  const query = useQuery({
    queryKey: computed(() => financeSetupScopeKey(scope.value)),
    enabled: computed(() => toValue(enabled) && scope.value !== null),
    queryFn: () => $api('/api/v1/finance/setup', { schema: FinanceSetupSchema }),
  })
  return { ...query, scope }
}

/** Drops the in-flight reads of this identity's setup, so none can land older data over a write. */
function cancelFinanceSetupReads(queryClient: ReturnType<typeof useQueryClient>, scope: FinanceSetupScope) {
  return queryClient.cancelQueries({ queryKey: financeSetupScopeKey(scope), exact: true })
}

/** One successful setup write refreshes what the server changed: the setup itself, the fiscal years and
 * their previews, and the audit log the write added to. */
async function applyFinanceSetupWrite(queryClient: ReturnType<typeof useQueryClient>, scope: FinanceSetupScope, setup: FinanceSetup) {
  // A read that began before the write committed would otherwise resolve after this and overwrite it.
  await cancelFinanceSetupReads(queryClient, scope)
  queryClient.setQueryData(financeSetupScopeKey(scope), setup)
  return Promise.all([
    queryClient.invalidateQueries({ queryKey: ['finance', 'closing'] }),
    queryClient.invalidateQueries({ queryKey: ['finance', 'audit'] }),
  ])
}

/** What a fiscal save sends: the changed fields only, and the identity the screen was read for. */
export type FinanceFiscalSaveRequest = { delta: FinanceSetupFiscalInput; scope: FinanceSetupScope }

/** A write queued while offline (or paused) can dispatch long after its screen moved on. */
export class FinanceStaleScopeError extends Error {
  constructor() { super('The finance setup screen left the identity this write was prepared for.') }
}

/** Sends only if the identity the write was prepared for is still the one on screen at this very moment;
 * otherwise it rejects without any network call, and its caller treats that as a silent drop. */
function dispatchInScope<T>(target: FinanceSetupScope, current: () => FinanceSetupScope | null, send: () => Promise<T>): Promise<T> {
  if (!sameFinanceSetupScope(target, current())) return Promise.reject(new FinanceStaleScopeError())
  return send()
}

/** Saves the fiscal year and lock changes. A response that arrives after the screen moved to another
 * identity is another screen's state: it never seeds this cache or reports success for the draft it left. */
export function useSaveFinanceFiscal() {
  const qc = useQueryClient()
  const { $api } = useApi()
  const { scope, read } = useFinanceSetupScope()
  return useMutation({
    mutationFn: (request: FinanceFiscalSaveRequest) => dispatchInScope(request.scope, read, () => $api('/api/v1/finance/setup/fiscal', {
      method: 'PATCH',
      body: request.delta,
      schema: FinanceSetupSchema,
      headers: financeExpectedContextHeaders(request.scope),
    })),
    onMutate: (request: FinanceFiscalSaveRequest) => cancelFinanceSetupReads(qc, request.scope),
    onSuccess: (setup, request) => (sameFinanceSetupScope(request.scope, scope.value)
      ? applyFinanceSetupWrite(qc, request.scope, setup)
      : undefined),
  })
}

/** What a hard lock sends: the date, and the identity the screen was read for. The confirmation is added here, not by the caller. */
export type FinanceHardLockRequest = { hard_lock_date: string; scope: FinanceSetupScope }

/** Closes the books up to a date for good. It travels the same identity precondition as the fiscal save, and the same
 * rule for a response that arrives after the screen moved on. */
export function useLockFinanceFiscal() {
  const qc = useQueryClient()
  const { $api } = useApi()
  const { scope, read } = useFinanceSetupScope()
  return useMutation({
    mutationFn: (request: FinanceHardLockRequest) => dispatchInScope(request.scope, read, () => $api('/api/v1/finance/setup/fiscal/lock', {
      method: 'POST',
      body: { hard_lock_date: request.hard_lock_date, confirm: true } satisfies FinanceHardLockInput,
      schema: FinanceSetupSchema,
      headers: financeExpectedContextHeaders(request.scope),
    })),
    onMutate: (request: FinanceHardLockRequest) => cancelFinanceSetupReads(qc, request.scope),
    onSuccess: (setup, request) => (sameFinanceSetupScope(request.scope, scope.value)
      ? applyFinanceSetupWrite(qc, request.scope, setup)
      : undefined),
  })
}
