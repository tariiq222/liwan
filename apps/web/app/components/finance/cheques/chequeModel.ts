import type { FinanceCheque, FinanceChequeCreate, FinanceChequeDeposit, FinanceChequePatch, FinanceChequeStatus, FinanceChequeSummary, FinancePaymentRegister } from '@liwan/contracts'
import type { StatusTone } from '@liwan/ui/app/utils/statusTone'
import { kpiLink } from '@liwan/ui/app/utils/kpiLink'
import type { KpiTile } from '@liwan/ui/app/utils/kpiTile'
import { queryDay, queryText } from '../../../utils/routeQuery'

export const CHEQUES_PATH = '/finance/cheques'
export const CHEQUE_DEPOSITS_PATH = '/finance/cheques/deposits'
export const CHEQUE_PAGE_SIZE = 25
export const CHEQUE_STATUSES = ['draft', 'in_hand', 'deposited', 'issued', 'cleared', 'bounced', 'canceled'] as const satisfies readonly FinanceChequeStatus[]
export const CHEQUE_DIRECTIONS = ['inbound', 'outbound'] as const satisfies readonly FinanceCheque['payment_type'][]

export const CHEQUE_STATUS_TONE: Record<FinanceChequeStatus, StatusTone> = {
  draft: 'neutral',
  in_hand: 'info',
  deposited: 'warning',
  issued: 'info',
  cleared: 'success',
  bounced: 'destructive',
  canceled: 'neutral',
}

export const DEPOSIT_STATE_TONE: Record<FinanceChequeDeposit['state'], StatusTone> = {
  draft: 'neutral',
  done: 'success',
}

type Query = Record<string, unknown>
type Translate = (key: string, values?: Record<string, unknown>, count?: number) => string

export interface ChequeListFilters {
  q: string
  paymentType: FinanceCheque['payment_type'] | null
  status: FinanceChequeStatus | null
  partnerId: number | null
  dateFrom: string | null
  dateTo: string | null
  maturityFrom: string | null
  maturityTo: string | null
  postdated: boolean
  /** `true`: only cheques whose maturity has arrived; `false`: only those still to mature; `null`: either. */
  matured: boolean | null
  page: number
}

export const CHEQUE_TIMINGS = ['all', 'postdated', 'matured', 'upcoming'] as const
export type ChequeTiming = typeof CHEQUE_TIMINGS[number]

export function chequeFiltersFromQuery(query: Query): ChequeListFilters {
  const type = queryText(query.payment_type)
  const status = queryText(query.cheque_status)
  const partner = Number(queryText(query.partner_id))
  const page = Number(queryText(query.page))
  const dateFrom = queryDay(query.date_from)
  const dateTo = queryDay(query.date_to)
  const maturityFrom = queryDay(query.maturity_from)
  const maturityTo = queryDay(query.maturity_to)
  return {
    q: queryText(query.q) ?? '',
    paymentType: CHEQUE_DIRECTIONS.find(value => value === type) ?? null,
    status: CHEQUE_STATUSES.find(value => value === status) ?? null,
    partnerId: Number.isSafeInteger(partner) && partner > 0 ? partner : null,
    dateFrom,
    dateTo: !dateFrom || !dateTo || dateFrom <= dateTo ? dateTo : null,
    maturityFrom,
    maturityTo: !maturityFrom || !maturityTo || maturityFrom <= maturityTo ? maturityTo : null,
    postdated: queryText(query.postdated) === 'true',
    matured: queryText(query.matured) === 'true' ? true : queryText(query.matured) === 'false' ? false : null,
    page: Number.isSafeInteger(page) && page > 0 ? page : 1,
  }
}

/** The one timing choice the filter bar shows, read from the two query flags the server understands. */
export function chequeTimingOf(filters: Pick<ChequeListFilters, 'postdated' | 'matured'>): ChequeTiming {
  if (filters.postdated) return 'postdated'
  if (filters.matured === true) return 'matured'
  if (filters.matured === false) return 'upcoming'
  return 'all'
}

/** The query values of a timing choice: post-dated, matured or still to mature, and nothing for all. */
export function chequeTimingQuery(timing: ChequeTiming): { postdated?: 'true'; matured?: 'true' | 'false' } {
  if (timing === 'postdated') return { postdated: 'true' }
  if (timing === 'matured') return { matured: 'true' }
  if (timing === 'upcoming') return { matured: 'false' }
  return {}
}

export function chequeActiveFilterCount(filters: ChequeListFilters): number {
  return Number(!!filters.q) + Number(!!filters.paymentType) + Number(!!filters.status) + Number(!!filters.partnerId)
    + Number(!!filters.dateFrom) + Number(!!filters.dateTo) + Number(!!filters.maturityFrom) + Number(!!filters.maturityTo)
    + Number(filters.postdated) + Number(filters.matured !== null)
}

