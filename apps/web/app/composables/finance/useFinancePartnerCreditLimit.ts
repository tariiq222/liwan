import type { MaybeRefOrGetter } from 'vue'
import { computed, toValue } from 'vue'
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import {
  FinancePartnerCreditLimitPatchSchema,
  FinancePartnerCreditLimitSchema,
  type FinancePartnerCreditLimit,
  type FinancePartnerCreditLimitPatch,
} from '@liwan/contracts'
import { financeSetupScopeToken, type FinanceSetupScope } from './financeFiscalSetup'
import { useFinanceSetupScope } from './useFinanceSetup'

/** Configured partner credit limits, scoped by the identity the screen was read for (company, user and observation). */
export const financePartnerCreditLimitKeys = {
  all: ['finance', 'partner-credit-limit'] as const,
  detail: (partnerId: number, scope: FinanceSetupScope | null) => [
    ...financePartnerCreditLimitKeys.all, partnerId, 'scope', scope ? financeSetupScopeToken(scope) : 'none',
  ] as const,
}

/**
 * One commercial party's configured credit limit (`GET /finance/partners/{id}/credit-limit`).
 * The caller passes `enabled` only with both read rights (`finance.partners.read` and `finance.setup.read`), so a
 * caller without them sends no request. The cache is keyed by the signed-in identity, company and observation, so a
 * company or account change starts a fresh read instead of showing the previous identity's values.
 */
export function useFinancePartnerCreditLimit(partnerId: MaybeRefOrGetter<number | null>, enabled: MaybeRefOrGetter<boolean> = true) {
  const { $api } = useApi()
  const { scope } = useFinanceSetupScope()
  const target = computed(() => {
    const value = toValue(partnerId)
    return value !== null && Number.isSafeInteger(value) && value > 0 ? value : null
  })
  return useQuery({
    queryKey: computed(() => financePartnerCreditLimitKeys.detail(target.value ?? 0, scope.value)),
    enabled: computed(() => toValue(enabled) && target.value !== null && scope.value !== null),
    queryFn: () => {
      const id = target.value
      if (id === null) throw new Error('A partner id is required to read its credit limit.')
      return $api(`/api/v1/finance/partners/${id}/credit-limit`, { schema: FinancePartnerCreditLimitSchema })
    },
  })
}

/**
 * Saves a custom override or resets the partner to the company fallback. The body carries both values the screen read
 * (the server answers 409 when either changed); an answer that arrives after the screen moved to another identity is
 * not written into that identity's cache.
 */
export function useSaveFinancePartnerCreditLimit() {
  const { $api } = useApi()
  const qc = useQueryClient()
  const { scope } = useFinanceSetupScope()
  return useMutation({
    mutationFn: ({ partnerId, patch }: { partnerId: number; patch: FinancePartnerCreditLimitPatch }) =>
      $api(`/api/v1/finance/partners/${partnerId}/credit-limit`, {
        method: 'PATCH',
        body: FinancePartnerCreditLimitPatchSchema.parse(patch),
        schema: FinancePartnerCreditLimitSchema,
      }),
    onMutate: () => scope.value,
    onSuccess: (saved: FinancePartnerCreditLimit, _input, savedScope) => {
      const current = scope.value
      if (savedScope && current && financeSetupScopeToken(savedScope) === financeSetupScopeToken(current)) {
        qc.setQueryData(financePartnerCreditLimitKeys.detail(saved.partner_id, savedScope), saved)
      }
      void qc.invalidateQueries({ queryKey: financePartnerCreditLimitKeys.all })
    },
  })
}
