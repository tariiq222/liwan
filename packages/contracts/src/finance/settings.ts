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

export const FinanceModulesSchema = modules

/** `GET /finance/sections`: the on/off map alone, for every finance reader (the settings need `finance.setup.read`). */
export const FinanceSectionsSchema = z.object({ modules }).strict()

/**
 * What a bank statement import does with lines dated inside a locked period: `refuse_file` refuses the whole file,
 * `import_open_lines` imports the lines of open periods and skips the locked ones (company scope; future imports only).
 */
export const FinanceStatementLockedLinesSchema = z.enum(['refuse_file', 'import_open_lines'])

/** `can_manage`: the caller holds `finance.setup.manage` in the working company and in the root company. */
export const FinanceSettingsSchema = z.object({
  modules,
  statement_locked_lines: FinanceStatementLockedLinesSchema,
  can_manage: z.boolean(),
  revision: z.number().int().positive(),
}).strict()

const modulesPatch = modules.partial().strict().refine(
  patch => Object.keys(patch).length > 0, { message: 'nothing to change' },
)

/** PATCH /finance/settings: the switches and/or the locked-lines choice to change (at least one), read at `revision` (409 `conflict` when it is stale). */
export const FinanceSettingsPatchSchema = z.object({
  modules: modulesPatch.optional(),
  statement_locked_lines: FinanceStatementLockedLinesSchema.optional(),
  revision: z.number().int().positive(),
}).strict().refine(
  patch => patch.modules !== undefined || patch.statement_locked_lines !== undefined, { message: 'nothing to change' },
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
export type FinanceModules = z.infer<typeof FinanceModulesSchema>
export type FinanceSections = z.infer<typeof FinanceSectionsSchema>
export type FinanceStatementLockedLines = z.infer<typeof FinanceStatementLockedLinesSchema>
export type FinanceSettings = z.infer<typeof FinanceSettingsSchema>
export type FinanceSettingsPatch = z.infer<typeof FinanceSettingsPatchSchema>
export type FinanceSettingsPresetKey = z.infer<typeof FinanceSettingsPresetKeySchema>
export type FinanceSettingsPreset = z.infer<typeof FinanceSettingsPresetSchema>
export type FinanceSettingsPresetList = z.infer<typeof FinanceSettingsPresetListSchema>