export function chequeListParams(filters: ChequeListFilters) {
  return {
    ...(filters.paymentType ? { payment_type: filters.paymentType } : {}),
    ...(filters.status ? { cheque_status: filters.status } : {}),
    ...(filters.partnerId ? { partner_id: filters.partnerId } : {}),
    ...(filters.dateFrom ? { date_from: filters.dateFrom } : {}),
    ...(filters.dateTo ? { date_to: filters.dateTo } : {}),
    ...(filters.maturityFrom ? { maturity_from: filters.maturityFrom } : {}),
    ...(filters.maturityTo ? { maturity_to: filters.maturityTo } : {}),
    ...(filters.postdated ? { postdated: 'true' } : {}),
    ...(filters.matured !== null ? { matured: String(filters.matured) } : {}),
    ...(filters.q ? { q: filters.q } : {}),
    limit: CHEQUE_PAGE_SIZE,
    offset: (filters.page - 1) * CHEQUE_PAGE_SIZE,
  }
}

export function chequeSummaryParams(filters: ChequeListFilters) {
  const { limit: _limit, offset: _offset, cheque_status: _status, ...params } = chequeListParams(filters)
  return params
}

/** The cheque setup items still missing, in the order the banner lists them. */
export function chequeSetupProblems(setup: FinanceChequeSummary['setup'] | undefined): Array<'incoming' | 'outgoing' | 'deposit'> {
  if (!setup) return []
  return [
    ...(setup.incoming_ready ? [] : ['incoming' as const]),
    ...(setup.outgoing_ready ? [] : ['outgoing' as const]),
    ...(setup.deposit_ready ? [] : ['deposit' as const]),
  ]
}

export function chequeTitle(cheque: Pick<FinanceCheque, 'id' | 'name' | 'cheque_number'>, draftLabel: string): string {
  return cheque.cheque_number || cheque.name || `${draftLabel} #${cheque.id}`
}

export interface ChequeDraft {
  mode: 'settlement' | 'standalone'
  invoiceIds: number[]
  paymentType: FinanceCheque['payment_type']
  partnerId: number | null
  amount: string
  paymentDate: string | null
  journalId: number | null
  chequeNumber: string
  chequeBankName: string
  maturityDate: string | null
  memo: string
}

export type ChequeErrors = Partial<Record<'invoiceIds' | 'partnerId' | 'amount' | 'paymentDate' | 'journalId' | 'chequeNumber' | 'chequeBankName' | 'maturityDate', 'required' | 'format' | 'order'>>

/** What the form knows beyond the draft: the settlement direction (from its invoices) and whether the journal numbers issued cheques itself. */
export interface ChequeDraftOptions {
  direction?: FinanceCheque['payment_type'] | null
  manualNumber?: boolean
}

const OUTBOUND_NUMBER = /^[0-9]{1,18}$/

export function validateChequeDraft(draft: ChequeDraft, options: ChequeDraftOptions = {}): ChequeErrors {
  const amount = draft.amount.trim() === '' ? Number.NaN : Number(draft.amount)
  const number = draft.chequeNumber.trim()
  const bank = draft.chequeBankName.trim()
  const settlement = draft.mode === 'settlement'
  const direction = options.direction ?? (settlement ? null : draft.paymentType)
  const incoming = direction === 'inbound'
  const manual = !!options.manualNumber && direction === 'outbound'
  return {
    ...(settlement && !draft.invoiceIds.length ? { invoiceIds: 'required' as const } : {}),
    ...(settlement || draft.partnerId ? {} : { partnerId: 'required' as const }),
    ...(!(Number.isFinite(amount) && amount > 0) ? { amount: 'required' as const } : {}),
    ...(draft.paymentDate ? {} : { paymentDate: 'required' as const }),
    ...(draft.journalId ? {} : { journalId: 'required' as const }),
    ...(!manual && !number && incoming ? { chequeNumber: 'required' as const }
      : !manual && number && !incoming && !OUTBOUND_NUMBER.test(number) ? { chequeNumber: 'format' as const } : {}),
    ...(!bank && incoming ? { chequeBankName: 'required' as const } : {}),
    ...(draft.maturityDate && draft.paymentDate && draft.maturityDate <= draft.paymentDate ? { maturityDate: 'order' as const } : {}),
  }
}

/** Where the documents a settlement cheque names stand: not picked yet, still loading, one request failed, or all in hand. */
export type SettlementBills = 'idle' | 'loading' | 'failed' | 'ready'

export function settlementBillsState(selected: number, loaded: { records: readonly unknown[]; error: unknown }): SettlementBills {
  if (!selected) return 'idle'
  if (loaded.records.length === selected) return 'ready'
  return loaded.error ? 'failed' : 'loading'
}

/** True when the cheque ever carried withholding deducted from the vendor, live or reversed: its words and its paper were written for the net. */
export function chequeCarriedDeduction(cheque: Pick<FinanceCheque, 'withholding_lines'>): boolean {
  return cheque.withholding_lines.some(line => line.kind === 'D')
}

/** True when a posted cheque still carries withholding deducted from what the vendor receives (a reversed row deducts nothing). */
export function chequeHasDeduction(cheque: Pick<FinanceCheque, 'withholding_lines'>): boolean {
  return cheque.withholding_lines.some(line => line.kind === 'D' && line.stage !== 'reversed')
}

/**
 * The create body. A cheque for vendor bills passes the registration body its withholding preview answered: the documents,
 * amount, date, journal and memo come from that body alone, so what was previewed is exactly what is sent.
 */
