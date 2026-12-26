import type { FinanceAssetProfile, FinanceAccount, FinanceJournal, FinancePaymentTerm, FinanceTax } from '@liwan/contracts'
import {
  FinanceAccountCreateSchema,
  FinanceAssetProfileCreateSchema,
  FinanceJournalCreateSchema,
  FinancePaymentTermCreateSchema,
  FinanceTaxCreateSchema,
} from '@liwan/contracts'
import { describe, expect, it } from 'vitest'
import {
  accountCreate, accountDraft, accountPatch, accountValid,
  assetProfileCreate, assetProfileDraft, assetProfilePatch, assetProfileValid,
  journalCreate, journalDraft, journalErrors, journalFieldRefusal, journalMethodAccountAllowed, journalPatch, journalValid,
  newTermLine, percentTotal, priceIncludeEditable, taxCreate, taxDraft, taxPatch, taxValid,
  termCreate, termDraft, termPatch, termValid,
} from '../recordForms'

const ACCOUNT: FinanceAccount = { id: 1, code: '600100', name: 'Rent', account_type: 'expense', reconcile: false, currency: null, active: true }
const JOURNAL: FinanceJournal = {
  id: 2, name: 'Sales', code: 'SLS', type: 'sale', currency: 'SAR', default_account: null, active: true,
  bank_acc_number: null, bank_name: null, check_manual_sequencing: null, check_next_number: null,
  inbound_payment_methods: [], outbound_payment_methods: [],
}
const TAX: FinanceTax = { id: 3, name: 'VAT 15%', type_tax_use: 'sale', amount_type: 'percent', amount: 15, price_include: true, price_include_editable: false, tax_account: { id: 7, name: 'VAT payable' }, active: true, used: false }
const PURCHASE_TAX: FinanceTax = { ...TAX, id: 8, name: 'VAT purchase 15%', type_tax_use: 'purchase', price_include: false, price_include_editable: true }
const TERM: FinancePaymentTerm = { id: 4, name: 'Net 30', shared: false, active: true, lines: [{ value: 'percent', value_amount: 100, nb_days: 30, delay_type: 'days_after' }] }

describe('the account form', () => {
  it('sends a valid body for a new account and only the changes of an edit', () => {
    const draft = { ...accountDraft(), code: ' 600200 ', name: ' Utilities ', currency: 'sar' }
    expect(accountValid(draft)).toBe(true)
    expect(FinanceAccountCreateSchema.parse(accountCreate(draft))).toEqual({ code: '600200', name: 'Utilities', account_type: 'expense', reconcile: false, currency: 'SAR' })
    expect(accountPatch(ACCOUNT, accountDraft(ACCOUNT))).toBeNull()
    expect(accountPatch(ACCOUNT, { ...accountDraft(ACCOUNT), name: 'Office rent', reconcile: true })).toEqual({ name: 'Office rent', reconcile: true })
    expect(accountPatch(ACCOUNT, { ...accountDraft(ACCOUNT), currency: 'usd' })).toEqual({ currency: 'USD' })
  })

  it('is not valid without a code and a name', () => {
    expect(accountValid(accountDraft())).toBe(false)
    expect(accountValid({ ...accountDraft(), code: '1', name: '  ' })).toBe(false)
  })
})

describe('the journal form', () => {
  it('needs the account of a bank or cash journal and sends it', () => {
    expect(journalValid({ ...journalDraft(), name: 'Main bank', code: 'BNK', type: 'bank' })).toBe(false)
    const draft = { ...journalDraft(), name: 'Main bank', code: 'BNK', type: 'bank' as const, defaultAccountId: 9 }
    expect(journalValid(draft)).toBe(true)
    expect(FinanceJournalCreateSchema.parse(journalCreate(draft))).toMatchObject({ type: 'bank', default_account_id: 9 })
    expect(journalValid({ ...journalDraft(), name: 'Sales 2', code: 'S2' })).toBe(true)
  })

  it('never sends the type of an edited journal', () => {
    expect(journalPatch(JOURNAL, journalDraft(JOURNAL))).toBeNull()
    expect(journalPatch(JOURNAL, { ...journalDraft(JOURNAL), name: 'Branch sales', type: 'purchase' })).toEqual({ name: 'Branch sales' })
  })
})

