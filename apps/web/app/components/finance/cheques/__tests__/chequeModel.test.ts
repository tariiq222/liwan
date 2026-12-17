import { describe, expect, it } from 'vitest'
import { FinanceChequePatchSchema, type FinanceCheque, type FinanceChequeSummary, type FinancePaymentRegister } from '@liwan/contracts'
import {
  CHEQUE_TIMINGS,
  buildChequeCreate,
  chequeActiveFilterCount,
  chequeFiltersFromQuery,
  chequeCarriedDeduction,
  chequeHasDeduction,
  chequeKpiTiles,
  chequeListParams,
  chequePatchFromDraft,
  chequeSetupProblems,
  chequeTimingOf,
  chequeTimingQuery,
  chequeTitle,
  settlementBillsState,
  validateChequeDraft,
  type ChequeDraft,
} from '../chequeModel'

const draft = (overrides: Partial<ChequeDraft> = {}): ChequeDraft => ({
  mode: 'standalone',
  invoiceIds: [],
  paymentType: 'inbound',
  partnerId: 4,
  amount: '100',
  paymentDate: '2026-12-01',
  journalId: 2,
  chequeNumber: '1001',
  chequeBankName: 'الأهلي',
  maturityDate: '2026-12-20',
  memo: '',
  ...overrides,
})

const summary = (overrides: Partial<FinanceChequeSummary['setup']> = {}): FinanceChequeSummary => ({
  statuses: Object.fromEntries(['draft', 'in_hand', 'deposited', 'issued', 'cleared', 'bounced', 'canceled'].map(status => [status, { count: 0, totals: [] }])) as unknown as FinanceChequeSummary['statuses'],
  postdated_open_count: 0,
  maturing_soon_count: 0,
  setup: { incoming_ready: true, outgoing_ready: true, deposit_ready: true, ...overrides },
})