export function buildChequeCreate(draft: ChequeDraft, options: ChequeDraftOptions = {}, previewed?: FinancePaymentRegister): FinanceChequeCreate {
  const number = draft.chequeNumber.trim()
  const bank = draft.chequeBankName.trim()
  const direction = options.direction ?? draft.paymentType
  const manual = !!options.manualNumber && direction === 'outbound'
  const money = previewed
    ? { amount: previewed.amount, payment_date: previewed.payment_date, journal_id: previewed.journal_id, ...(previewed.memo ? { memo: previewed.memo } : {}) }
    : { amount: Number(draft.amount), payment_date: draft.paymentDate!, journal_id: draft.journalId!, ...(draft.memo.trim() ? { memo: draft.memo.trim() } : {}) }
  const shared = {
    ...money,
    ...(!manual && number ? { cheque_number: number } : {}),
    ...(bank ? { cheque_bank_name: bank } : {}),
    ...(draft.maturityDate ? { maturity_date: draft.maturityDate } : {}),
  }
  if (draft.mode === 'settlement') return { ...shared, invoice_ids: [...(previewed ? previewed.invoice_ids : draft.invoiceIds)] } as FinanceChequeCreate
  return { ...shared, payment_type: draft.paymentType, partner_id: draft.partnerId! } as FinanceChequeCreate
}

export function chequePatchFromDraft(cheque: FinanceCheque, draft: ChequeDraft, options: ChequeDraftOptions = {}): FinanceChequePatch | null {
  const number = draft.chequeNumber.trim()
  const bank = draft.chequeBankName.trim()
  const manual = !!options.manualNumber && (options.direction ?? cheque.payment_type) === 'outbound'
  const patch: FinanceChequePatch = {
    ...(Number(draft.amount) !== cheque.amount ? { amount: Number(draft.amount) } : {}),
    ...(draft.paymentDate && draft.paymentDate !== cheque.date ? { payment_date: draft.paymentDate } : {}),
    ...(draft.journalId && draft.journalId !== cheque.journal.id ? { journal_id: draft.journalId } : {}),
    ...(!manual && number !== (cheque.cheque_number ?? '') ? { cheque_number: number || null } : {}),
    ...(bank !== (cheque.cheque_bank_name ?? '') ? { cheque_bank_name: bank || null } : {}),
    ...(draft.maturityDate !== cheque.maturity_date ? { maturity_date: draft.maturityDate } : {}),
    ...(draft.memo.trim() !== (cheque.memo ?? '') ? { memo: draft.memo.trim() } : {}),
  }
  return Object.keys(patch).length ? patch : null
}

export function chequeKpiTiles(filters: ChequeListFilters, summary: FinanceChequeSummary | undefined, t: Translate): KpiTile[] {
  const count = (status: FinanceChequeStatus) => summary?.statuses[status]?.count ?? null
  const base = filtersToQuery(filters)
  const link = (extra: Record<string, string | undefined> = {}) => kpiLink(CHEQUES_PATH, { ...base, ...extra })
  return [
    { id: 'open', label: t('financeCheques.kpi.open'), icon: 'i-lucide-banknote', value: openCount(summary) ?? null, to: link(), active: !filters.status },
    { id: 'in_hand', label: t('financeCheques.statuses.in_hand'), icon: 'i-lucide-hand-coins', value: count('in_hand'), to: link({ cheque_status: 'in_hand' }), clearTo: link(), active: filters.status === 'in_hand' },
    { id: 'deposited', label: t('financeCheques.statuses.deposited'), icon: 'i-lucide-landmark', value: count('deposited'), to: link({ cheque_status: 'deposited' }), clearTo: link(), active: filters.status === 'deposited', tone: 'warning' },
    { id: 'postdated', label: t('financeCheques.kpi.postdated'), icon: 'i-lucide-calendar-clock', value: summary?.postdated_open_count ?? null, to: link({ postdated: 'true' }), clearTo: link(), active: filters.postdated, tone: 'warning' },
    { id: 'maturing', label: t('financeCheques.kpi.maturing'), icon: 'i-lucide-clock', value: summary?.maturing_soon_count ?? null, tone: 'warning' },
  ]
}

function openCount(summary: FinanceChequeSummary | undefined): number | undefined {
  if (!summary) return undefined
  return (['draft', 'in_hand', 'deposited', 'issued'] as const).reduce((sum, status) => sum + (summary.statuses[status]?.count ?? 0), 0)
}

function filtersToQuery(filters: ChequeListFilters): Record<string, string | undefined> {
  return {
    q: filters.q || undefined,
    payment_type: filters.paymentType ?? undefined,
    partner_id: filters.partnerId ? String(filters.partnerId) : undefined,
    date_from: filters.dateFrom ?? undefined,
    date_to: filters.dateTo ?? undefined,
    maturity_from: filters.maturityFrom ?? undefined,
    maturity_to: filters.maturityTo ?? undefined,
    postdated: filters.postdated ? 'true' : undefined,
    matured: filters.matured === null ? undefined : String(filters.matured),
  }
}
