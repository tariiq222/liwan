import {
  FinanceCurrencyListSchema,
  FinanceCurrencyRateListSchema,
  FinanceSettingsSchema,
  FxRevaluationDetailSchema,
  FxRevaluationListSchema,
  FxRevaluationPreviewSchema,
  MeSchema,
} from '@liwan/contracts'
import type { PageHeaderTag } from '@liwan/ui/app/utils/pageHeaderTag'
import type { CurrencyRecordState } from '../../app/components/finance/currency/useCurrencyRecord'
import type { FxRevaluationRecordState } from '../../app/components/finance/currency/useFxRevaluationRecord'

// One set of typed contract fixtures for the currency, exchange-rate and FX revaluation stories, so every story renders
// the same record the screens show and a contract change fails the parse here.
const COMPANY = { id: 1, name: 'شركة المثال' }
const CAPABILITIES = [
  'finance.currency.read', 'finance.currency.manage', 'finance.entries.post', 'finance.entries.read',
  'finance.setup.read', 'finance.setup.manage', 'finance.accounts.read', 'finance.journals.read',
]

/** The signed-in finance manager the currency stories render for, with every capability the screens offer. */
export const currencyMe = MeSchema.parse({
  id: 7, name: 'سارة القحطاني', login: 'sara', email: 'sara@example.com', lang: 'ar_001', tz: 'Asia/Riyadh', role: 'admin', roles: [],
  access_policy_version: 1, company: COMPANY, companies: [COMPANY], home_company_id: COMPANY.id, is_root_company: true,
  capabilities: CAPABILITIES, home_capabilities: CAPABILITIES, modules: ['liwan_finance'],
  platform: {
    schema_version: 1, policy_revision: 1, is_demo: false, demo_expires_at: null, state: 'active', valid_until: null, read_only: false,
    readable_features: ['finance.enabled'], writable_features: ['finance.enabled'],
  },
})

export const currencies = FinanceCurrencyListSchema.parse({
  items: [
    { code: 'SAR', name: 'الريال السعودي', symbol: 'ر.س', active: true, is_company_currency: true, latest_rate: null },
    { code: 'USD', name: 'الدولار الأمريكي', symbol: '$', active: true, is_company_currency: false, latest_rate: { date: '2026-11-30', rate: 3.75 } },
    { code: 'EUR', name: 'اليورو', symbol: '€', active: false, is_company_currency: false, latest_rate: null },
  ],
  total: 3,
})
export const usdCurrency = currencies.items[1]!
export const sarCurrency = currencies.items[0]!

export const usdRates = FinanceCurrencyRateListSchema.parse({
  items: [
    { id: 12, date: '2026-11-30', rate: 3.75, company_id: COMPANY.id },
    { id: 11, date: '2026-10-31', rate: 3.76, company_id: COMPANY.id },
    { id: 9, date: '2026-09-30', rate: 3.74, company_id: null },
  ],
  total: 3,
})

const FX_DATE = '2026-11-30'
const REVERSAL_DATE = '2026-12-01'
const DIGEST = '70be474c82a06c216c1db34d038f4a81a01d9959d1e610cf9c100dc6df4b624e'
const USD_ACCOUNT = { id: 2, name: '102011 ذمم العملاء' }
const EUR_ACCOUNT = { id: 3, name: '211010 ذمم الموردين' }
const NOOR = { id: 5, name: 'شركة النور للتجارة' }
const SUPPLY = { id: 6, name: 'مورّد المعدات المتحدة' }
const USD_LINE = {
  currency: 'USD', account: USD_ACCOUNT, partner: NOOR, item_id: 441, date_maturity: '2026-12-15',
  residual_currency: 1000, residual_company: 3625, rate: 3.75, target: 125, previous: 0, adjustment: 125,
}
const EUR_LINE = {
  currency: 'EUR', account: EUR_ACCOUNT, partner: SUPPLY, item_id: 442, date_maturity: '2027-01-10',
  residual_currency: -500, residual_company: -2065, rate: 4.05, target: -40, previous: 0, adjustment: -40,
}
const TOTALS = { gain: 125, loss: 40, net: 85 }
const BY_CURRENCY = [
  { currency: 'USD', gain: 125, loss: 0, net: 125 },
  { currency: 'EUR', gain: 0, loss: 40, net: -40 },
]
const RATES = [
  { currency: 'USD', date: FX_DATE, rate: 3.75 },
  { currency: 'EUR', date: FX_DATE, rate: 4.05 },
]

export const fxPreview = FxRevaluationPreviewSchema.parse({
  date: FX_DATE, method: 'open_items', reversal: 'next_day', reversal_date: REVERSAL_DATE,
  rates: RATES, totals: TOTALS, by_currency: BY_CURRENCY,
  lines: { items: [USD_LINE, EUR_LINE], total: 2 }, basis_digest: DIGEST, blockers: [],
})

/** A preview the server refuses to post: a missing rate and incomplete exchange accounts. */
export const fxBlockedPreview = FxRevaluationPreviewSchema.parse({
  ...fxPreview,
  rates: [{ currency: 'USD', date: FX_DATE, rate: 3.75 }],
  by_currency: [{ currency: 'USD', gain: 125, loss: 0, net: 125 }],
  totals: { gain: 125, loss: 0, net: 125 },
  lines: { items: [USD_LINE], total: 1 },
  blockers: [
    { code: 'missing_exchange_rate', details: { currencies: ['EUR'] } },
    { code: 'exchange_config_missing', details: { field: 'income_currency_exchange_account_id' } },
  ],
})

