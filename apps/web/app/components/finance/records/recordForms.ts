import type {
  FinanceAccount,
  FinanceAccountCreate,
  FinanceAccountPatch,
  FinanceAssetProfile,
  FinanceAssetProfileCreate,
  FinanceAssetProfilePatch,
  FinanceJournal,
  FinanceJournalCreate,
  FinanceJournalPatch,
  FinancePaymentTerm,
  FinancePaymentTermCreate,
  FinancePaymentTermPatch,
  FinanceTax,
  FinanceTaxCreate,
  FinanceTaxPatch,
} from '@liwan/contracts'

// The drafts the setup editors fill in and the bodies they send. An edit sends only what changed (nothing when nothing did).
const trim = (value: string) => value.trim()
const changes = <T extends object>(patch: T): T | null => Object.keys(patch).length ? patch : null

export interface AccountDraft { code: string; name: string; accountType: FinanceAccount['account_type']; reconcile: boolean; currency: string }

export function accountDraft(account?: FinanceAccount): AccountDraft {
  return { code: account?.code ?? '', name: account?.name ?? '', accountType: account?.account_type ?? 'expense', reconcile: account?.reconcile ?? false, currency: account?.currency ?? '' }
}
export const accountValid = (draft: AccountDraft) => trim(draft.code) !== '' && trim(draft.name) !== ''
export function accountCreate(draft: AccountDraft): FinanceAccountCreate {
  return {
    code: trim(draft.code), name: trim(draft.name), account_type: draft.accountType, reconcile: draft.reconcile,
    ...(trim(draft.currency) ? { currency: trim(draft.currency).toUpperCase() } : {}),
  }
}
export function accountPatch(account: FinanceAccount, draft: AccountDraft): FinanceAccountPatch | null {
  const currency = trim(draft.currency).toUpperCase() || null
  return changes<FinanceAccountPatch>({
    ...(trim(draft.code) !== account.code ? { code: trim(draft.code) } : {}),
    ...(trim(draft.name) !== account.name ? { name: trim(draft.name) } : {}),
    ...(draft.accountType !== account.account_type ? { account_type: draft.accountType } : {}),
    ...(draft.reconcile !== account.reconcile ? { reconcile: draft.reconcile } : {}),
    ...(currency !== account.currency ? { currency } : {}),
  })
}

export interface JournalMethodDraft { code: string; name: string; paymentAccountId: number | null; paymentAccountName: string | null }

export interface JournalDraft {
  name: string
  code: string
  type: FinanceJournal['type']
  currency: string
  defaultAccountId: number | null
  bankAccNumber: string
  bankName: string
  checkManualSequencing: boolean
  checkNextNumber: string
  inboundMethods: JournalMethodDraft[]
  outboundMethods: JournalMethodDraft[]
}

export const LIQUIDITY_JOURNAL_TYPES: readonly FinanceJournal['type'][] = ['bank', 'cash']
export const JOURNAL_TYPES: readonly FinanceJournal['type'][] = ['sale', 'purchase', 'bank', 'cash', 'general']
export const CHEQUE_NEXT_NUMBER = /^[0-9]{1,18}$/

const methodDrafts = (methods: FinanceJournal['inbound_payment_methods']): JournalMethodDraft[] =>
  methods.map(method => ({ code: method.code, name: method.name, paymentAccountId: method.payment_account?.id ?? null, paymentAccountName: method.payment_account?.name ?? null }))

export function journalDraft(journal?: FinanceJournal): JournalDraft {
  return {
    name: journal?.name ?? '',
    code: journal?.code ?? '',
    type: journal?.type ?? 'sale',
    currency: '',
    defaultAccountId: journal?.default_account?.id ?? null,
    bankAccNumber: journal?.bank_acc_number ?? '',
    bankName: journal?.bank_name ?? '',
    checkManualSequencing: journal?.check_manual_sequencing ?? false,
    checkNextNumber: journal?.check_next_number ?? '',
    inboundMethods: methodDrafts(journal?.inbound_payment_methods ?? []),
    outboundMethods: methodDrafts(journal?.outbound_payment_methods ?? []),
  }
}

export interface JournalErrors { bankAccNumber?: 'required'; checkNextNumber?: 'format' }