describe('cheque drafts', () => {
  it('requires number and bank on an incoming cheque and a later maturity', () => {
    expect(validateChequeDraft(draft({ chequeNumber: '', chequeBankName: '' }))).toMatchObject({ chequeNumber: 'required', chequeBankName: 'required' })
    expect(validateChequeDraft(draft({ maturityDate: '2026-12-01' })).maturityDate).toBe('order')
    expect(validateChequeDraft(draft())).toEqual({})
  })

  it('accepts a blank issued number and rejects letters', () => {
    expect(validateChequeDraft(draft({ paymentType: 'outbound', chequeNumber: '', chequeBankName: '' }))).toEqual({})
    expect(validateChequeDraft(draft({ paymentType: 'outbound', chequeNumber: 'AB' })).chequeNumber).toBe('format')
  })

  it('lets the journal number an issued cheque and never sends that number', () => {
    const issued = draft({ paymentType: 'outbound', chequeNumber: '', chequeBankName: '', journalId: 3 })
    expect(validateChequeDraft(issued, { direction: 'outbound', manualNumber: true })).toEqual({})
    const body = buildChequeCreate(issued, { direction: 'outbound', manualNumber: true })
    expect(body).not.toHaveProperty('cheque_number')
    // The manual journal flag never hides the received cheque number.
    expect(validateChequeDraft(draft({ chequeNumber: '' }), { direction: 'inbound', manualNumber: true }).chequeNumber).toBe('required')
  })

  it('follows the invoices of an invoice-linked cheque for its direction', () => {
    const settlement = draft({ mode: 'settlement', invoiceIds: [7], chequeNumber: '', chequeBankName: '' })
    expect(validateChequeDraft(settlement, { direction: 'outbound' })).toEqual({})
    expect(validateChequeDraft(settlement, { direction: 'inbound' })).toMatchObject({ chequeNumber: 'required', chequeBankName: 'required' })
    expect(validateChequeDraft(draft({ mode: 'settlement' })).invoiceIds).toBe('required')
  })

  it('builds either a standalone body or an invoice settlement, never both', () => {
    expect(buildChequeCreate(draft())).toMatchObject({ payment_type: 'inbound', partner_id: 4, cheque_number: '1001', maturity_date: '2026-12-20' })
    expect(buildChequeCreate(draft())).not.toHaveProperty('invoice_ids')
    expect(buildChequeCreate(draft({ mode: 'settlement', invoiceIds: [7, 8], chequeNumber: '', chequeBankName: '' }))).toEqual({
      invoice_ids: [7, 8], amount: 100, payment_date: '2026-12-01', journal_id: 2, maturity_date: '2026-12-20',
    })
  })

  it('builds a vendor-bill cheque from the previewed registration body, never from the live draft', () => {
    const previewed: FinancePaymentRegister = { invoice_ids: [7, 8], amount: 900, payment_date: '2026-12-02', journal_id: 5, memo: 'previewed' }
    // The draft moved on after the preview was taken (another bill, amount, date, journal and memo): none of it reaches the body.
    const moved = draft({ mode: 'settlement', invoiceIds: [7, 8, 9], amount: '1400', paymentDate: '2026-12-09', journalId: 6, memo: 'later', chequeNumber: '', chequeBankName: 'الأهلي' })
    expect(buildChequeCreate(moved, { direction: 'outbound' }, previewed)).toEqual({
      invoice_ids: [7, 8], amount: 900, payment_date: '2026-12-02', journal_id: 5, memo: 'previewed', cheque_bank_name: 'الأهلي', maturity_date: '2026-12-20',
    })
    const noMemo = buildChequeCreate(moved, { direction: 'outbound' }, { ...previewed, memo: undefined })
    expect(noMemo).not.toHaveProperty('memo')
    expect(buildChequeCreate(moved, { direction: 'outbound', manualNumber: true }, previewed)).not.toHaveProperty('cheque_number')
  })

  it('tells a settlement whose bills are not all in hand from one that is ready', () => {
    expect(settlementBillsState(0, { records: [], error: null })).toBe('idle')
    expect(settlementBillsState(2, { records: [{}], error: null })).toBe('loading')
    expect(settlementBillsState(2, { records: [{}], error: new Error('x') })).toBe('failed')
    expect(settlementBillsState(2, { records: [{}, {}], error: null })).toBe('ready')
  })

  it('counts a cheque as written for the net only while a deducted withholding row is not reversed', () => {
    const line = (kind: 'D' | 'G', stage: 'estimated' | 'posted' | 'reversed') => ({ tax: { id: 1, name: 'WHT' }, kind, base: 100, amount: 5, currency: 'SAR', stage })
    expect(chequeHasDeduction({ withholding_lines: [] })).toBe(false)
    expect(chequeHasDeduction({ withholding_lines: [line('D', 'estimated')] })).toBe(true)
    expect(chequeHasDeduction({ withholding_lines: [line('D', 'posted'), line('G', 'posted')] })).toBe(true)
    // Borne by the company never reduces the cheque; a bounced or cancelled cheque has every row reversed.
    expect(chequeHasDeduction({ withholding_lines: [line('G', 'posted')] })).toBe(false)
    expect(chequeHasDeduction({ withholding_lines: [line('D', 'reversed'), line('G', 'reversed')] })).toBe(false)
    // A deduction that was reversed still tells that the paper and its words were written for the net.
    expect(chequeCarriedDeduction({ withholding_lines: [line('D', 'reversed')] })).toBe(true)
    expect(chequeCarriedDeduction({ withholding_lines: [line('D', 'posted')] })).toBe(true)
    expect(chequeCarriedDeduction({ withholding_lines: [line('G', 'posted')] })).toBe(false)
    expect(chequeCarriedDeduction({ withholding_lines: [] })).toBe(false)
  })

  it('emits null when clearing optional cheque number or bank name on a draft patch', () => {
    const existing = {
      id: 10,
      payment_type: 'outbound',
      amount: 100,
      date: '2026-12-01',
      journal: { id: 2, name: 'البنك' },
      cheque_number: '000123',
      cheque_bank_name: 'الأهلي',
      maturity_date: '2026-12-20',
      memo: '',
    } as FinanceCheque
    const cleared = chequePatchFromDraft(existing, draft({
      paymentType: 'outbound',
      chequeNumber: '   ',
      chequeBankName: '',
    }))
    expect(cleared).toEqual({ cheque_number: null, cheque_bank_name: null })
    expect(FinanceChequePatchSchema.parse(cleared)).toEqual({ cheque_number: null, cheque_bank_name: null })
    // Leaving already-null fields empty produces no patch.
    expect(chequePatchFromDraft(
      { ...existing, cheque_number: null, cheque_bank_name: null },
      draft({ paymentType: 'outbound', chequeNumber: '', chequeBankName: '' }),
    )).toBeNull()
    // Updating to a non-empty value sends the trimmed string.
    expect(chequePatchFromDraft(existing, draft({
      paymentType: 'outbound',
      chequeNumber: ' 000456 ',
      chequeBankName: ' الراجحي ',
    }))).toEqual({ cheque_number: '000456', cheque_bank_name: 'الراجحي' })
    // Manual sequencing omits cheque_number even if the draft string differs.
    expect(chequePatchFromDraft(existing, draft({
      paymentType: 'outbound',
      chequeNumber: '',
      chequeBankName: 'الأهلي',
    }), { direction: 'outbound', manualNumber: true })).toBeNull()
  })

  it('keeps the cheque filters in the list query', () => {
    const filters = chequeFiltersFromQuery({ cheque_status: 'in_hand', postdated: 'true', maturity_from: '2026-12-01', page: '2' })
    expect(chequeListParams(filters)).toMatchObject({ cheque_status: 'in_hand', postdated: 'true', maturity_from: '2026-12-01', offset: 25 })
    const matured = chequeFiltersFromQuery({ matured: 'true', date_from: '2026-12-01' })
    expect(chequeListParams(matured)).toMatchObject({ matured: 'true', date_from: '2026-12-01' })
    expect(chequeActiveFilterCount(matured)).toBe(2)
  })

  it('reads and writes the one timing choice from the two query flags', () => {
    expect(CHEQUE_TIMINGS.map(timing => [timing, chequeTimingQuery(timing)])).toEqual([
      ['all', {}], ['postdated', { postdated: 'true' }], ['matured', { matured: 'true' }], ['upcoming', { matured: 'false' }],
    ])
    expect(chequeTimingOf(chequeFiltersFromQuery({ postdated: 'true' }))).toBe('postdated')
    expect(chequeTimingOf(chequeFiltersFromQuery({ matured: 'true' }))).toBe('matured')
    expect(chequeTimingOf(chequeFiltersFromQuery({ matured: 'false' }))).toBe('upcoming')
    expect(chequeTimingOf(chequeFiltersFromQuery({}))).toBe('all')
  })
})