describe('the journal bank and cheque fields', () => {
  const BANK_JOURNAL: FinanceJournal = {
    id: 6, name: 'Cheques', code: 'CHK', type: 'bank', currency: 'SAR', default_account: { id: 9, name: 'Bank' }, active: true,
    bank_acc_number: 'SA0380000000608010167519', bank_name: 'Al Rajhi', check_manual_sequencing: true, check_next_number: '1001',
    inbound_payment_methods: [{ id: 10, code: 'manual', name: 'Manual', payment_account: { id: 21, name: 'Checks in hand' } }],
    outbound_payment_methods: [{ id: 11, code: 'check_printing', name: 'Check', payment_account: null }],
  }

  it('reads the bank configuration, payment methods and check sequencing into the draft', () => {
    const draft = journalDraft(BANK_JOURNAL)
    expect(draft).toMatchObject({ bankAccNumber: 'SA0380000000608010167519', bankName: 'Al Rajhi', checkManualSequencing: true, checkNextNumber: '1001' })
    expect(draft.inboundMethods).toEqual([{ code: 'manual', name: 'Manual', paymentAccountId: 21, paymentAccountName: 'Checks in hand' }])
    expect(draft.outboundMethods).toEqual([{ code: 'check_printing', name: 'Check', paymentAccountId: null, paymentAccountName: null }])
  })

  it('sends only the changed bank, method and check fields on edit', () => {
    const base = journalDraft(BANK_JOURNAL)
    expect(journalPatch(BANK_JOURNAL, base)).toBeNull()
    expect(journalPatch(BANK_JOURNAL, { ...base, bankName: 'Al Ahli', bankAccNumber: ' SA44 ' })).toEqual({ bank_acc_number: 'SA44', bank_name: 'Al Ahli' })
    expect(journalPatch(BANK_JOURNAL, { ...base, checkManualSequencing: false, checkNextNumber: '2000' })).toEqual({ check_manual_sequencing: false, check_next_number: '2000' })
    expect(journalPatch(BANK_JOURNAL, { ...base, inboundMethods: [{ ...base.inboundMethods[0]!, paymentAccountId: 22 }] })).toEqual({ inbound_payment_methods: [{ code: 'manual', payment_account_id: 22 }] })
    expect(journalPatch(BANK_JOURNAL, { ...base, outboundMethods: [{ ...base.outboundMethods[0]!, paymentAccountId: 23 }] })).toEqual({ outbound_payment_methods: [{ code: 'check_printing', payment_account_id: 23 }] })
    expect(journalPatch(BANK_JOURNAL, { ...base, bankAccNumber: '', bankName: '', checkNextNumber: '' })).toEqual({ bank_acc_number: null, bank_name: null })
  })

  it('sets the bank fields of a new bank journal and nothing on a sale journal', () => {
    const draft = { ...journalDraft(), name: 'Bank', code: 'BNK', type: 'bank' as const, defaultAccountId: 9, bankAccNumber: 'SA11', bankName: 'Bank', checkManualSequencing: true, checkNextNumber: '1000' }
    expect(journalValid(draft)).toBe(true)
    expect(FinanceJournalCreateSchema.parse(journalCreate(draft))).toMatchObject({ type: 'bank', default_account_id: 9, bank_acc_number: 'SA11', bank_name: 'Bank', check_manual_sequencing: true, check_next_number: '1000' })
    const sale = { ...journalDraft(), name: 'Sales', code: 'SLS', type: 'sale' as const, bankAccNumber: 'SA11', bankName: 'Bank', checkManualSequencing: true }
    expect(journalValid(sale)).toBe(true)
    expect(FinanceJournalCreateSchema.parse(journalCreate(sale))).not.toHaveProperty('bank_acc_number')
    expect(journalCreate(sale)).not.toHaveProperty('check_manual_sequencing')
  })

  it('refuses a bank name without an account number and an invalid next cheque number', () => {
    const draft = { ...journalDraft(), name: 'Bank', code: 'BNK', type: 'bank' as const, defaultAccountId: 9 }
    expect(journalErrors({ ...draft, bankName: 'Bank' }).bankAccNumber).toBe('required')
    expect(journalValid({ ...draft, bankName: 'Bank' })).toBe(false)
    for (const invalid of ['12a', '0', '2147483648']) expect(journalErrors({ ...draft, checkNextNumber: invalid }).checkNextNumber, invalid).toBe('format')
    expect(journalValid({ ...draft, checkNextNumber: '2147483647' })).toBe(true)
  })
})

