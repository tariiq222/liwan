import { z } from 'zod'

// liwan_subscriptions: the outbound snapshot and the machine write-back/pull of the integration spec (sections 7 and 10),
// plus the staff session API. The session shapes are field for field with odoo-addons/liwan_subscriptions/serializers.

const Id = z.number().int().positive()
const IsoDay = z.iso.date()
const UtcTimestamp = z.iso.datetime()
const HttpsUrl = z.url({ protocol: /^https$/ })
const Count = z.number().int().nonnegative()
const Money = z.number()

export const SUBSCRIPTION_LIMITS = { quantity: 1_000_000, price: 1_000_000_000, deliveryReason: 500, pullPage: 200, optionKey: 64, options: 50, limitValue: 1_000_000_000, limits: 50 } as const

export const SubscriptionCycleSchema = z.enum(['monthly', 'quarterly', 'yearly'])
export const SubscriptionStatusSchema = z.enum(['founding', 'active', 'suspended', 'ended'])
export const SubscriptionDeliveryStateSchema = z.enum(['pending', 'delivered', 'failed'])

/** The workspace address a seller may choose: the shape the server and the control plane check. Reserved and taken names are the control plane's to refuse. */
export const WorkspaceSlugSchema = z.string().trim().toLowerCase().min(3).max(30)
  .regex(/^[a-z0-9](?:[a-z0-9]|-(?!-))*[a-z0-9]$/)
  .refine((slug) => !/^[0-9]+$/.test(slug))

/** A new or changed administrator login. Older rows may hold a login that is not an email, so answers stay plain strings. */
export const AdminLoginSchema = z.string().trim().pipe(z.email().max(100))

/**
 * The modules chosen for a line's application, as feature keys such as `hr.payroll`; `[]` is the base alone. A line without a choice has no
 * `options` and is the whole application. The server stores the keys sorted and unique.
 */
export const SubscriptionLineOptionsSchema = z.array(
  z.string().min(1).max(SUBSCRIPTION_LIMITS.optionKey).refine((key) => key === key.trim()),
).max(SUBSCRIPTION_LIMITS.options).refine((keys) => new Set(keys).size === keys.length)

/**
 * The limits set for a line's application, as limit keys such as `inbox.channels` to whole numbers; `0` is none allowed. The key rule and the
 * largest value are those of the commercial capacity maps. A served line or snapshot leaves `limits` out when there are none.
 */
export const SubscriptionLineLimitsSchema = z.record(
  z.string().max(SUBSCRIPTION_LIMITS.optionKey).regex(/^(?:[a-z][a-z0-9_]*\.)+[a-z][a-z0-9_]*$/),
  z.number().int().min(0).max(SUBSCRIPTION_LIMITS.limitValue),
).refine((limits) => Object.keys(limits).length <= SUBSCRIPTION_LIMITS.limits)

// ---- The snapshot (spec section 7): strict, every key always present except `workspace_slug` and a line's `options` and `limits` ----

const SnapshotLineSchema = z.object({
  product_code: z.string().min(1),
  quantity: z.number().int().min(1),
  free_until: IsoDay.nullable(),
  options: SubscriptionLineOptionsSchema.optional(),
  limits: SubscriptionLineLimitsSchema.optional(),
}).strict()

const SnapshotAddressSchema = z.object({
  street: z.string().nullable(),
  city: z.string().nullable(),
  postal_code: z.string().nullable(),
  /** ISO 3166-1 alpha-2. */
  country_code: z.string().regex(/^[A-Z]{2}$/).nullable(),
}).strict()

const SnapshotCompanyProfileSchema = z.object({
  name: z.string().min(1),
  legal_name: z.string().nullable(),
  tax_number: z.string().nullable(),
  commercial_registration: z.string().nullable(),
  address: SnapshotAddressSchema.nullable(),
  phone: z.string().nullable(),
  email: z.string().nullable(),
  logo_url: z.string().nullable(),
}).strict()

