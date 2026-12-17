import type {
  FinanceEntryTemplateCreate,
  FinanceEntryTemplateDetail,
  FinanceEntryTemplateLine,
  FinanceEntryTemplateLineInput,
  FinanceEntryTemplatePatch,
  FinanceTemplateEntryCreate,
} from '@liwan/contracts'
import type { LineEditorLine } from '@/components/shared/form/lineEditor'
import type { EntryTemplateListParams } from '@/composables/finance/useFinanceRecurring'
import { queryPositiveInt, queryText } from '../../../utils/routeQuery'
import {
  buildScheduleInput,
  scheduleErrorKey,
  validateScheduleDraft,
  type FinanceScheduleFrequency,
} from '../schedule/scheduleModel'

export const TEMPLATES_PATH = '/finance/accounting/templates'
export const TEMPLATE_PAGE_SIZE = 25
export const TEMPLATE_MIN_LINES = 2
export const TEMPLATE_FORMULA_MAX = 200

export const templateRecordPath = (id: number) => `${TEMPLATES_PATH}/${id}`

export interface EntryTemplateListFilters {
  q: string
  page: number
}

export function templateFiltersFromQuery(query: Record<string, unknown>): EntryTemplateListFilters {
  return {
    q: queryText(query.q) ?? '',
    page: queryPositiveInt(query.page) ?? 1,
  }
}

export function templateActiveFilterCount(filters: EntryTemplateListFilters): number {
  return Number(!!filters.q)
}

export function templateListParams(filters: EntryTemplateListFilters): EntryTemplateListParams {
  return {
    ...(filters.q ? { q: filters.q } : {}),
    limit: TEMPLATE_PAGE_SIZE,
    offset: (filters.page - 1) * TEMPLATE_PAGE_SIZE,
  }
}

export type TemplateLineDirection = 'debit' | 'credit'
export type TemplateLineKind = 'input' | 'computed'

export interface TemplateLineDraft extends LineEditorLine {
  sequence: string
  accountId: number | null
  partnerId: number | null
  direction: TemplateLineDirection
  kind: TemplateLineKind
  formula: string
  /** Preserves stored analytic split while the edited line keeps the same account. */
  analytic: { accountId: number; split: Record<string, number> } | null
}

export interface TemplateFormDraft {
  name: string
  journalId: number | null
  ref: string
  lines: TemplateLineDraft[]
}

export type TemplateLineErrorField = 'sequence' | 'name' | 'account' | 'formula'

export interface TemplateFormErrors {
  name: boolean
  journal: boolean
  tooFewLines: boolean
  lines: Array<Partial<Record<TemplateLineErrorField, true>>>
}

let nextLineKey = 1

export function newTemplateLine(sequence = 1, direction: TemplateLineDirection = 'debit'): TemplateLineDraft {
  return {
    key: nextLineKey++,
    sequence: String(sequence),
    name: '',
    quantity: '1',
    discount: '0',
    productId: null,
    productName: '',
    accountId: null,
    partnerId: null,
    direction,
    kind: 'input',
    formula: '',
    analytic: null,
  }
}

export function nextTemplateSequence(lines: readonly Pick<TemplateLineDraft, 'sequence'>[]): number {
  let highest = 0
  for (const line of lines) {
    const parsed = parseSequence(line.sequence)
    if (parsed !== null && parsed > highest) highest = parsed
  }
  return highest + 1
}

export function emptyTemplateDraft(): TemplateFormDraft {
  return {
    name: '',
    journalId: null,
    ref: '',
    lines: [newTemplateLine(1, 'debit'), newTemplateLine(2, 'credit')],
  }
}

export function parseSequence(raw: string): number | null {
  const trimmed = raw.trim()
  if (!/^[1-9]\d*$/.test(trimmed)) return null
  const value = Number(trimmed)
  return Number.isSafeInteger(value) && value >= 1 && value <= 2147483647 ? value : null
}

type Token = { kind: 'num' | 'ref' | 'op' | 'lparen' | 'rparen'; value: string }

function tokenizeFormula(source: string): Token[] | null {
  const tokens: Token[] = []
  let index = 0
  while (index < source.length) {
    const char = source[index]!
    if (/\s/.test(char)) {
      index++
      continue
    }
    if (char === '(') {
      tokens.push({ kind: 'lparen', value: char })
      index++
      continue
    }
    if (char === ')') {
      tokens.push({ kind: 'rparen', value: char })
      index++
      continue
    }
    if (char === '+' || char === '-' || char === '*' || char === '/') {
      if (char === '*' && source[index + 1] === '*') return null
      if (char === '/' && source[index + 1] === '/') return null
      tokens.push({ kind: 'op', value: char })
      index++
      continue
    }
    if (char === 'L') {
      const match = /^L([1-9]\d*)(?![A-Za-z0-9_])/.exec(source.slice(index))
      if (!match) return null
      tokens.push({ kind: 'ref', value: match[1]! })
      index += match[0].length
      continue
    }
    const numberMatch = /^(?:\d+(?:\.\d*)?|\.\d+)(?![A-Za-z0-9_.])/.exec(source.slice(index))
    if (numberMatch) {
      tokens.push({ kind: 'num', value: numberMatch[0] })
      index += numberMatch[0].length
      continue
    }
    return null
  }
  return tokens
}

