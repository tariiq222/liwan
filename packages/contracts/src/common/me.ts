import { z } from 'zod'
import { CapabilitySchema, MeRoleSchema, MobileSchema } from '../access'

export const RoleSchema = z.enum(['employee', 'admin', 'vendor'])
export type Role = z.infer<typeof RoleSchema>

// Personal display preferences, stored per user on the server and applied
// from the header controls; a user only ever writes their own.
export const AppearanceModeSchema = z.enum(['light', 'cream', 'dark'])
export const FontSizeSchema = z.enum(['small', 'medium', 'large'])
export const MeAppearanceSchema = z.object({
  mode: AppearanceModeSchema,
  font_size: FontSizeSchema,
}).strict()
export const MeAppearancePatchSchema = z.object({
  mode: AppearanceModeSchema.optional(),
  font_size: FontSizeSchema.optional(),
}).strict().refine(value => value.mode !== undefined || value.font_size !== undefined, {
  message: 'mode or font_size is required',
})

/** An installed application module: a product addon `liwan_*` or a customer overlay `customer_*`. */
export const LIWAN_MODULE_ID_PATTERN = /^(liwan|customer)_[a-z0-9_]+$/
/** The application modules of today's product, for typed code; a newer application's id is accepted too. */
export const KNOWN_LIWAN_MODULE_IDS = ['liwan_chat', 'liwan_hr', 'liwan_meetings', 'liwan_pmo'] as const
export type KnownLiwanModuleId = typeof KNOWN_LIWAN_MODULE_IDS[number]
export type LiwanModuleId = KnownLiwanModuleId | (string & {})
export const LiwanModuleIdSchema = z.string().regex(LIWAN_MODULE_ID_PATTERN)
export const TenantStateSchema = z.enum(['active', 'suspended', 'payment_suspended', 'expired', 'demo_expired'])
export const MePlatformSchema = z.object({
  schema_version: z.literal(1),
  policy_revision: z.number().int().nonnegative(),
  /** True in the disposable demo workspace; `demo_expires_at` is its ISO-8601 UTC end, null outside a demo. */
  is_demo: z.boolean(),
  demo_expires_at: z.string().nullable(),
  state: TenantStateSchema,
  valid_until: z.string().nullable(),
  read_only: z.boolean(),
  readable_features: z.array(z.string()),
  writable_features: z.array(z.string()),
}).strict()
export const MeTerminologySchema = z.object({
  ar: z.record(z.string(), z.string()),
  en: z.record(z.string(), z.string()),
}).strict()

// Independent of the strict platform v1 shape. Missing on older servers.
// Availability is deliberately false until a separately authorized billing surface exists.
export const MeCommercialSchema = z.object({
  schema_version: z.literal(1),
  mode: z.enum(['saas', 'non_saas']),
  self_service_available: z.literal(false),
}).strict()
export type MeCommercial = z.infer<typeof MeCommercialSchema>

/** A company of the tenant the signed-in user belongs to. */
export const MeCompanySchema = z.object({ id: z.number().int().positive(), name: z.string() }).strict()
export type MeCompany = z.infer<typeof MeCompanySchema>
/** Body of `POST /api/v1/me/company`: the company the session should work in. */
export const MeCompanyInputSchema = z.object({ company_id: z.number().int().positive() }).strict()
export type MeCompanyInput = z.infer<typeof MeCompanyInputSchema>

export const MeSchema = z.object({
  id: z.number().int().positive(),
  name: z.string(),
  login: z.string(),
  email: z.string(),
  /** The holder's own number; the server never sends anyone else's. */
  mobile: MobileSchema.nullable().optional().default(null),
  /** True until the holder saves a mobile number: every other route then answers `mobile_required`. */
  mobile_required: z.boolean().optional().default(false),
  lang: z.string(),
  tz: z.string(),
  role: RoleSchema,
  roles: z.array(MeRoleSchema).optional().default([]),
  capabilities: z.array(CapabilitySchema).optional().default([]),
  access_policy_version: z.number().int().nonnegative().optional().default(0),
  /** False for vendor support until the customer allows it. Absent means true: the server still refuses the change. */
  can_change_approval_settings: z.boolean().optional().default(true),
  /** The company this session works in. */
  company: MeCompanySchema,
  /** True when `company` is the tenant's root company. Absent means false: a branch session, and any server that omits it, takes no owner-level action (setup wizard, workspace deletion, subscription writes). */
  is_root_company: z.boolean().optional().default(false),
  /** The active companies the user may switch to, the working one included. */
  companies: z.array(MeCompanySchema),
  /** The company the user is employed in: seats and the employee record stay there whatever `company` is. */
  home_company_id: z.number().int().positive(),
  /**
   * The capability keys the user holds in the home company, whatever `company` is; equal to `capabilities` while the
   * session works in the home company. Personal pages pinned to the home company read it; it grants nothing.
   */
  home_capabilities: z.array(CapabilitySchema),
  /** True when the account is above the purchased seats: it reads and exports everything but takes no writes. */
  read_only: z.boolean().optional().default(false),
  appearance: MeAppearanceSchema.optional(),
  modules: z.array(LiwanModuleIdSchema).optional().default([]),
  entitlements: z.record(z.string(), z.union([z.boolean(), z.number().int().nonnegative().nullable()])).optional().default({}),
  platform: MePlatformSchema.optional(),
  commercial: MeCommercialSchema.optional(),
  terminology: MeTerminologySchema.optional().default({ ar: {}, en: {} }),
})
export type Me = z.infer<typeof MeSchema>
export type MeAppearance = z.infer<typeof MeAppearanceSchema>
export type MeAppearancePatch = z.infer<typeof MeAppearancePatchSchema>
