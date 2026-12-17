import type {
  FinanceReconcileModel,
  FinanceReconcileModelCreate,
  FinanceReconcileModelLine,
  FinanceReconcileModelLineInput,
  FinanceReconcileModelPatch,
} from '@liwan/contracts'
import { assetAnalyticDistribution, assetAnalyticShares, validAssetShare, type AssetAnalyticShareDraft } from '../assets/assetAnalyticShares'

// The draft a bank reconciliation rule is edited in and the bodies it sends. An edit sends only what changed: all the
// conditions when one changed, all the lines when one changed (the server replaces them together).
export type RuleAmountMode = NonNullable<FinanceReconcileModel['match_amount']> | 'any'
export type RuleLabelMode = NonNullable<FinanceReconcileModel['match_label']> | 'any'
export type RuleLineAmountType = FinanceReconcileModelLine['amount_type']

export const RULE_MAX_LINES = 20
const PERCENT_TYPES: readonly RuleLineAmountType[] = ['percentage', 'percentage_st_line']

export interface RuleRef { id: number; name: string }

export interface RuleLineDraft {
  /** Identifies the row in the form while it is edited; never sent. */
  key: number
  accountId: number | null
  accountLabel: string
  partner: RuleRef | null
  label: string
  amountType: RuleLineAmountType
  amountString: string
  taxes: RuleRef[]
  shares: AssetAnalyticShareDraft[]
}

export interface RuleDraft {
  name: string
  sequence: number
  journals: RuleRef[]
  partners: RuleRef[]
  amountMode: RuleAmountMode
  /** The limits as typed (a decimal box keeps its string); empty while unset. */
  amountMin: string
  amountMax: string
  labelMode: RuleLabelMode
  labelParam: string
  lines: RuleLineDraft[]
}

const trim = (value: string) => value.trim()
let nextKey = 0

export function newRuleLine(): RuleLineDraft {
  return { key: ++nextKey, accountId: null, accountLabel: '', partner: null, label: '', amountType: 'percentage', amountString: '100', taxes: [], shares: [] }
}

function lineDraft(line: FinanceReconcileModelLine): RuleLineDraft {
  return {
    key: ++nextKey,
    accountId: line.account?.id ?? null,
    accountLabel: line.account?.name ?? '',
    partner: line.partner,
    label: line.label,
    amountType: line.amount_type,
    amountString: line.amount_string,
    taxes: line.taxes,
    shares: assetAnalyticShares(line.analytic_distribution),
  }
}

export function ruleDraft(rule?: FinanceReconcileModel): RuleDraft {
  return {
    name: rule?.name ?? '',
    sequence: rule?.sequence ?? 10,
    journals: rule?.match_journals ?? [],
    partners: rule?.match_partners ?? [],
    amountMode: rule?.match_amount ?? 'any',
    amountMin: rule?.match_amount ? String(rule.match_amount_min) : '',
    amountMax: rule?.match_amount ? String(rule.match_amount_max) : '',
    labelMode: rule?.match_label ?? 'any',
    labelParam: rule?.match_label_param ?? '',
    lines: rule ? rule.lines.map(lineDraft) : [newRuleLine()],
  }
}

const limit = (value: string) => value.trim() === '' || !Number.isFinite(Number(value)) ? null : Number(value)
export const needsMin = (mode: RuleAmountMode) => mode === 'greater' || mode === 'between'
export const needsMax = (mode: RuleAmountMode) => mode === 'lower' || mode === 'between'

const validRegex = (pattern: string) => {
  try { new RegExp(pattern); return true } catch { return false }
}

function lineProblem(line: RuleLineDraft): 'account' | 'amountValue' | 'regex' | 'shares' | null {
  if (line.accountId === null) return 'account'
  const value = trim(line.amountString)
  if (line.amountType === 'regex') {
    if (!value) return 'amountValue'
    if (!validRegex(value)) return 'regex'
  } else {
    const amount = Number(value)
    if (!value || !Number.isFinite(amount) || amount <= 0) return 'amountValue'
    if (PERCENT_TYPES.includes(line.amountType) && amount > 100) return 'amountValue'
  }
  return line.shares.every(share => validAssetShare(share.percent)) ? null : 'shares'
}