/** Validates an arithmetic formula: numbers, `L<n>` references to earlier lines, `+ - * /`, unary `+/-`, parentheses, <= 200 chars. */
export function validTemplateFormula(raw: string, sequence: number, sequences: ReadonlySet<number>): boolean {
  const trimmed = raw.trim()
  if (!trimmed || trimmed.length > TEMPLATE_FORMULA_MAX) return false
  const tokens = tokenizeFormula(trimmed)
  if (!tokens || tokens.length === 0) return false
  let pos = 0

  function parseExpr(): boolean {
    if (!parseTerm()) return false
    while (pos < tokens!.length && tokens![pos]!.kind === 'op' && (tokens![pos]!.value === '+' || tokens![pos]!.value === '-')) {
      pos++
      if (!parseTerm()) return false
    }
    return true
  }

  function parseTerm(): boolean {
    if (!parseUnary()) return false
    while (pos < tokens!.length && tokens![pos]!.kind === 'op' && (tokens![pos]!.value === '*' || tokens![pos]!.value === '/')) {
      pos++
      if (!parseUnary()) return false
    }
    return true
  }

  function parseUnary(): boolean {
    if (pos < tokens!.length && tokens![pos]!.kind === 'op' && (tokens![pos]!.value === '+' || tokens![pos]!.value === '-')) {
      pos++
      return parseUnary()
    }
    return parsePrimary()
  }

  function parsePrimary(): boolean {
    const token = tokens![pos]
    if (!token) return false
    if (token.kind === 'num') {
      pos++
      return Number.isFinite(Number(token.value))
    }
    if (token.kind === 'ref') {
      pos++
      const target = Number(token.value)
      return target > 0 && target < sequence && sequences.has(target)
    }
    if (token.kind === 'lparen') {
      pos++
      if (!parseExpr()) return false
      if (tokens![pos]?.kind !== 'rparen') return false
      pos++
      return true
    }
    return false
  }

  return parseExpr() && pos === tokens.length
}

export function validateTemplateDraft(draft: TemplateFormDraft): TemplateFormErrors {
  const counts = new Map<number, number>()
  const parsedSequences = draft.lines.map(line => parseSequence(line.sequence))
  for (const seq of parsedSequences) {
    if (seq !== null) counts.set(seq, (counts.get(seq) ?? 0) + 1)
  }
  const allSequences = new Set(counts.keys())

  const lines = draft.lines.map((line, index): Partial<Record<TemplateLineErrorField, true>> => {
    const seq = parsedSequences[index] ?? null
    const badSequence = seq === null || (counts.get(seq) ?? 0) > 1
    const badFormula = line.kind === 'computed' && (seq === null || !validTemplateFormula(line.formula, seq, allSequences))
    return {
      ...(badSequence ? { sequence: true as const } : {}),
      ...(line.name.trim() ? {} : { name: true as const }),
      ...(line.accountId ? {} : { account: true as const }),
      ...(badFormula ? { formula: true as const } : {}),
    }
  })

  return {
    name: !draft.name.trim(),
    journal: !draft.journalId,
    tooFewLines: draft.lines.length < TEMPLATE_MIN_LINES,
    lines,
  }
}

export function hasTemplateErrors(errors: TemplateFormErrors): boolean {
  return errors.name || errors.journal || errors.tooFewLines || errors.lines.some(line => Object.keys(line).length > 0)
}

function analyticSplitOf(line: FinanceEntryTemplateLine): Record<string, number> {
  const split: Record<string, number> = {}
  for (const share of line.analytic_distribution) split[String(share.account.id)] = (split[String(share.account.id)] ?? 0) + share.percent
  return split
}

export function templateDraftFromRecord(template: FinanceEntryTemplateDetail): TemplateFormDraft {
  return {
    name: template.name,
    journalId: template.journal.id,
    ref: template.ref,
    lines: template.lines.map(line => ({
      key: nextLineKey++,
      sequence: String(line.sequence),
      name: line.name,
      quantity: '1',
      discount: '0',
      productId: null,
      productName: '',
      accountId: line.account.id,
      partnerId: line.partner?.id ?? null,
      direction: line.direction,
      kind: line.kind,
      formula: line.formula ?? '',
      analytic: { accountId: line.account.id, split: analyticSplitOf(line) },
    })),
  }
}

function linePayload(line: TemplateLineDraft): FinanceEntryTemplateLineInput {
  return {
    sequence: parseSequence(line.sequence)!,
    name: line.name.trim(),
    account_id: line.accountId!,
    ...(line.partnerId ? { partner_id: line.partnerId } : {}),
    direction: line.direction,
    kind: line.kind,
    ...(line.kind === 'computed' ? { formula: line.formula.trim() } : {}),
    ...(line.analytic && line.analytic.accountId === line.accountId ? { analytic_distribution: line.analytic.split } : {}),
  }
}

