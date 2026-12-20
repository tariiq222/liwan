import { createSSRApp } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { FinanceJournalSchema } from '@liwan/contracts'
import { financeChequeKeys, useSetupChequeJournal } from '../useFinanceCheques'
import { financeRecordKeys, usePatchSetupAccount, usePatchSetupJournal } from '../useFinanceRecords'

const journal = FinanceJournalSchema.parse({
  id: 6,
  name: 'شيكات',
  code: 'CHK',
  type: 'bank',
  currency: 'SAR',
  default_account: null,
  bank_acc_number: null,
  bank_name: null,
  check_manual_sequencing: false,
  check_next_number: '1',
  inbound_payment_methods: [],
  outbound_payment_methods: [],
  active: true,
})

describe('finance cheque cache invalidations', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('invalidates cheque queries when a setup journal is written, but not on account writes', async () => {
    const api = vi.fn().mockResolvedValue(journal)
    vi.stubGlobal('useApi', () => ({ $api: api }))
    const client = new QueryClient()
    const chequesKey = financeChequeKeys.summary({})
    const journalsPickerKey = ['finance', 'journals', 'payment'] as const
    const journalsRecordKey = financeRecordKeys.item('journals', 6)
    client.setQueryData(chequesKey, { setup: {} })
    client.setQueryData(journalsPickerKey, [])
    client.setQueryData(journalsRecordKey, journal)

    const app = createSSRApp({
      async setup() {
        await usePatchSetupJournal().mutateAsync({ id: 6, patch: { name: 'شيكات محدثة' } })
        return () => null
      },
    }).use(VueQueryPlugin, { queryClient: client })

    await renderToString(app)
    expect(client.getQueryState(chequesKey)?.isInvalidated).toBe(true)
    expect(client.getQueryState(journalsPickerKey)?.isInvalidated).toBe(true)
    expect(client.getQueryState(journalsRecordKey)?.isInvalidated).toBe(true)
    client.clear()

    const accountClient = new QueryClient()
    accountClient.setQueryData(chequesKey, { setup: {} })
    const accountApp = createSSRApp({
      async setup() {
        await usePatchSetupAccount().mutateAsync({ id: 1, patch: { name: 'حساب' } })
        return () => null
      },
    }).use(VueQueryPlugin, { queryClient: accountClient })

    await renderToString(accountApp)
    expect(accountClient.getQueryState(chequesKey)?.isInvalidated).toBe(false)
    accountClient.clear()
  })

  it('invalidates cheque, picker, and setup record caches after one-click cheque journal setup', async () => {
    const api = vi.fn().mockResolvedValue(journal)
    vi.stubGlobal('useApi', () => ({ $api: api }))
    const client = new QueryClient()
    const chequesKey = financeChequeKeys.summary({})
    const journalsPickerKey = ['finance', 'journals', 'payment'] as const
    const accountsPickerKey = ['finance', 'accounts', 'lookup'] as const
    const journalsRecordKey = financeRecordKeys.item('journals', 6)
    const accountsRecordKey = financeRecordKeys.item('accounts', 12)
    client.setQueryData(chequesKey, { setup: {} })
    client.setQueryData(journalsPickerKey, [])
    client.setQueryData(accountsPickerKey, [])
    client.setQueryData(journalsRecordKey, journal)
    client.setQueryData(accountsRecordKey, { id: 12 })

    const app = createSSRApp({
      async setup() {
        await useSetupChequeJournal().mutateAsync()
        return () => null
      },
    }).use(VueQueryPlugin, { queryClient: client })

    await renderToString(app)
    expect(api).toHaveBeenCalledWith('/api/v1/finance/cheques/setup-journal', {
      method: 'POST',
      body: {},
      schema: FinanceJournalSchema,
    })
    expect(client.getQueryState(chequesKey)?.isInvalidated).toBe(true)
    expect(client.getQueryState(journalsPickerKey)?.isInvalidated).toBe(true)
    expect(client.getQueryState(accountsPickerKey)?.isInvalidated).toBe(true)
    expect(client.getQueryState(journalsRecordKey)?.isInvalidated).toBe(true)
    expect(client.getQueryState(accountsRecordKey)?.isInvalidated).toBe(true)
    client.clear()
  })
})