describe('the tax form', () => {
  it('needs the tax account and a rate', () => {
    expect(taxValid({ ...taxDraft(), name: 'VAT 5%', amount: 5 })).toBe(false)
    const draft = { ...taxDraft(), name: 'VAT 5%', amount: 5, taxAccountId: 7 }
    expect(taxValid(draft)).toBe(true)
    expect(FinanceTaxCreateSchema.parse(taxCreate(draft))).toMatchObject({ type_tax_use: 'sale', amount: 5, tax_account_id: 7 })
  })

  it('never sends price_include on a sale tax, on create or on edit', () => {
    const draft = { ...taxDraft(), name: 'VAT 5%', amount: 5, taxAccountId: 7, priceInclude: true }
    expect(taxCreate(draft)).not.toHaveProperty('price_include')
    expect(FinanceTaxCreateSchema.safeParse(taxCreate(draft)).success).toBe(true)
    // Even a server answer that wrongly marked a sale tax editable never makes the form send the field.
    const sale = { ...TAX, price_include_editable: true }
    expect(taxPatch(sale, { ...taxDraft(sale), priceInclude: !sale.price_include })).toBeNull()
    expect(taxPatch(TAX, { ...taxDraft(TAX), name: 'VAT standard' })).toEqual({ name: 'VAT standard' })
  })

  it('offers the price mode to a purchase tax only, and sends it there', () => {
    expect(priceIncludeEditable(undefined, { use: 'sale' })).toBe(false)
    expect(priceIncludeEditable(undefined, { use: 'purchase' })).toBe(true)
    expect(priceIncludeEditable(TAX, { use: 'sale' })).toBe(false)
    expect(priceIncludeEditable(PURCHASE_TAX, { use: 'purchase' })).toBe(true)
    const draft = { ...taxDraft(), name: 'VAT purchase 5%', use: 'purchase' as const, amount: 5, taxAccountId: 7, priceInclude: true }
    expect(FinanceTaxCreateSchema.parse(taxCreate(draft))).toMatchObject({ type_tax_use: 'purchase', price_include: true })
    expect(taxPatch(PURCHASE_TAX, { ...taxDraft(PURCHASE_TAX), priceInclude: true })).toEqual({ price_include: true })
  })

  it('lets a used tax change only its name', () => {
    const used = { ...PURCHASE_TAX, used: true }
    const draft = { ...taxDraft(used), name: 'VAT standard', amount: 5, priceInclude: true, taxAccountId: 8 }
    expect(taxPatch(used, draft)).toEqual({ name: 'VAT standard' })
    expect(taxPatch(PURCHASE_TAX, draft)).toEqual({ name: 'VAT standard', amount: 5, price_include: true, tax_account_id: 8 })
    expect(taxPatch(PURCHASE_TAX, taxDraft(PURCHASE_TAX))).toBeNull()
  })
  it('handles division taxes read-only on draft without sending division on create', () => {
    const divisionTax: FinanceTax = { ...PURCHASE_TAX, id: 12, name: 'Customs VAT 100%', amount_type: 'division', amount: 100, price_include: true }
    const draft = taxDraft(divisionTax)
    expect(draft.amountType).toBe('division')
    expect(FinanceTaxCreateSchema.parse(taxCreate(draft)).amount_type).toBe('percent')
    expect(taxPatch(divisionTax, { ...draft, name: 'Customs VAT' })).toEqual({ name: 'Customs VAT' })
  })
})