export function buildTemplateCreate(draft: TemplateFormDraft): FinanceEntryTemplateCreate {
  const ref = draft.ref.trim()
  return {
    name: draft.name.trim(),
    journal_id: draft.journalId!,
    ...(ref ? { ref } : {}),
    lines: draft.lines.map(linePayload),
  }
}

const flatLines = (draft: TemplateFormDraft) => JSON.stringify(draft.lines.map(({ key: _key, ...rest }) => rest))

export function buildTemplatePatch(draft: TemplateFormDraft, initial: TemplateFormDraft): FinanceEntryTemplatePatch {
  const patch: FinanceEntryTemplatePatch = {}
  if (draft.name.trim() !== initial.name.trim()) patch.name = draft.name.trim()
  if (draft.journalId !== initial.journalId && draft.journalId !== null) patch.journal_id = draft.journalId
  if (draft.ref.trim() !== initial.ref.trim()) patch.ref = draft.ref.trim()
  if (flatLines(draft) !== flatLines(initial)) patch.lines = draft.lines.map(linePayload)
  return patch
}

export function templateDraftDirty(draft: TemplateFormDraft, initial: TemplateFormDraft): boolean {
  return draft.name.trim() !== initial.name.trim()
    || draft.journalId !== initial.journalId
    || draft.ref.trim() !== initial.ref.trim()
    || flatLines(draft) !== flatLines(initial)
}

export interface TemplateGenerateAmountRow {
  sequence: number
  name: string
  accountName: string
  direction: TemplateLineDirection
  amount: string
}

export interface TemplateGenerateDraft {
  date: string | null
  ref: string
  partnerId: number | null
  amounts: TemplateGenerateAmountRow[]
  enableSchedule: boolean
  autoPost: FinanceScheduleFrequency
  until: string | null
}

export interface TemplateGenerateErrors {
  date: boolean
  amounts: boolean[]
  untilBeforeDate: boolean
}

export function generateDraftFromTemplate(template: FinanceEntryTemplateDetail): TemplateGenerateDraft {
  return {
    date: null,
    ref: template.ref,
    partnerId: null,
    amounts: template.lines
      .filter(line => line.kind === 'input')
      .map(line => ({
        sequence: line.sequence,
        name: line.name,
        accountName: line.account.name,
        direction: line.direction,
        amount: '',
      })),
    enableSchedule: false,
    autoPost: 'monthly',
    until: null,
  }
}

function parseNonNegativeAmount(raw: string): number | null {
  const trimmed = raw.trim()
  if (!trimmed || !/^(?:\d+(?:\.\d*)?|\.\d+)$/.test(trimmed)) return null
  const value = Number(trimmed)
  return Number.isFinite(value) && value >= 0 && value < 1e12 ? value : null
}

export function validateGenerateDraft(draft: TemplateGenerateDraft): TemplateGenerateErrors {
  const scheduleErrors = draft.enableSchedule
    ? validateScheduleDraft({ autoPost: draft.autoPost, until: draft.until }, draft.date)
    : { untilBeforeDate: false }
  return {
    date: !draft.date,
    amounts: draft.amounts.map(row => parseNonNegativeAmount(row.amount) === null),
    untilBeforeDate: scheduleErrors.untilBeforeDate,
  }
}

export function hasGenerateErrors(errors: TemplateGenerateErrors): boolean {
  return errors.date || errors.untilBeforeDate || errors.amounts.some(Boolean)
}

export function buildGeneratePayload(draft: TemplateGenerateDraft, templateDefaultRef = ''): FinanceTemplateEntryCreate {
  const ref = draft.ref.trim()
  const defaultRef = templateDefaultRef.trim()
  return {
    date: draft.date!,
    ...(ref || defaultRef ? { ref } : {}),
    ...(draft.partnerId !== null ? { partner_id: draft.partnerId } : {}),
    amounts: draft.amounts.map(row => ({ sequence: row.sequence, amount: parseNonNegativeAmount(row.amount)! })),
    ...(draft.enableSchedule ? { schedule: buildScheduleInput({ autoPost: draft.autoPost, until: draft.until }) } : {}),
  }
}

export function generateDraftDirty(draft: TemplateGenerateDraft, initial: TemplateGenerateDraft): boolean {
  return JSON.stringify(draft) !== JSON.stringify(initial)
}

const TEMPLATE_ERROR_KEYS: Record<string, string> = {
  name_taken: 'finance.recurring.errors.nameTaken',
  template_formula_invalid: 'finance.recurring.errors.formulaInvalid',
  template_amounts_mismatch: 'finance.recurring.errors.amountsMismatch',
  unbalanced: 'financeAccounting.errors.unbalanced',
}

export function templateErrorKey(code: string): string | null {
  return TEMPLATE_ERROR_KEYS[code] ?? scheduleErrorKey(code)
}
