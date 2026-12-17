import * as Vue from 'vue'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { FxRevaluationDetail } from '@liwan/contracts'
import { ApiError } from '../../../../composables/useApi'
import { useFxRevaluationRecord } from '../useFxRevaluationRecord'

const RUN: FxRevaluationDetail = {
  id: 77,
  date: '2025-01-31',
  state: 'posted',
  method: 'open_items',
  reversal: 'next_day',
  reversal_date: '2025-02-01',
  gain: 25,
  loss: 10,
  stale: false,
  move_id: 501,
  reversal_move_id: 502,
  by_currency: [{ currency: 'USD', gain: 25, loss: 10, net: 15 }],
  lines: { items: [], total: 0 },
  basis_digest: 'a'.repeat(64),
  can_cancel: true,
  revision: 1,
  cancel_reason: null,
  cancelled_by: null,
  cancel_move_ids: [],
  release_move_ids: [],
}

const mocks = vi.hoisted(() => ({
  data: null as FxRevaluationDetail | null,
  error: null as unknown,
  calls: [] as Array<{ id: unknown; page: unknown; enabled: unknown }>,
  refetch: vi.fn(),
  replace: vi.fn(),
}))

vi.mock('@/composables/useApi', () => import('../../../../composables/useApi'))
vi.mock('@/utils/routeQuery', () => import('../../../../utils/routeQuery'))
vi.mock('@/composables/finance/useFinanceFxRevaluations', () => ({
  useFinanceFxRevaluation: (id: unknown, page: unknown, enabled: unknown) => {
    mocks.calls.push({ id, page, enabled })
    return {
      data: Vue.ref(mocks.data),
      error: Vue.ref(mocks.error),
      isLoading: Vue.ref(false),
      isFetching: Vue.ref(false),
      refetch: mocks.refetch,
    }
  },
}))

afterEach(() => {
  mocks.data = null
  mocks.error = null
  mocks.calls.length = 0
  mocks.refetch.mockReset()
  mocks.replace.mockReset()
  vi.unstubAllGlobals()
})

function setupRecord(options: {
  id?: string
  capabilities?: string[]
  data?: FxRevaluationDetail | null
  error?: unknown
} = {}) {
  const capabilities = new Set(options.capabilities ?? ['finance.currency.read'])
  mocks.data = options.data ?? null
  mocks.error = options.error ?? null
  vi.stubGlobal('computed', Vue.computed)
  vi.stubGlobal('reactive', Vue.reactive)
  vi.stubGlobal('ref', Vue.ref)
  vi.stubGlobal('useRoute', () => ({ path: `/finance/accounting/fx-revaluations/${options.id ?? '77'}`, params: { id: options.id ?? '77' }, query: {} }))
  vi.stubGlobal('useRouter', () => ({ replace: mocks.replace }))
  vi.stubGlobal('useI18n', () => ({ t: (key: string) => key }))
  vi.stubGlobal('useAccess', () => ({ can: (key: string) => capabilities.has(key) }))
  return useFxRevaluationRecord()
}

describe('useFxRevaluationRecord', () => {
  it('gates the record query on finance.currency.read and reports a 403 error without it', () => {
    const record = setupRecord({ capabilities: [] })
    expect(mocks.calls).toHaveLength(1)
    expect(Vue.toValue(mocks.calls[0]!.enabled as Vue.MaybeRefOrGetter<boolean>)).toBe(false)
    expect(record.header.error).toBeInstanceOf(ApiError)
    expect((record.header.error as ApiError).status).toBe(403)
    expect((record.header.error as ApiError).code).toBe('forbidden')
  })

  it('enables the query when readable and computes totals and cancel eligibility', () => {
    const record = setupRecord({
      capabilities: ['finance.currency.read', 'finance.currency.manage', 'finance.entries.post'],
      data: RUN,
    })
    expect(Vue.toValue(mocks.calls[0]!.enabled as Vue.MaybeRefOrGetter<boolean>)).toBe(true)
    expect(record.header.error).toBeNull()
    expect(record.totals).toEqual({ gain: 25, loss: 10, net: 15 })
    expect(record.canCancel).toBe(true)

    const readerOnly = setupRecord({ capabilities: ['finance.currency.read'], data: RUN })
    expect(readerOnly.canCancel).toBe(false)
  })

  it('reports 404 for an invalid route id when readable', () => {
    const record = setupRecord({ id: 'invalid', capabilities: ['finance.currency.read'] })
    expect(record.header.error).toBeInstanceOf(ApiError)
    expect((record.header.error as ApiError).status).toBe(404)
    expect((record.header.error as ApiError).code).toBe('not_found')
  })
})