export const SubscriptionSnapshotSchema = z.object({
  id: Id,
  /** Strictly increasing per subscription; a receiver ignores an older or equal revision. */
  revision: z.number().int().min(1),
  external_ref: z.string().nullable(),
  customer: z.object({ id: Id, external_ref: z.string().nullable() }).strict(),
  company_profile: SnapshotCompanyProfileSchema,
  admin: z.object({ name: z.string(), login: z.string() }).strict(),
  lines: z.array(SnapshotLineSchema),
  cycle: SubscriptionCycleSchema,
  status: SubscriptionStatusSchema,
  founding_ends_on: IsoDay.nullable(),
  renewal_date: IsoDay.nullable(),
  covered_until: IsoDay.nullable(),
  delivery_state: SubscriptionDeliveryStateSchema,
  /** The chosen workspace address; the key is left out when none was chosen. */
  workspace_slug: z.string().nullable().optional(),
  /** An https URL that carries the customer's portal token; null means there is no portal yet. */
  customer_portal_url: HttpsUrl.nullable(),
  updated_at: UtcTimestamp,
}).strict()

// ---- Machine write-back and pull (spec section 10) ----

export const SubscriptionDeliveryWriteSchema = z.object({
  state: SubscriptionDeliveryStateSchema,
  reason: z.string().max(SUBSCRIPTION_LIMITS.deliveryReason).optional(),
  workspace_url: HttpsUrl.optional(),
  reported_at: UtcTimestamp,
}).strict()

export const SubscriptionUsageWriteSchema = z.object({
  lines: z.array(z.object({
    product_code: z.string().min(1),
    used: z.number().min(0),
    limit: z.number().min(0).optional(),
  }).strict()),
  reported_at: UtcTimestamp,
}).strict()

/** `applied: false` means the write was older than or equal to the stored one and was ignored. A delivery write on an ended subscription is answered `applied: true` and is not stored. */
export const SubscriptionWriteAnswerSchema = z.union([
  z.object({ applied: z.literal(true), revision: z.number().int().min(1) }).strict(),
  z.object({ applied: z.literal(false) }).strict(),
])

/** Query of the keyset pull: rows with `(updated_at, id) > (updated_since, after_id)`. Values arrive as strings. */
export const SubscriptionPullQuerySchema = z.object({
  updated_since: UtcTimestamp,
  after_id: z.coerce.number().int().min(0).default(0),
  limit: z.coerce.number().int().min(1).max(SUBSCRIPTION_LIMITS.pullPage).default(100),
}).strict()

export const SubscriptionPullResponseSchema = z.object({
  items: z.array(SubscriptionSnapshotSchema),
  total: Count,
}).strict()

// ---- The session API (staff UI) ----

const PersonSchema = z.object({ id: Id, name: z.string() }).strict()

export const SubscriptionLineSchema = z.object({
  id: Id,
  product_id: Id,
  product_code: z.string().nullable(),
  product_name: z.string(),
  quantity: z.number().int().min(1),
  unit_price: Money,
  free_until: IsoDay.nullable(),
  usage_used: z.number().min(0),
  usage_limit: z.number().min(0),
  options: SubscriptionLineOptionsSchema.optional(),
  limits: SubscriptionLineLimitsSchema.optional(),
}).strict()

export const SubscriptionChargeSchema = z.object({
  id: Id,
  sequence: z.number().int(),
  period_start: IsoDay,
  period_end: IsoDay,
  due_on: IsoDay,
  invoice_id: Id.nullable(),
  invoiced_on: IsoDay.nullable(),
  settlement: z.enum(['paid', 'manual', 'free']).nullable(),
  settled_on: IsoDay.nullable(),
  refunded_on: IsoDay.nullable(),
  lines: z.array(z.object({
    product_code: z.string().nullable(),
    quantity: z.number().int(),
    unit_price: Money,
  }).strict()),
}).strict()

export const SubscriptionSummarySchema = z.object({
  id: Id,
  reference: z.string(),
  status: SubscriptionStatusSchema,
  cycle: SubscriptionCycleSchema,
  external_ref: z.string().nullable(),
  customer: PersonSchema,
  founding_ends_on: IsoDay.nullable(),
  renewal_date: IsoDay.nullable(),
  covered_until: IsoDay.nullable(),
  renewal_stopped: z.boolean(),
  overdue: z.boolean(),
  currency: z.string(),
  amount: Money,
  revision: z.number().int().min(1),
  updated_at: UtcTimestamp,
}).strict()

export const SubscriptionRefundSchema = z.object({
  allowed: z.boolean(),
  reason: z.enum(['payment_on_ended', 'within_founding', 'delivery_failed', 'after_founding', 'founding_execution_held']),
}).strict().refine(refund => refund.reason !== 'founding_execution_held' || !refund.allowed, {
  path: ['allowed'], message: 'A founding execution hold cannot allow a refund',
})

