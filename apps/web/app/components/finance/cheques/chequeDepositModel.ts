import type { FinanceCheque, FinanceChequeDeposit, FinanceChequeDepositCreate, FinanceChequeDepositPatch } from '@liwan/contracts'
import { queryDay, queryText } from '../../../utils/routeQuery'
import { CHEQUE_PAGE_SIZE } from './chequeModel'

type Query = Record<string, unknown>

export interface DepositListFilters {
  q: string
  state: FinanceChequeDeposit['state'] | null
  dateFrom: string | null
  dateTo: string | null
  page: number
}

export function depositFiltersFromQuery(query: Query): DepositListFilters {
  const state = queryText(query.state)
  const page = Number(queryText(query.page))
  const dateFrom = queryDay(query.date_from)
  const dateTo = queryDay(query.date_to)
  return {
    q: queryText(query.q) ?? '',
    state: state === 'draft' || state === 'done' ? state : null,
    dateFrom,
    dateTo: !dateFrom || !dateTo || dateFrom <= dateTo ? dateTo : null,
    page: Number.isSafeInteger(page) && page > 0 ? page : 1,
  }
}

export function depositActiveFilterCount(filters: DepositListFilters): number {
  return Number(!!filters.q) + Number(!!filters.state) + Number(!!filters.dateFrom) + Number(!!filters.dateTo)
}

export function depositListParams(filters: DepositListFilters) {
  return {
    ...(filters.state ? { state: filters.state } : {}),
    ...(filters.dateFrom ? { date_from: filters.dateFrom } : {}),
    ...(filters.dateTo ? { date_to: filters.dateTo } : {}),
    ...(filters.q ? { q: filters.q } : {}),
    limit: CHEQUE_PAGE_SIZE,
    offset: (filters.page - 1) * CHEQUE_PAGE_SIZE,
  }
}

export interface DepositDraft {
  depositDate: string | null
  journalId: number | null
  bankJournalId: number | null
  chequeIds: number[]
}

export type DepositErrors = Partial<Record<'depositDate' | 'journalId' | 'bankJournalId' | 'chequeIds', 'required' | 'same'>>

export function validateDepositDraft(draft: DepositDraft): DepositErrors {
  return {
    ...(draft.depositDate ? {} : { depositDate: 'required' as const }),
    ...(draft.journalId ? {} : { journalId: 'required' as const }),
    ...(draft.bankJournalId ? {} : { bankJournalId: 'required' as const }),
    ...(draft.journalId && draft.journalId === draft.bankJournalId ? { bankJournalId: 'same' as const } : {}),
  }
}

export function buildDepositCreate(draft: DepositDraft): FinanceChequeDepositCreate {
  return {
    deposit_date: draft.depositDate!,
    journal_id: draft.journalId!,
    bank_journal_id: draft.bankJournalId!,
    ...(draft.chequeIds.length ? { cheque_ids: [...draft.chequeIds] } : {}),
  }
}

export function depositPatchFromDraft(deposit: Pick<FinanceChequeDeposit, 'deposit_date' | 'bank_journal'> & { cheques?: readonly Pick<FinanceCheque, 'id'>[] }, draft: DepositDraft): FinanceChequeDepositPatch | null {
  const currentIds = (deposit.cheques ?? []).map(cheque => cheque.id)
  const sameCheques = currentIds.length === draft.chequeIds.length && currentIds.every((id, index) => id === draft.chequeIds[index])
  const patch: FinanceChequeDepositPatch = {
    ...(draft.depositDate && draft.depositDate !== deposit.deposit_date ? { deposit_date: draft.depositDate } : {}),
    ...(draft.bankJournalId && draft.bankJournalId !== deposit.bank_journal.id ? { bank_journal_id: draft.bankJournalId } : {}),
    ...(!sameCheques ? { cheque_ids: [...draft.chequeIds] } : {}),
  }
  return Object.keys(patch).length ? patch : null
}

/** A cheque is too young for this deposit when its post-dated maturity is after the deposit date (the server refuses the same cheques). */
export function immatureCheques(cheques: readonly Pick<FinanceCheque, 'id' | 'maturity_date'>[], depositDate: string | null, selected: readonly number[]): number[] {
  if (!depositDate) return []
  const chosen = new Set(selected)
  return cheques.filter(cheque => chosen.has(cheque.id) && !!cheque.maturity_date && cheque.maturity_date > depositDate).map(cheque => cheque.id)
}