/** The bank and cheque answers the form refuses before sending: a bank name needs an account number, and the next cheque number has range rules. */
export function journalErrors(draft: JournalDraft): JournalErrors {
  if (draft.type !== 'bank') return {}
  const number = trim(draft.checkNextNumber)
  return {
    ...(!trim(draft.bankAccNumber) && trim(draft.bankName) ? { bankAccNumber: 'required' as const } : {}),
    ...(number && !(CHEQUE_NEXT_NUMBER.test(number) && Number(number) >= 1 && Number(number) <= 2147483647) ? { checkNextNumber: 'format' as const } : {}),
  }
}

export const journalValid = (draft: JournalDraft) =>
  trim(draft.name) !== '' && trim(draft.code) !== '' && (!LIQUIDITY_JOURNAL_TYPES.includes(draft.type) || draft.defaultAccountId !== null)
  && Object.keys(journalErrors(draft)).length === 0

/** The bank fields of a new journal: the account number and name, and the check sequencing when the cheques section is open. */
function journalBankCreate(draft: JournalDraft): Pick<FinanceJournalCreate, 'bank_acc_number' | 'bank_name' | 'check_manual_sequencing' | 'check_next_number'> {
  if (draft.type !== 'bank') return {}
  const number = trim(draft.bankAccNumber)
  const name = trim(draft.bankName)
  const nextNumber = trim(draft.checkNextNumber)
  return {
    ...(number ? { bank_acc_number: number } : {}),
    ...(name ? { bank_name: name } : {}),
    ...(draft.checkManualSequencing ? { check_manual_sequencing: true } : {}),
    ...(nextNumber ? { check_next_number: nextNumber } : {}),
  }
}

export function journalCreate(draft: JournalDraft): FinanceJournalCreate {
  return {
    name: trim(draft.name), code: trim(draft.code), type: draft.type,
    ...(trim(draft.currency) ? { currency: trim(draft.currency).toUpperCase() } : {}),
    ...(draft.defaultAccountId !== null ? { default_account_id: draft.defaultAccountId } : {}),
    ...journalBankCreate(draft),
  }
}

/** The payment methods whose account changed, as the full list of that direction (the server updates each named method line). */
function journalMethodPatch(draft: readonly JournalMethodDraft[], current: FinanceJournal['inbound_payment_methods']): FinanceJournalPatch['inbound_payment_methods'] {
  if (!draft.some((method, index) => method.paymentAccountId !== (current[index]?.payment_account?.id ?? null))) return undefined
  return draft.map(method => ({ code: method.code, payment_account_id: method.paymentAccountId }))
}

export function journalPatch(journal: FinanceJournal, draft: JournalDraft): FinanceJournalPatch | null {
  const bank = journal.type === 'bank'
  const number = trim(draft.bankAccNumber)
  const name = trim(draft.bankName)
  const nextNumber = trim(draft.checkNextNumber)
  const inbound = bank ? journalMethodPatch(draft.inboundMethods, journal.inbound_payment_methods) : undefined
  const outbound = bank ? journalMethodPatch(draft.outboundMethods, journal.outbound_payment_methods) : undefined
  return changes<FinanceJournalPatch>({
    ...(trim(draft.name) !== journal.name ? { name: trim(draft.name) } : {}),
    ...(trim(draft.code) !== journal.code ? { code: trim(draft.code) } : {}),
    ...(draft.defaultAccountId !== null && draft.defaultAccountId !== journal.default_account?.id ? { default_account_id: draft.defaultAccountId } : {}),
    ...(bank && number !== (journal.bank_acc_number ?? '') ? { bank_acc_number: number || null } : {}),
    ...(bank && name !== (journal.bank_name ?? '') ? { bank_name: name || null } : {}),
    ...(bank && draft.checkManualSequencing !== (journal.check_manual_sequencing ?? false) ? { check_manual_sequencing: draft.checkManualSequencing } : {}),
    ...(bank && nextNumber && nextNumber !== (journal.check_next_number ?? '') ? { check_next_number: nextNumber } : {}),
    ...(inbound ? { inbound_payment_methods: inbound } : {}),
    ...(outbound ? { outbound_payment_methods: outbound } : {}),
  })
}

export interface TaxDraft { name: string; use: FinanceTax['type_tax_use']; amountType: FinanceTax['amount_type']; amount: number | null; priceInclude: boolean; taxAccountId: number | null }