export const fxRuns = FxRevaluationListSchema.parse({
  items: [
    { id: 3, date: FX_DATE, state: 'posted', method: 'open_items', reversal: 'next_day', gain: 125, loss: 40, stale: false, move_id: 193, reversal_move_id: 194 },
    { id: 2, date: '2026-10-31', state: 'cancelled', method: 'open_items', reversal: 'none', gain: 0, loss: 15, stale: false, move_id: 180, reversal_move_id: null },
  ],
  total: 2,
})

export const fxRun = FxRevaluationDetailSchema.parse({
  id: 3, date: FX_DATE, state: 'posted', method: 'open_items', reversal: 'next_day', gain: 125, loss: 40, stale: true,
  move_id: 193, reversal_move_id: 194, reversal_date: REVERSAL_DATE,
  lines: { items: [USD_LINE, EUR_LINE], total: 2 }, basis_digest: DIGEST, by_currency: BY_CURRENCY,
  can_cancel: true, revision: 2, cancel_reason: null, cancelled_by: null, cancel_move_ids: [], release_move_ids: [201],
})

export const fxCancelledRun = FxRevaluationDetailSchema.parse({
  ...fxRun,
  state: 'cancelled', stale: false, can_cancel: false, revision: 3,
  cancel_reason: 'سعر الصرف الصحيح 3.76', cancelled_by: { id: 7, name: 'سارة القحطاني' },
  cancel_move_ids: [205], release_move_ids: [],
})

export const fxSettings = FinanceSettingsSchema.parse({
  modules: { assets: true, budgets: true, analytic: true, multi_currency: true, recurring: false, cheques: false, approvals: false },
  cheques_postdated: 'off',
  payment_reminders_enabled: false,
  payment_reminder_offsets: [-3, 0, 7],
  statement_locked_lines: 'refuse_file',
  auto_match_scope: 'certain_only',
  locked_depreciation: 'carry_forward',
  locked_bill_date: 'first_open_period',
  recurring_on_lock: 'refuse_notify',
  scheduled_document_count: 0,
  fx_revaluation_method: 'open_items',
  fx_reversal: 'next_day',
  credit_limit_mode: 'off',
  credit_open_cheques: 'count',
  vendor_withholding: 'suggest',
  account_default_credit_limit: 0,
  payment_posting_mode: 'immediate',
  approved_invoice_max_age_days: null,
  policy: {
    customer_invoice: { segregation: 'off', approval: 'off', threshold: 0, process_id: null, invoice_date_on_post: 'keep' },
    vendor_bill: { segregation: 'off', approval: 'off', threshold: 0, process_id: null },
    payment: { segregation: 'off', approval: 'off', threshold: 0, process_id: null },
    entry: { segregation: 'off', approval: 'off', threshold: 0, process_id: null },
  },
  branch_policy: 'own',
  policy_source: COMPANY,
  policy_inherited: false,
  policy_read_only: false,
  effective_source_revision: 1,
  own_policy: null,
  pending_approval_count: 0,
  can_manage: true,
  revision: 2,
})

function currencyTags(active: boolean, companyCurrency: boolean): PageHeaderTag[] {
  return [
    { label: active ? 'مفعّلة' : 'غير مفعّلة', tone: active ? 'success' : 'neutral', testId: 'finance-currency-state' },
    ...(companyCurrency ? [{ label: 'عملة الشركة', kind: 'category' as const, icon: 'i-lucide-building-2', testId: 'finance-currency-company' }] : []),
  ]
}

/** The record state the currency page hands its body, actions and heading; a story overrides only what it shows. */
export function currencyRecordState(currency = usdCurrency, overrides: Partial<CurrencyRecordState> = {}): CurrencyRecordState {
  return {
    header: {
      keepContent: true,
      title: `${currency.code} · ${currency.name}`,
      tags: currencyTags(currency.active, currency.is_company_currency),
      backTo: '/settings/apps/finance/currencies',
      backLabel: 'العملات وأسعار الصرف',
      loading: false,
      error: null,
    },
    retry: () => {},
    code: currency.code,
    currency,
    companyCurrency: 'SAR',
    deactivating: false,
    message: '',
    ...overrides,
  }
}

/** The record state the revaluation page hands its body, actions and aside. */
export function fxRecordState(run = fxRun, overrides: Partial<FxRevaluationRecordState> = {}): FxRevaluationRecordState {
  return {
    header: {
      keepContent: true,
      title: `إعادة تقييم ${run.date}`,
      tags: [
        { label: run.state === 'posted' ? 'مرحّلة' : 'ملغاة', tone: run.state === 'posted' ? 'success' : 'neutral', testId: 'finance-fx-state' },
        ...(run.stale ? [{ label: 'تحتاج إعادة', tone: 'warning' as const, testId: 'finance-fx-stale' }] : []),
      ],
      backTo: '/finance/accounting/fx-revaluations',
      backLabel: 'إعادة تقييم العملات الأجنبية',
      loading: false,
      error: null,
    },
    retry: () => {},
    run,
    totals: { gain: run.gain, loss: run.loss, net: run.gain - run.loss },
    canCancel: run.can_cancel,
    cancelling: false,
    linesPage: 1,
    linesLoading: false,
    setLinesPage: () => {},
    ...overrides,
  }
}