describe('cheque setup readiness and KPIs', () => {
  it('lists only the setup items the summary reports as not ready', () => {
    expect(chequeSetupProblems(undefined)).toEqual([])
    expect(chequeSetupProblems(summary().setup)).toEqual([])
    expect(chequeSetupProblems(summary({ incoming_ready: false }).setup)).toEqual(['incoming'])
    expect(chequeSetupProblems(summary({ outgoing_ready: false, deposit_ready: false }).setup)).toEqual(['outgoing', 'deposit'])
  })

  it('counts the open cheques and links each status tile into the same filtered list', () => {
    const base = summary()
    base.statuses.in_hand = { count: 2, totals: [] }
    base.statuses.deposited = { count: 1, totals: [] }
    base.postdated_open_count = 2
    const t = (key: string) => key
    const tiles = chequeKpiTiles(chequeFiltersFromQuery({ payment_type: 'inbound' }), base, t)
    expect(tiles.find(tile => tile.id === 'open')?.value).toBe(3)
    expect(tiles.find(tile => tile.id === 'in_hand')?.to).toContain('cheque_status=in_hand')
    expect(tiles.find(tile => tile.id === 'in_hand')?.to).toContain('payment_type=inbound')
    expect(tiles.find(tile => tile.id === 'postdated')?.value).toBe(2)
    expect(tiles.find(tile => tile.id === 'maturing')).toMatchObject({ value: 0 })
  })

  it('titles a draft by its number, then its name, then its id', () => {
    const row = { id: 5, name: null, cheque_number: null } as Pick<FinanceCheque, 'id' | 'name' | 'cheque_number'>
    expect(chequeTitle({ ...row, cheque_number: '1001' }, 'Draft')).toBe('1001')
    expect(chequeTitle({ ...row, name: 'CHK/5' }, 'Draft')).toBe('CHK/5')
    expect(chequeTitle(row, 'Draft')).toBe('Draft #5')
  })
})