export function taxDraft(tax?: FinanceTax): TaxDraft {
  return { name: tax?.name ?? '', use: tax?.type_tax_use ?? 'sale', amountType: tax?.amount_type ?? 'percent', amount: tax?.amount ?? null, priceInclude: tax?.price_include ?? false, taxAccountId: tax?.tax_account?.id ?? null }
}
export const taxValid = (draft: TaxDraft) => trim(draft.name) !== '' && draft.amount !== null && draft.amount >= 0 && draft.taxAccountId !== null
/**
 * Whether the accountant may set the price mode: only a purchase tax carries its own answer. A sale tax follows the
 * establishment's one tax choice, so it neither offers nor sends `price_include` (the server refuses it).
 */
export const priceIncludeEditable = (tax: FinanceTax | undefined, draft: Pick<TaxDraft, 'use'>): boolean =>
  tax ? tax.price_include_editable : draft.use === 'purchase'
/** A new purchase tax is added to the price unless the accountant says otherwise; a sale tax never carries the field. */
export function taxCreate(draft: TaxDraft): FinanceTaxCreate {
  return {
    name: trim(draft.name), type_tax_use: draft.use, amount_type: draft.amountType === 'fixed' ? 'fixed' : 'percent', amount: draft.amount ?? 0,
    ...(draft.use === 'purchase' ? { price_include: draft.priceInclude } : {}),
    tax_account_id: draft.taxAccountId ?? 0,
  }
}
/** A tax that journal items use can only be renamed: the server refuses the rest, so it is not even sent. */
export function taxPatch(tax: FinanceTax, draft: TaxDraft): FinanceTaxPatch | null {
  return changes<FinanceTaxPatch>({
    ...(trim(draft.name) !== tax.name ? { name: trim(draft.name) } : {}),
    ...(!tax.used && draft.amount !== null && draft.amount !== tax.amount ? { amount: draft.amount } : {}),
    ...(!tax.used && tax.type_tax_use === 'purchase' && tax.price_include_editable && draft.priceInclude !== tax.price_include ? { price_include: draft.priceInclude } : {}),
    ...(!tax.used && draft.taxAccountId !== null && draft.taxAccountId !== tax.tax_account?.id ? { tax_account_id: draft.taxAccountId } : {}),
  })
}

// The three delays the API accepts; a term made elsewhere with the fourth (day of the next month) is not edited here.
export type TermDelay = 'days_after' | 'days_after_end_of_month' | 'days_after_end_of_next_month'
export type TermLineDraft = { value: 'percent' | 'fixed'; amount: number | null; days: number; delay: TermDelay }
export interface TermDraft { name: string; note: string; lines: TermLineDraft[] }

export const newTermLine = (): TermLineDraft => ({ value: 'percent', amount: null, days: 0, delay: 'days_after' })

export function termDraft(term?: FinancePaymentTerm): TermDraft {
  return {
    name: term?.name ?? '', note: '',
    lines: term ? term.lines.map(line => ({ value: line.value, amount: line.value_amount, days: line.nb_days, delay: line.delay_type === 'days_end_of_month_on_the' ? 'days_after' : line.delay_type })) : [{ ...newTermLine(), amount: 100 }],
  }
}
export const percentTotal = (draft: TermDraft) => Math.round(draft.lines.filter(line => line.value === 'percent').reduce((sum, line) => sum + (line.amount ?? 0), 0) * 100) / 100
export const termValid = (draft: TermDraft) =>
  trim(draft.name) !== '' && draft.lines.length > 0 && draft.lines.every(line => line.amount !== null && line.amount > 0 && Number.isInteger(line.days) && line.days >= 0) && percentTotal(draft) === 100
const termLines = (draft: TermDraft) => draft.lines.map(line => ({ value: line.value, value_amount: line.amount ?? 0, nb_days: line.days, delay_type: line.delay }))
export function termCreate(draft: TermDraft): FinancePaymentTermCreate {
  return { name: trim(draft.name), ...(trim(draft.note) ? { note: trim(draft.note) } : {}), lines: termLines(draft) }
}
export function termPatch(term: FinancePaymentTerm, draft: TermDraft): FinancePaymentTermPatch | null {
  const lines = termLines(draft)
  const sameLines = JSON.stringify(lines) === JSON.stringify(term.lines.map(line => ({ value: line.value, value_amount: line.value_amount, nb_days: line.nb_days, delay_type: line.delay_type })))
  return changes<FinancePaymentTermPatch>({
    ...(trim(draft.name) !== term.name ? { name: trim(draft.name) } : {}),
    ...(trim(draft.note) ? { note: trim(draft.note) } : {}),
    ...(sameLines ? {} : { lines }),
  })
}

