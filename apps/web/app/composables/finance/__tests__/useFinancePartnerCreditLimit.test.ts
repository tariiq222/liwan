import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import { FinancePartnerCreditLimitPatchSchema, FinancePartnerCreditLimitSchema } from '@liwan/contracts'

const setQueryData = vi.fn()
const invalidateQueries = vi.fn()
vi.mock('@tanstack/vue-query', () => ({
  useQuery: (options: unknown) => options,
  useMutation: (options: unknown) => options,
  useQueryClient: () => ({ setQueryData, invalidateQueries }),
}))

const $api = vi.fn()
const { financePartnerCreditLimitKeys, useFinancePartnerCreditLimit, useSaveFinancePartnerCreditLimit } = await import('../useFinancePartnerCreditLimit')

type QueryOptions = { queryKey: { value: readonly unknown[] }; enabled: { value: boolean }; queryFn: () => Promise<unknown> }
type MutationOptions = { mutationFn: (input: unknown) => Promise<unknown>; onMutate: () => unknown; onSuccess: (saved: unknown, input: unknown, scope: unknown) => void }

const me = ref<{ id: number; company: { id: number } } | null>({ id: 7, company: { id: 3 } })
const generation = ref(0)

beforeEach(() => {
  $api.mockReset()
  setQueryData.mockReset()
  invalidateQueries.mockReset()
  me.value = { id: 7, company: { id: 3 } }
  generation.value = 0
  vi.stubGlobal('useApi', () => ({ $api }))
  vi.stubGlobal('useMe', () => ({ me }))
  vi.stubGlobal('useNuxtApp', () => ({ $financeIdentityGeneration: generation }))
})

const limit = {
  partner_id: 13,
  currency: 'SAR',
  credit_limit: 7500,
  use_partner_credit_limit: false,
  account_default_credit_limit: 7500,
  open_cheque_amount: 0,
  can_manage: true,
}

describe('useFinancePartnerCreditLimit', () => {
  it('stays idle without both read rights, a valid partner id or an identity', () => {
    expect((useFinancePartnerCreditLimit(13, false) as unknown as QueryOptions).enabled.value).toBe(false)
    expect((useFinancePartnerCreditLimit(null, true) as unknown as QueryOptions).enabled.value).toBe(false)
    expect((useFinancePartnerCreditLimit(0, true) as unknown as QueryOptions).enabled.value).toBe(false)
    me.value = null
    expect((useFinancePartnerCreditLimit(13, true) as unknown as QueryOptions).enabled.value).toBe(false)
  })

  it('reads the configured limit for the exact partner and identity scope', async () => {
    const query = useFinancePartnerCreditLimit(13, true) as unknown as QueryOptions
    expect(query.enabled.value).toBe(true)
    expect(query.queryKey.value).toEqual(financePartnerCreditLimitKeys.detail(13, { userId: 7, companyId: 3, epoch: 0 }))
    $api.mockResolvedValue(limit)
    await expect(query.queryFn()).resolves.toEqual(limit)
    expect($api).toHaveBeenCalledWith('/api/v1/finance/partners/13/credit-limit', { schema: FinancePartnerCreditLimitSchema })
  })

  it('uses a fresh cache leaf for another company or a new session observation', () => {
    const first = (useFinancePartnerCreditLimit(13, true) as unknown as QueryOptions).queryKey.value
    me.value = { id: 7, company: { id: 4 } }
    const otherCompany = (useFinancePartnerCreditLimit(13, true) as unknown as QueryOptions).queryKey.value
    me.value = { id: 7, company: { id: 3 } }
    generation.value = 1
    const newSession = (useFinancePartnerCreditLimit(13, true) as unknown as QueryOptions).queryKey.value
    expect(otherCompany).not.toEqual(first)
    expect(newSession).not.toEqual(first)
    expect(first).toContain('scope')
  })

  it('sends the strict discriminated patch and caches the saved limit for the identity that saved it', async () => {
    const mutation = useSaveFinancePartnerCreditLimit() as unknown as MutationOptions
    const patch = {
      expected_credit_limit: 7500,
      expected_default_credit_limit: 7500,
      use_partner_credit_limit: true,
      credit_limit: 12000,
    }
    $api.mockResolvedValue({ ...limit, use_partner_credit_limit: true, credit_limit: 12000 })
    await mutation.mutationFn({ partnerId: 13, patch })
    expect($api).toHaveBeenCalledWith('/api/v1/finance/partners/13/credit-limit', {
      method: 'PATCH',
      body: patch,
      schema: FinancePartnerCreditLimitSchema,
    })
    expect(FinancePartnerCreditLimitPatchSchema.parse(patch)).toEqual(patch)
    const scope = mutation.onMutate()
    expect(scope).toEqual({ userId: 7, companyId: 3, epoch: 0 })
    mutation.onSuccess({ ...limit, use_partner_credit_limit: true, credit_limit: 12000 }, { partnerId: 13, patch }, scope)
    expect(setQueryData).toHaveBeenCalledWith(
      financePartnerCreditLimitKeys.detail(13, { userId: 7, companyId: 3, epoch: 0 }),
      { ...limit, use_partner_credit_limit: true, credit_limit: 12000 },
    )
    expect(invalidateQueries).toHaveBeenCalledWith({ queryKey: financePartnerCreditLimitKeys.all })
  })

  it('does not seed a save answer into another company after the identity moved on', () => {
    const mutation = useSaveFinancePartnerCreditLimit() as unknown as MutationOptions
    const scope = mutation.onMutate()
    me.value = { id: 7, company: { id: 4 } }
    mutation.onSuccess(limit, { partnerId: 13, patch: {} }, scope)
    expect(setQueryData).not.toHaveBeenCalled()
    expect(invalidateQueries).toHaveBeenCalledWith({ queryKey: financePartnerCreditLimitKeys.all })
  })
})