/** The period the manual activation or cover the server would accept now covers (from today when the subscription is suspended or the due period is over); the request names both days. */
export const SubscriptionSettlePeriodSchema = z.object({ period_start: IsoDay, period_end: IsoDay }).strict()

export const SubscriptionSchema = SubscriptionSummarySchema.extend({
  /** The company's day as the server judges every date by it. */
  today: IsoDay,
  seller: PersonSchema.nullable(),
  admin: z.object({ name: z.string(), login: z.string() }).strict(),
  paid_until: IsoDay.nullable(),
  anchor_date: IsoDay.nullable(),
  grace_ends_on: IsoDay.nullable(),
  suspension_ends_on: IsoDay.nullable(),
  ended_on: IsoDay.nullable(),
  delivery_state: SubscriptionDeliveryStateSchema,
  delivery_reason: z.string().nullable(),
  workspace_url: z.string().nullable(),
  /** The address the seller chose; null means it is generated. */
  workspace_slug: z.string().nullable(),
  usage_reported_at: UtcTimestamp.nullable(),
  delivery_failed_at: UtcTimestamp.nullable(),
  refund_due_at: UtcTimestamp.nullable(),
  lines: z.array(SubscriptionLineSchema),
  charges: z.array(SubscriptionChargeSchema),
  /** Null exactly when both activate and cover would be refused: nothing is due yet, a founding or active subscription whose due period has nothing to bill, the subscription has ended or its end is due, or the charge does not fit the periods. */
  settle_period: SubscriptionSettlePeriodSchema.nullable(),
  refund: SubscriptionRefundSchema,
  created_at: UtcTimestamp.nullable(),
}).strict()

export const SubscriptionListSchema = z.object({ items: z.array(SubscriptionSummarySchema), total: Count }).strict()

/** What a bell row of the seller says (`event` of the `subscriptions.notice` row); the web words each by its key. */
export const SubscriptionNoticeEventSchema = z.enum([
  'founding_ending', 'payment_overdue', 'suspended', 'suspension_ending', 'ended', 'activated', 'payment_on_ended',
  'await_invoice', 'period_mismatch', 'void_after_settlement', 'unknown_payment', 'double_payment', 'refund_ignored',
  'refund_old_period', 'delivery_failed', 'refund_due', 'delivery_unpaid', 'charge_failed', 'charge_unknown', 'owed_invoice_paid',
  'invoice_not_mailed',
])

export const SubscriptionLogKindSchema = z.enum([
  'created', 'status', 'founding_end', 'renewal', 'cycle', 'line', 'edit', 'grace', 'payment', 'manual_cover',
  'void', 'refund', 'invoice', 'alert', 'refund_due', 'delivery',
])

export const SubscriptionLogRowSchema = z.object({
  id: Id,
  kind: SubscriptionLogKindSchema,
  from_status: z.string().nullable(),
  to_status: z.string().nullable(),
  old_date: IsoDay.nullable(),
  new_date: IsoDay.nullable(),
  detail: z.string().nullable(),
  trigger: z.enum(['seller', 'timer', 'invoice_paid', 'system']),
  reason: z.string().nullable(),
  user: PersonSchema.nullable(),
  at: UtcTimestamp,
  charge_id: Id.nullable(),
  revision_after: z.number().int().nullable(),
}).strict()

export const SubscriptionLogListSchema = z.object({ items: z.array(SubscriptionLogRowSchema), total: Count }).strict()

/** Query of `GET /api/v1/subscriptions`: `status`, `customer_id`, `seller_id`, `q`, and the shared `limit`/`offset` paging. */
export const SubscriptionListQuerySchema = z.object({
  status: SubscriptionStatusSchema.optional(),
  customer_id: Id.optional(),
  seller_id: Id.optional(),
  q: z.string().optional(),
  limit: z.number().int().min(1).optional(),
  offset: z.number().int().min(0).optional(),
}).strict()

const Reason = z.string()

/**
 * A line of a write: price and trial end are optional (the server prices from the product when it is absent).
 * `options` left out keeps what is stored for an existing product and is no choice (the whole application) for a new line. `null` is no choice:
 * the server refuses it (422 on `lines`) for a line that already has a choice, `[]` included.
 * `limits` left out keeps the stored map, present replaces it and `{}` clears it; `null` is a bad shape.
 */