describe('the payment term form', () => {
  it('starts with one full installment and adds up the percent ones', () => {
    const draft = termDraft()
    expect(percentTotal(draft)).toBe(100)
    draft.lines.push({ ...newTermLine(), amount: 50 })
    expect(percentTotal(draft)).toBe(150)
    expect(termValid({ ...draft, name: 'x' })).toBe(false)
  })

  it('is valid at exactly 100 percent and sends the installments', () => {
    const draft = { ...termDraft(), name: '50/50', lines: [{ ...newTermLine(), amount: 50 }, { ...newTermLine(), amount: 50, days: 30 }] }
    expect(termValid(draft)).toBe(true)
    expect(FinancePaymentTermCreateSchema.parse(termCreate(draft)).lines.map(line => line.nb_days)).toEqual([0, 30])
    expect(termValid({ ...draft, lines: [{ ...newTermLine(), amount: null }] })).toBe(false)
    expect(termValid({ ...draft, name: ' ' })).toBe(false)
  })

  it('sends the lines of an edit only when they changed', () => {
    expect(termPatch(TERM, termDraft(TERM))).toBeNull()
    expect(termPatch(TERM, { ...termDraft(TERM), name: 'Net 45' })).toEqual({ name: 'Net 45' })
    const longer = termDraft(TERM)
    longer.lines[0]!.days = 60
    expect(termPatch(TERM, longer)).toEqual({ lines: [{ value: 'percent', value_amount: 100, nb_days: 60, delay_type: 'days_after' }] })
  })
})

describe('asset profile drafts', () => {
  const profile = {
    id: 3, name: 'Vehicles', method: 'linear', method_time: 'year', method_number: 5, method_period: 'year', prorata: false,
    asset_account: { id: 1, name: 'Vehicles' }, depreciation_account: { id: 2, name: 'Accumulated' }, expense_account: { id: 4, name: 'Expense' },
    journal: { id: 7, name: 'Misc' }, plus_value_account: null, min_value_account: null, active: true,
  } as FinanceAssetProfile

  it('needs a name, the three accounts, a journal and a whole duration', () => {
    expect(assetProfileValid(assetProfileDraft())).toBe(false)
    expect(assetProfileValid(assetProfileDraft(profile))).toBe(true)
    expect(assetProfileValid({ ...assetProfileDraft(profile), methodNumber: 0 })).toBe(false)
    expect(assetProfileValid({ ...assetProfileDraft(profile), methodNumber: 2.5 })).toBe(false)
  })

  it('starts a new profile prorated and keeps what an existing one says', () => {
    expect(assetProfileDraft().prorata).toBe(true)
    expect(assetProfileDraft(profile).prorata).toBe(false)
  })

  it('builds a body the contract accepts and sends only the changes on edit', () => {
    expect(FinanceAssetProfileCreateSchema.parse(assetProfileCreate(assetProfileDraft(profile)))).toMatchObject({ name: 'Vehicles', journal_id: 7, method_number: 5 })
    expect(assetProfilePatch(profile, assetProfileDraft(profile))).toBeNull()
    expect(assetProfilePatch(profile, { ...assetProfileDraft(profile), name: ' Cars ', minAccountId: 9 })).toEqual({ name: 'Cars', min_value_account_id: 9 })
    expect(assetProfilePatch({ ...profile, min_value_account: { id: 9, name: 'Loss' } }, { ...assetProfileDraft(profile), minAccountId: null })).toEqual({ min_value_account_id: null })
  })
})

describe('archive refusals', () => {
  it('words known codes and details.reason values and leaves unknown ones to the server text', async () => {
    const { archiveErrorKey } = await import('../recordForms')
    expect(archiveErrorKey({ code: 'journal_has_drafts' })).toBe('financeRecords.errors.journal_has_drafts')
    expect(archiveErrorKey({ code: 'invalid', details: { reason: 'protected_position' } })).toBe('financeRecords.errors.protected_position')
    expect(archiveErrorKey({ code: 'invalid', details: { reason: 'shared_tax_mapping' } })).toBe('financeRecords.errors.shared_tax_mapping')
    expect(archiveErrorKey({ code: 'invalid', details: { reason: 'position_in_use' } })).toBe('financeRecords.errors.position_in_use')
    expect(archiveErrorKey({ code: 'invalid', details: { reason: 'invalid_tax_mapping' } })).toBe('financeRecords.errors.invalid_tax_mapping')
    expect(archiveErrorKey({ code: 'account_in_use', details: { reason: 'account_payroll' } })).toBe('financeRecords.errors.account_payroll')
    expect(archiveErrorKey({ code: 'account_in_use' })).toBeNull()
    expect(archiveErrorKey({ status: 422, code: 'account_archived' })).toBe('financeRecords.errors.account_archived')
    expect(archiveErrorKey({ code: 'conflict' })).toBe('financeRecords.errors.conflict')
    expect(archiveErrorKey({ status: 422, code: 'cheques_unsettled' })).toBe('financeRecords.errors.cheques_unsettled')
    expect(archiveErrorKey({ code: 'invalid' })).toBeNull()
    expect(archiveErrorKey(new Error('offline'))).toBeNull()
  })
})