/** The first thing that keeps the draft from being saved, as the key of its message under `form.problems`; null when it can be. */
export function ruleProblem(draft: RuleDraft): string | null {
  if (!trim(draft.name)) return 'name'
  if (!draft.partners.length && draft.amountMode === 'any' && draft.labelMode === 'any') return 'condition'
  if (draft.labelMode !== 'any') {
    if (!trim(draft.labelParam)) return 'labelParam'
    if (draft.labelMode === 'match_regex' && !validRegex(trim(draft.labelParam))) return 'regex'
  }
  const min = limit(draft.amountMin)
  const max = limit(draft.amountMax)
  if ((needsMin(draft.amountMode) && min === null) || (needsMax(draft.amountMode) && max === null)) return 'amountRange'
  if (draft.amountMode === 'between' && min! > max!) return 'amountRange'
  if (!draft.lines.length || draft.lines.length > RULE_MAX_LINES) return 'lines'
  for (const line of draft.lines) {
    const problem = lineProblem(line)
    if (problem) return problem
  }
  return null
}

function conditions(draft: RuleDraft) {
  return {
    match_journal_ids: draft.journals.map(journal => journal.id),
    match_partner_ids: draft.partners.map(partner => partner.id),
    match_amount: draft.amountMode === 'any' ? null : draft.amountMode,
    match_amount_min: needsMin(draft.amountMode) ? limit(draft.amountMin) ?? 0 : 0,
    match_amount_max: needsMax(draft.amountMode) ? limit(draft.amountMax) ?? 0 : 0,
    match_label: draft.labelMode === 'any' ? null : draft.labelMode,
    match_label_param: draft.labelMode === 'any' ? '' : trim(draft.labelParam),
  }
}

function lineInputs(draft: RuleDraft): FinanceReconcileModelLineInput[] {
  return draft.lines.map((line, index) => ({
    sequence: (index + 1) * 10,
    account_id: line.accountId!,
    partner_id: line.partner?.id ?? null,
    ...(trim(line.label) ? { label: trim(line.label) } : {}),
    amount_type: line.amountType,
    amount_string: trim(line.amountString),
    tax_ids: line.taxes.map(tax => tax.id),
    analytic_distribution: assetAnalyticDistribution(line.shares),
  }))
}

export function ruleCreate(draft: RuleDraft): FinanceReconcileModelCreate {
  return { name: trim(draft.name), sequence: draft.sequence, ...conditions(draft), lines: lineInputs(draft) }
}

const sameLines = (draft: RuleDraft, rule: FinanceReconcileModel) => JSON.stringify(lineInputs(draft)) === JSON.stringify(lineInputs(ruleDraft(rule)))
const sameConditions = (draft: RuleDraft, rule: FinanceReconcileModel) => JSON.stringify(conditions(draft)) === JSON.stringify(conditions(ruleDraft(rule)))

/** Only what changed; null when nothing did. */
export function rulePatch(rule: FinanceReconcileModel, draft: RuleDraft): FinanceReconcileModelPatch | null {
  const patch: FinanceReconcileModelPatch = {
    ...(trim(draft.name) !== rule.name ? { name: trim(draft.name) } : {}),
    ...(draft.sequence !== rule.sequence ? { sequence: draft.sequence } : {}),
    ...(sameConditions(draft, rule) ? {} : conditions(draft)),
    ...(sameLines(draft, rule) ? {} : { lines: lineInputs(draft) }),
  }
  return Object.keys(patch).length ? patch : null
}

export interface ConditionPart { key: string; params: Record<string, string> }

// Numbers sit in their own left-to-right isolate, so a minus sign stays at the front of its figure inside right-to-left text.
const isolate = (value: number) => `\u2066${value}\u2069`
const listNames = (items: readonly RuleRef[]) => items.map(item => item.name).join(', ')

/** What a rule asks of a line, as `reconcileModels.conditions` message keys with their values (empty when it asks nothing). */
export function ruleConditionParts(rule: FinanceReconcileModel): ConditionPart[] {
  return [
    ...(rule.match_journals.length ? [{ key: 'journals', params: { names: listNames(rule.match_journals) } }] : []),
    ...(rule.match_partners.length ? [{ key: 'partners', params: { names: listNames(rule.match_partners) } }] : []),
    ...(rule.match_amount ? [{ key: `amount.${rule.match_amount}`, params: { min: isolate(rule.match_amount_min), max: isolate(rule.match_amount_max) } }] : []),
    ...(rule.match_label ? [{ key: `label.${rule.match_label}`, params: { text: rule.match_label_param } }] : []),
  ]
}