export const SubscriptionLineWriteSchema = z.object({
  product_id: Id,
  quantity: z.number().int().min(1).max(SUBSCRIPTION_LIMITS.quantity),
  unit_price: z.number().min(0).max(SUBSCRIPTION_LIMITS.price).nullish(),
  free_until: IsoDay.nullish(),
  options: SubscriptionLineOptionsSchema.nullish(),
  limits: SubscriptionLineLimitsSchema.optional(),
}).strict()

export const SubscriptionCreateSchema = z.object({
  customer_id: Id,
  lines: z.array(SubscriptionLineWriteSchema),
  admin_name: z.string(),
  admin_login: AdminLoginSchema,
  workspace_slug: WorkspaceSlugSchema.nullish(),
  cycle: SubscriptionCycleSchema.nullish(),
  founding_ends_on: IsoDay.nullish(),
  external_ref: z.string().nullish(),
  user_id: Id.nullish(),
}).strict()

/** Edit of the administrator, the workspace address, the external reference, the salesperson or the customer; at least one of them. Administrator and address edits require the reviewed revision. */
export const SubscriptionEditSchema = z.object({
  reason: Reason,
  expected_revision: z.number().int().positive().optional(),
  admin_name: z.string().optional(),
  admin_login: z.string().optional(),
  workspace_slug: WorkspaceSlugSchema.nullable().optional(),
  external_ref: z.string().nullable().optional(),
  user_id: Id.optional(),
  customer_id: Id.optional(),
}).strict().refine(
  (body) => ['admin_name', 'admin_login', 'workspace_slug', 'external_ref', 'user_id', 'customer_id'].some((key) => key in body),
  { message: 'nothing to change' },
).refine(
  (body) => !['admin_name', 'admin_login', 'workspace_slug'].some((key) => key in body) || body.expected_revision !== undefined,
  { message: 'the reviewed revision is required', path: ['expected_revision'] },
)

/** Full editable review, including row identities; observations and labels are excluded. */
export const SubscriptionReviewedLineSchema = SubscriptionLineSchema.pick({
  id: true, product_id: true, quantity: true, unit_price: true, free_until: true,
}).extend({ options: SubscriptionLineOptionsSchema.nullable() }).strict()

export const SubscriptionSetLinesSchema = z.object({
  expected_revision: Id,
  expected_lines: z.array(SubscriptionReviewedLineSchema).min(1).refine(
    lines => new Set(lines.map(line => line.id)).size === lines.length && new Set(lines.map(line => line.product_id)).size === lines.length,
    'reviewed lines must be unique',
  ),
  reason: Reason,
  lines: z.array(SubscriptionLineWriteSchema),
}).strict()

export const SubscriptionCycleChangeSchema = z.object({
  reason: Reason,
  cycle: SubscriptionCycleSchema,
  prices: z.array(z.object({
    product_id: Id,
    unit_price: z.number().min(0).max(SUBSCRIPTION_LIMITS.price),
  }).strict()),
}).strict()

export const SubscriptionFoundingEndSchema = z.object({ reason: Reason, founding_ends_on: IsoDay }).strict()

/** Body of renewal stop/resume and end. */
export const SubscriptionReasonBodySchema = z.object({ reason: Reason }).strict()

/** Body of activate and cover: the first and last day of the period the user saw (`settle_period`). */
export const SubscriptionSettleBodySchema = SubscriptionSettlePeriodSchema.extend({ reason: Reason }).strict()

const SettleRefusalReasonSchema = z.enum(['founding_not_ended', 'not_activatable', 'not_active', 'nothing_due', 'period_mismatch', 'period_changed'])
const SettleRefusalSchema = z.object({
  reason: SettleRefusalReasonSchema,
  requested_period_start: IsoDay,
  requested_period_end: IsoDay,
  period_start: IsoDay,
  period_end: IsoDay,
}).strict()

/** `details` of every 409 `conflict` of activate and cover: why, the period the body named, and the one a settlement would cover now (as `settle_period`; both days null when both actions are refused, so never for `period_changed`). Nothing was written. */
export const SubscriptionSettleRefusalDetailsSchema = z.union([
  SettleRefusalSchema,
  SettleRefusalSchema.extend({
    reason: SettleRefusalReasonSchema.exclude(['period_changed']), period_start: z.null(), period_end: z.null(),
  }).strict(),
])

// ---- Settings (`/api/v1/subscriptions/settings`) ----