describe('the refusals of a journal save', () => {
  const refused = (code: string, field: string | undefined, status = 422) => ({ status, code, field })
  const key = (name: string) => `financeRecords.journals.form.errors.${name}`

  it('words an unsettled-cheques refusal on the field it names', () => {
    expect(journalFieldRefusal(refused('cheques_unsettled', 'bank_acc_number'))).toEqual({ field: 'bankAccNumber', key: key('bankAccountUnsettled') })
    expect(journalFieldRefusal(refused('cheques_unsettled', 'currency'))).toEqual({ field: 'currency', key: key('currencyUnsettled') })
    expect(journalFieldRefusal(refused('cheques_unsettled', 'inbound_payment_methods'))).toEqual({ field: 'inbound', key: key('methodUnsettled') })
    expect(journalFieldRefusal(refused('cheques_unsettled', 'outbound_payment_methods'))).toEqual({ field: 'outbound', key: key('methodUnsettled') })
  })

  it('words an invalid refusal by its field and leaves the other fields to the server text', () => {
    expect(journalFieldRefusal(refused('invalid', 'inbound_payment_methods'))).toEqual({ field: 'inbound', key: key('methodInvalid') })
    expect(journalFieldRefusal(refused('invalid', 'outbound_payment_methods'))).toEqual({ field: 'outbound', key: key('methodInvalid') })
    expect(journalFieldRefusal(refused('invalid', 'bank_acc_number'))).toEqual({ field: 'bankAccNumber', key: key('bankAccountInvalid') })
    expect(journalFieldRefusal(refused('invalid', 'currency'))).toEqual({ field: 'currency', key: key('currencyInvalid') })
    expect(journalFieldRefusal(refused('invalid', 'code'))).toBeNull()
    expect(journalFieldRefusal(refused('invalid', undefined))).toBeNull()
  })

  it('words a refused code on the code field, with the free code the server offers', () => {
    expect(journalFieldRefusal({ ...refused('journal_code_taken', 'code'), details: { free_code: 'INV3' } }))
      .toEqual({ field: 'code', key: key('codeTaken'), params: { code: 'INV3' } })
    expect(journalFieldRefusal(refused('journal_code_in_use', 'code'))).toEqual({ field: 'code', key: key('codeInUse') })
    expect(journalFieldRefusal(refused('journal_code_in_use', 'currency'))).toBeNull()
  })

  it('ignores a refusal that is not a 422 of these codes', () => {
    expect(journalFieldRefusal(refused('cheques_unsettled', 'currency', 0))).toBeNull()
    expect(journalFieldRefusal(refused('forbidden', 'currency', 403))).toBeNull()
    expect(journalFieldRefusal(new Error('offline'))).toBeNull()
    expect(journalFieldRefusal(null)).toBeNull()
  })

  it('offers a payment method only the accounts the server accepts', () => {
    const account = (id: number, account_type: FinanceAccount['account_type'], reconcile: boolean): FinanceAccount => ({ ...ACCOUNT, id, account_type, reconcile })
    const allowed = journalMethodAccountAllowed({ ...JOURNAL, default_account: { id: 9, name: 'Bank' } })
    expect(allowed(account(1, 'asset_current', true))).toBe(true)
    expect(allowed(account(2, 'liability_current', true))).toBe(true)
    expect(allowed(account(3, 'asset_current', false))).toBe(false)
    expect(allowed(account(4, 'asset_receivable', true))).toBe(false)
    expect(allowed(account(5, 'income', true))).toBe(false)
    expect(allowed(account(9, 'asset_cash', false))).toBe(true)
    expect(journalMethodAccountAllowed(undefined)(account(9, 'asset_cash', false))).toBe(false)
  })
})
