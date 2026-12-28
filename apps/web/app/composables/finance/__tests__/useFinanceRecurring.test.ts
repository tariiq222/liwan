import { createSSRApp, ref } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { FinanceEntryTemplateDetailSchema, JournalEntryDetailSchema } from '@liwan/contracts'
import { financeEntryKeys } from '../useFinanceEntries'
import {
  financeRecurringKeys,
  useClearFinanceSchedule,
  useCreateFinanceEntryTemplate,
  useDeleteFinanceEntryTemplate,
  useGenerateFinanceTemplateEntry,
  useSetFinanceSchedule,
} from '../useFinanceRecurring'
import { financeSettingsKey } from '../useFinanceSettings'

const templateDetail = FinanceEntryTemplateDetailSchema.parse({
  id: 1,
  name: 'Monthly rent',
  journal: { id: 2, name: 'Miscellaneous' },
  ref: 'RENT',
  lines: [
    { id: 10, sequence: 1, name: 'Rent', account: { id: 101, name: 'Rent' }, partner: null, analytic_distribution: [], direction: 'debit', kind: 'input', formula: null },
    { id: 11, sequence: 2, name: 'Payable', account: { id: 201, name: 'Payable' }, partner: null, analytic_distribution: [], direction: 'credit', kind: 'computed', formula: 'L1' },
  ],
})

const entryDetail = JournalEntryDetailSchema.parse({
  id: 42,
  name: null,
  state: 'draft',
  date: '2026-12-31',
  ref: 'RENT',
  journal: { id: 2, name: 'Miscellaneous' },
  currency: 'SAR',
  amount_total: 12000,
  lines: [],
  schedule: { auto_post: 'monthly', until: '2027-06-30', origin_id: 42, author: { id: 7, name: 'سارة' }, held: null },
  approval: { required: false, status: 'not_required', frozen: false, request_id: null, revision: null, document_revision: 0, allowed_actions: [], blocked_actions: [], steps: null, events: null, cycle: null, process_revision: null },
  allowed_actions: ['edit', 'delete', 'post', 'schedule', 'unschedule'],
  blocked_actions: [],
})

function stubApi(api: ReturnType<typeof vi.fn>) {
  vi.stubGlobal('useApi', () => ({ $api: api }))
  vi.stubGlobal('useMe', () => ({ me: { value: null } }))
}

describe('useFinanceRecurring', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('reuses the same Idempotency-Key when retrying an identical template create and mints a fresh one after success', async () => {
    const api = vi.fn()
      .mockRejectedValueOnce(new Error('network'))
      .mockResolvedValueOnce(templateDetail)
      .mockResolvedValueOnce({ ...templateDetail, id: 2 })
    stubApi(api)
    const client = new QueryClient()
    const payload = {
      name: 'Monthly rent',
      journal_id: 2,
      ref: 'RENT',
      lines: [
        { sequence: 1, name: 'Rent', account_id: 101, direction: 'debit' as const, kind: 'input' as const },
        { sequence: 2, name: 'Payable', account_id: 201, direction: 'credit' as const, kind: 'computed' as const, formula: 'L1' },
      ],
    }
    const app = createSSRApp({
      async setup() {
        const create = useCreateFinanceEntryTemplate()
        await expect(create.mutateAsync(payload)).rejects.toThrow('network')
        await create.mutateAsync(payload)
        await create.mutateAsync(payload)
        return () => null
      },
    }).use(VueQueryPlugin, { queryClient: client })

    try {
      await renderToString(app)
      const key1 = api.mock.calls[0]![1].headers['Idempotency-Key']
      const key2 = api.mock.calls[1]![1].headers['Idempotency-Key']
      const key3 = api.mock.calls[2]![1].headers['Idempotency-Key']
      expect(key1).toBeTruthy()
      expect(key2).toBe(key1)
      expect(key3).not.toBe(key1)
      expect(client.getQueryData(financeRecurringKeys.record(1))).toEqual(templateDetail)
    } finally {
      client.clear()
    }
  })

  it('updates entry cache and invalidates settings when setting or clearing a schedule', async () => {
    const cleared = { ...entryDetail, schedule: { auto_post: 'no', until: null, origin_id: null, author: null, held: null } }
    const api = vi.fn().mockResolvedValueOnce(entryDetail).mockResolvedValueOnce(cleared)
    stubApi(api)
    const client = new QueryClient()
    const settingsQueryKey = [...financeSettingsKey, 'scope', '7:3:0']
    client.setQueryData(settingsQueryKey, { scheduled_document_count: 0 })
    const app = createSSRApp({
      async setup() {
        const setSchedule = useSetFinanceSchedule('entries')
        const clearSchedule = useClearFinanceSchedule('entries')
        await setSchedule.mutateAsync({ id: 42, body: { auto_post: 'monthly', until: '2027-06-30' } })
        await clearSchedule.mutateAsync(42)
        return () => null
      },
    }).use(VueQueryPlugin, { queryClient: client })

    try {
      await renderToString(app)
      expect(api).toHaveBeenNthCalledWith(1, '/api/v1/finance/entries/42/schedule', expect.objectContaining({ method: 'PUT', body: { auto_post: 'monthly', until: '2027-06-30' } }))
      expect(api).toHaveBeenNthCalledWith(2, '/api/v1/finance/entries/42/schedule', expect.objectContaining({ method: 'DELETE' }))
      expect(client.getQueryData(financeEntryKeys.record(42))).toEqual(cleared)
      expect(client.getQueryState(settingsQueryKey)?.isInvalidated).toBe(true)
    } finally {
      client.clear()
    }
  })

  it('generates a draft entry with an Idempotency-Key and removes deleted template from cache', async () => {
    const api = vi.fn().mockResolvedValueOnce(entryDetail).mockResolvedValueOnce({ ok: true })
    stubApi(api)
    const client = new QueryClient()
    client.setQueryData(financeRecurringKeys.record(1), templateDetail)
    const app = createSSRApp({
      async setup() {
        const generate = useGenerateFinanceTemplateEntry()
        const remove = useDeleteFinanceEntryTemplate()
        await generate.mutateAsync({ templateId: 1, body: { date: '2026-12-31', amounts: [{ sequence: 1, amount: 12000 }] } })
        await remove.mutateAsync(1)
        return () => null
      },
    }).use(VueQueryPlugin, { queryClient: client })

    try {
      await renderToString(app)
      expect(api.mock.calls[0]![0]).toBe('/api/v1/finance/entry-templates/1/entries')
      expect(api.mock.calls[0]![1].headers['Idempotency-Key']).toBeTruthy()
      expect(client.getQueryData(financeEntryKeys.record(42))).toEqual(entryDetail)
      expect(client.getQueryData(financeRecurringKeys.record(1))).toBeUndefined()
    } finally {
      client.clear()
    }
  })
})