export const SUBSCRIPTIONS_SETTINGS_RANGES = {
  grace_days: [1, 90],
  suspension_days: [1, 365],
  default_founding_days: [0, 365],
  founding_notice_days_first: [1, 90],
  founding_notice_days_second: [0, 89],
  suspension_notice_days_first: [1, 90],
  suspension_notice_days_second: [0, 89],
} as const

const SettingDays = (key: keyof typeof SUBSCRIPTIONS_SETTINGS_RANGES) =>
  z.number().int().min(SUBSCRIPTIONS_SETTINGS_RANGES[key][0]).max(SUBSCRIPTIONS_SETTINGS_RANGES[key][1])

const SettingsValuesShape = {
  grace_days: SettingDays('grace_days'),
  suspension_days: SettingDays('suspension_days'),
  default_founding_days: SettingDays('default_founding_days'),
  founding_notice_days_first: SettingDays('founding_notice_days_first'),
  founding_notice_days_second: SettingDays('founding_notice_days_second'),
  suspension_notice_days_first: SettingDays('suspension_notice_days_first'),
  suspension_notice_days_second: SettingDays('suspension_notice_days_second'),
  one_live_per_customer: z.boolean(),
  customer_notices_enabled: z.boolean(),
  default_cycle: SubscriptionCycleSchema,
}

export const SubscriptionsSettingsSchema = z.object({
  ...SettingsValuesShape,
  can_manage: z.boolean(),
  revision: z.number().int().min(1),
}).strict()

/** Any of the settings plus the `revision` they were read at; at least one setting. */
export const SubscriptionsSettingsUpdateSchema = z.object({
  ...z.object(SettingsValuesShape).partial().shape,
  revision: z.number().int().min(1),
}).strict().refine(
  (body) => Object.keys(SettingsValuesShape).some((key) => key in body),
  { message: 'nothing to change' },
)

export type SubscriptionCycle = z.infer<typeof SubscriptionCycleSchema>
export type SubscriptionStatus = z.infer<typeof SubscriptionStatusSchema>
export type SubscriptionDeliveryState = z.infer<typeof SubscriptionDeliveryStateSchema>
export type SubscriptionSnapshot = z.infer<typeof SubscriptionSnapshotSchema>
export type SubscriptionDeliveryWrite = z.infer<typeof SubscriptionDeliveryWriteSchema>
export type SubscriptionUsageWrite = z.infer<typeof SubscriptionUsageWriteSchema>
export type SubscriptionWriteAnswer = z.infer<typeof SubscriptionWriteAnswerSchema>
export type SubscriptionPullQuery = z.infer<typeof SubscriptionPullQuerySchema>
export type SubscriptionPullResponse = z.infer<typeof SubscriptionPullResponseSchema>
export type SubscriptionNoticeEvent = z.infer<typeof SubscriptionNoticeEventSchema>
export type SubscriptionLine = z.infer<typeof SubscriptionLineSchema>
export type SubscriptionCharge = z.infer<typeof SubscriptionChargeSchema>
export type SubscriptionSummary = z.infer<typeof SubscriptionSummarySchema>
export type Subscription = z.infer<typeof SubscriptionSchema>
export type SubscriptionList = z.infer<typeof SubscriptionListSchema>
export type SubscriptionLogRow = z.infer<typeof SubscriptionLogRowSchema>
export type SubscriptionLogList = z.infer<typeof SubscriptionLogListSchema>
export type SubscriptionListQuery = z.infer<typeof SubscriptionListQuerySchema>
export type SubscriptionLineWrite = z.infer<typeof SubscriptionLineWriteSchema>
export type SubscriptionCreate = z.infer<typeof SubscriptionCreateSchema>
export type SubscriptionEdit = z.infer<typeof SubscriptionEditSchema>
export type SubscriptionSetLines = z.infer<typeof SubscriptionSetLinesSchema>
export type SubscriptionCycleChange = z.infer<typeof SubscriptionCycleChangeSchema>
export type SubscriptionFoundingEnd = z.infer<typeof SubscriptionFoundingEndSchema>
export type SubscriptionReasonBody = z.infer<typeof SubscriptionReasonBodySchema>
export type SubscriptionSettlePeriod = z.infer<typeof SubscriptionSettlePeriodSchema>
export type SubscriptionSettleBody = z.infer<typeof SubscriptionSettleBodySchema>
export type SubscriptionsSettings = z.infer<typeof SubscriptionsSettingsSchema>
export type SubscriptionsSettingsUpdate = z.infer<typeof SubscriptionsSettingsUpdateSchema>