export interface AssetProfileDraft {
  name: string
  method: 'linear' | 'degressive'
  methodTime: FinanceAssetProfile['method_time']
  methodNumber: number | null
  methodPeriod: FinanceAssetProfile['method_period']
  prorata: boolean
  assetAccountId: number | null
  depreciationAccountId: number | null
  expenseAccountId: number | null
  journalId: number | null
  plusAccountId: number | null
  minAccountId: number | null
}

export function assetProfileDraft(profile?: FinanceAssetProfile): AssetProfileDraft {
  return {
    name: profile?.name ?? '',
    method: profile?.method === 'degressive' ? 'degressive' : 'linear',
    methodTime: profile?.method_time ?? 'year',
    methodNumber: profile?.method_number ?? 5,
    methodPeriod: profile?.method_period ?? 'year',
    prorata: profile?.prorata ?? true,
    assetAccountId: profile?.asset_account.id ?? null,
    depreciationAccountId: profile?.depreciation_account.id ?? null,
    expenseAccountId: profile?.expense_account.id ?? null,
    journalId: profile?.journal.id ?? null,
    plusAccountId: profile?.plus_value_account?.id ?? null,
    minAccountId: profile?.min_value_account?.id ?? null,
  }
}
export const assetProfileValid = (draft: AssetProfileDraft) =>
  trim(draft.name) !== '' && draft.assetAccountId !== null && draft.depreciationAccountId !== null && draft.expenseAccountId !== null
  && draft.journalId !== null && draft.methodNumber !== null && Number.isInteger(draft.methodNumber) && draft.methodNumber >= 1 && draft.methodNumber <= 1200
export function assetProfileCreate(draft: AssetProfileDraft): FinanceAssetProfileCreate {
  return {
    name: trim(draft.name), asset_account_id: draft.assetAccountId!, depreciation_account_id: draft.depreciationAccountId!, expense_account_id: draft.expenseAccountId!,
    journal_id: draft.journalId!, method: draft.method, method_time: draft.methodTime, method_number: draft.methodNumber!, method_period: draft.methodPeriod, prorata: draft.prorata,
    ...(draft.plusAccountId !== null ? { plus_value_account_id: draft.plusAccountId } : {}),
    ...(draft.minAccountId !== null ? { min_value_account_id: draft.minAccountId } : {}),
  }
}
/** Only what changed is sent: once an asset uses the profile the server fixes its accounts, journal and method, and refuses a change to them. */
export function assetProfilePatch(profile: FinanceAssetProfile, draft: AssetProfileDraft): FinanceAssetProfilePatch | null {
  return changes<FinanceAssetProfilePatch>({
    ...(trim(draft.name) !== profile.name ? { name: trim(draft.name) } : {}),
    ...(draft.assetAccountId !== profile.asset_account.id ? { asset_account_id: draft.assetAccountId! } : {}),
    ...(draft.depreciationAccountId !== profile.depreciation_account.id ? { depreciation_account_id: draft.depreciationAccountId! } : {}),
    ...(draft.expenseAccountId !== profile.expense_account.id ? { expense_account_id: draft.expenseAccountId! } : {}),
    ...(draft.journalId !== profile.journal.id ? { journal_id: draft.journalId! } : {}),
    ...(draft.method !== profile.method ? { method: draft.method } : {}),
    ...(draft.methodTime !== profile.method_time ? { method_time: draft.methodTime } : {}),
    ...(draft.methodNumber !== profile.method_number ? { method_number: draft.methodNumber! } : {}),
    ...(draft.methodPeriod !== profile.method_period ? { method_period: draft.methodPeriod } : {}),
    ...(draft.prorata !== profile.prorata ? { prorata: draft.prorata } : {}),
    ...(draft.plusAccountId !== (profile.plus_value_account?.id ?? null) ? { plus_value_account_id: draft.plusAccountId } : {}),
    ...(draft.minAccountId !== (profile.min_value_account?.id ?? null) ? { min_value_account_id: draft.minAccountId } : {}),
  })
}

