import { z } from 'zod'

/**
 * The tenant's switches for the optional sections of Finance (`GET/PATCH /finance/settings`). Each is stored per company;
 * a section is open only when the tenant's entitlement (`finance.enabled`) and its switch both hold. ZATCA has no switch.
 */
export const FinanceModuleKeySchema = z.enum([
  'assets', 'budgets', 'analytic', 'multi_currency', 'recurring', 'cheques', 'approvals',
])

export const FINANCE_MODULE_KEYS = FinanceModuleKeySchema.options

const modules = z.object({
  assets: z.boolean(),
  budgets: z.boolean(),
  analytic: z.boolean(),
  multi_currency: z.boolean(),
  recurring: z.boolean(),
  cheques: z.boolean(),
  approvals: z.boolean(),
}).strict()

/** `GET /finance/sections`: the on/off map alone, for any signed-in tenant member (the settings need `finance.setup.read`). */
export const FinanceSectionsSchema = z.object({ modules }).strict()

/**
 * What a bank statement import does with lines dated inside a locked period: `refuse_file` refuses the whole file,
 * `import_open_lines` imports the lines of open periods and skips the locked ones (company scope; future imports only).
 */
export const FinanceStatementLockedLinesSchema = z.enum(['refuse_file', 'import_open_lines'])

/**
 * What fixed-asset depreciation does when an ordinary asset starts in a locked period: `carry_forward` carries missed
 * locked-period depreciation into the first open depreciation line, `refuse` refuses creating, editing or validating
 * ordinary assets whose depreciation falls in a locked period (company scope; future postings only).
 */
export const FinanceLockedDepreciationSchema = z.enum(['carry_forward', 'refuse'])

/**
 * What posting a purchase document (`in_invoice`, `in_refund`, `in_receipt`) does when its `invoice_date` lies in a
 * locked period: `first_open_period` keeps `invoice_date` and posts on the first open accounting date, `refuse` refuses
 * the document (company scope; future postings only; sale documents are always refused).
 */
export const FinanceLockedBillDateSchema = z.enum(['first_open_period', 'refuse'])

/** `can_manage`: the caller holds `finance.setup.manage` in the working company and in its parent company (the working company itself for a root). */
export const FinanceSettingsSchema = z.object({
  modules,
  statement_locked_lines: FinanceStatementLockedLinesSchema,
  locked_depreciation: FinanceLockedDepreciationSchema,
  locked_bill_date: FinanceLockedBillDateSchema,
  can_manage: z.boolean(),
  revision: z.number().int().positive(),
}).strict()

const modulesPatch = modules.partial().strict().refine(
  patch => Object.keys(patch).length > 0, { message: 'nothing to change' },
)

/** PATCH /finance/settings: the switches and/or policy choices to change (at least one), read at `revision` (409 `conflict` when it is stale). */
export const FinanceSettingsPatchSchema = z.object({
  modules: modulesPatch.optional(),
  statement_locked_lines: FinanceStatementLockedLinesSchema.optional(),
  locked_depreciation: FinanceLockedDepreciationSchema.optional(),
  locked_bill_date: FinanceLockedBillDateSchema.optional(),
  revision: z.number().int().positive(),
}).strict().refine(
  patch =>
    patch.modules !== undefined
    || patch.statement_locked_lines !== undefined
    || patch.locked_depreciation !== undefined
    || patch.locked_bill_date !== undefined,
  { message: 'nothing to change' },
)

/** The sector preset keys: named bundles of settings values (`GET /finance/settings/presets`). */
export const FinanceSettingsPresetKeySchema = z.enum(['services', 'trading', 'contracting', 'import_distribution'])

/**
 * One sector preset: the values it writes and whether the settings already hold all of them. Applying it is
 * `PATCH /finance/settings` with these values and the revision.
 */
export const FinanceSettingsPresetSchema = z.object({
  key: FinanceSettingsPresetKeySchema,
  values: z.object({ modules: modules.partial().strict() }).strict(),
  matches: z.boolean(),
}).strict()

export const FinanceSettingsPresetListSchema = z.object({
  items: z.array(FinanceSettingsPresetSchema),
  total: z.number().int().nonnegative(),
}).strict()

export type FinanceModuleKey = z.infer<typeof FinanceModuleKeySchema>
export type FinanceModules = z.infer<typeof modules>
export type FinanceSections = z.infer<typeof FinanceSectionsSchema>
export type FinanceStatementLockedLines = z.infer<typeof FinanceStatementLockedLinesSchema>
export type FinanceLockedDepreciation = z.infer<typeof FinanceLockedDepreciationSchema>
export type FinanceLockedBillDate = z.infer<typeof FinanceLockedBillDateSchema>
export type FinanceSettings = z.infer<typeof FinanceSettingsSchema>
export type FinanceSettingsPatch = z.infer<typeof FinanceSettingsPatchSchema>
export type FinanceSettingsPresetKey = z.infer<typeof FinanceSettingsPresetKeySchema>
export type FinanceSettingsPreset = z.infer<typeof FinanceSettingsPresetSchema>
export type FinanceSettingsPresetList = z.infer<typeof FinanceSettingsPresetListSchema>