/** The refusals an archive or setup-record save can get that this app words itself; any other code shows the server's own text. */
const ARCHIVE_ERROR_KEYS: Readonly<Record<string, string>> = {
  account_balance: 'financeRecords.errors.account_balance',
  account_journal: 'financeRecords.errors.account_journal',
  account_tax: 'financeRecords.errors.account_tax',
  account_bank_rule: 'financeRecords.errors.account_bank_rule',
  account_asset_profile: 'financeRecords.errors.account_asset_profile',
  account_recurring: 'financeRecords.errors.account_recurring',
  account_company: 'financeRecords.errors.account_company',
  account_partner: 'financeRecords.errors.account_partner',
  account_product: 'financeRecords.errors.account_product',
  account_payroll: 'financeRecords.errors.account_payroll',
  account_expenses: 'financeRecords.errors.account_expenses',
  account_inventory: 'financeRecords.errors.account_inventory',
  account_archived: 'financeRecords.errors.account_archived',
  journal_has_drafts: 'financeRecords.errors.journal_has_drafts',
  protected_position: 'financeRecords.errors.protected_position',
  withholding_in_use: 'financeRecords.errors.withholding_in_use',
  shared_tax_mapping: 'financeRecords.errors.shared_tax_mapping',
  position_in_use: 'financeRecords.errors.position_in_use',
  invalid_tax_mapping: 'financeRecords.errors.invalid_tax_mapping',
  tax_setup_missing: 'financeRecords.errors.tax_setup_missing',
  conflict: 'financeRecords.errors.conflict',
  cheques_unsettled: 'financeRecords.errors.cheques_unsettled',
}

/** The locale key of a refused setup-record operation (by `details.reason` first, then `code`), or null otherwise. */
export function archiveErrorKey(error: unknown): string | null {
  if (!error || typeof error !== 'object') return null
  const details = 'details' in error && error.details && typeof error.details === 'object'
    ? (error.details as Record<string, unknown>)
    : undefined
  const reason = typeof details?.reason === 'string' ? details.reason : undefined
  if (reason && Object.hasOwn(ARCHIVE_ERROR_KEYS, reason)) return ARCHIVE_ERROR_KEYS[reason]!
  const code = 'code' in error ? (error as { code: unknown }).code : undefined
  return typeof code === 'string' && Object.hasOwn(ARCHIVE_ERROR_KEYS, code) ? ARCHIVE_ERROR_KEYS[code]! : null
}

/** The journal form fields a refused save can name: the server's `field` of its code, and of a bank journal's bank account, currency and payment methods. */
export type JournalRefusalField = 'code' | 'bankAccNumber' | 'currency' | 'inbound' | 'outbound'
const JOURNAL_REFUSAL_FIELDS: Readonly<Record<string, JournalRefusalField>> = {
  code: 'code',
  bank_acc_number: 'bankAccNumber',
  currency: 'currency',
  inbound_payment_methods: 'inbound',
  outbound_payment_methods: 'outbound',
}
const JOURNAL_REFUSAL_KEYS: Readonly<Record<string, Readonly<Partial<Record<JournalRefusalField, string>>>>> = {
  journal_code_taken: { code: 'codeTaken' },
  journal_code_in_use: { code: 'codeInUse' },
  cheques_unsettled: {
    bankAccNumber: 'bankAccountUnsettled', currency: 'currencyUnsettled', inbound: 'methodUnsettled', outbound: 'methodUnsettled',
  },
  invalid: {
    bankAccNumber: 'bankAccountInvalid', currency: 'currencyInvalid', inbound: 'methodInvalid', outbound: 'methodInvalid',
  },
}

/** The field of the journal form a refused save is about and the locale key that words it (with the free code the server offers in place of a taken one), or null for any other refusal. */
export function journalFieldRefusal(error: unknown): { field: JournalRefusalField; key: string; params?: { code: string } } | null {
  if (!error || typeof error !== 'object' || !('status' in error) || error.status !== 422) return null
  const { code, field, details } = error as { code?: unknown; field?: unknown; details?: { free_code?: unknown } | null }
  if (typeof code !== 'string' || typeof field !== 'string' || !Object.hasOwn(JOURNAL_REFUSAL_KEYS, code) || !Object.hasOwn(JOURNAL_REFUSAL_FIELDS, field)) return null
  const target = JOURNAL_REFUSAL_FIELDS[field]!
  const name = JOURNAL_REFUSAL_KEYS[code]![target]
  if (!name) return null
  const freeCode = details?.free_code
  return { field: target, key: `financeRecords.journals.form.errors.${name}`, params: typeof freeCode === 'string' ? { code: freeCode } : undefined }
}

/** The accounts a payment method of a journal may name, as the server enforces them: a current asset or liability that allows reconciliation, or the journal's own default account. */
export function journalMethodAccountAllowed(journal: FinanceJournal | undefined): (account: FinanceAccount) => boolean {
  return account => account.id === journal?.default_account?.id
    || (account.reconcile && (account.account_type === 'asset_current' || account.account_type === 'liability_current'))
}
