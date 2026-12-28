import { z } from 'zod'
import { AdminLoginSchema, SubscriptionCycleSchema, WorkspaceSlugSchema } from '../subscriptions'

// The `liwan_sales_subscriptions` bridge: the subscription terms of a quotation and the quotation that is a
// subscription's contract. Field for field with odoo-addons/liwan_sales_subscriptions/serializers. The routes exist only
// while Sales and Subscriptions are both installed, and both features must be open (R8, R10).

const Id = z.number().int().positive()
const Amount = z.number()
const IsoDay = z.string().regex(/^\d{4}-\d{2}-\d{2}$/)

export const SALES_SUBSCRIPTION_LIMITS = { adminName: 200 } as const

/** Why a quotation could not open its subscription now (`problem.reason`, and `details.reason` of a refusal). */
export const SalesSubscriptionProblemReasonSchema = z.enum([
  'founding_ends_on_missing', 'subscriptions_closed', 'currency', 'administrator_missing', 'seller_not_allowed', 'customer_unavailable', 'customer_has_live_subscription',
  'no_product_line', 'quantity_not_whole', 'price_negative', 'product_repeated', 'product_unavailable', 'product_code_missing',
])

/** A line as the subscription takes it: `unit_price` is one unit for one cycle, tax exclusive, after the discount. */
export const SalesSubscriptionLineSchema = z.object({
  product_id: Id,
  name: z.string(),
  quantity: z.number(),
  unit_price: Amount,
}).strict()

/** Billing terms the customer agrees to on the public quotation; no provisioning details. */
export const SalesPublicSubscriptionTermsSchema = z.object({
  cycle: SubscriptionCycleSchema,
  founding_ends_on: IsoDay,
}).strict()

/** The terms of a quotation that opens a subscription when it is confirmed. */
export const SalesSubscriptionTermsSchema = z.object({
  cycle: SubscriptionCycleSchema,
  // The first billing day: the founding period is the free days before it.
  founding_ends_on: IsoDay,
  // The workspace administrator; null once the subscription was opened, which holds them from then on, or the quotation was cancelled.
  admin_name: z.string().nullable(),
  admin_login: z.string().nullable(),
  workspace_slug: z.string().nullable(),
  currency: z.string().min(1),
  lines: z.array(SalesSubscriptionLineSchema),
}).strict()

/** `GET`, `PUT` and `DELETE /sales/orders/<id>/subscription` all answer this shape. */
export const SalesOrderSubscriptionSchema = z.object({
  // Null for an ordinary quotation.
  terms: SalesSubscriptionTermsSchema.nullable(),
  // Only while the document is a quotation.
  problem: z.object({ reason: SalesSubscriptionProblemReasonSchema, message: z.string() }).strict().nullable(),
  // The subscription the confirmed order opened.
  subscription: z.object({
    id: Id, reference: z.string().min(1), status: z.enum(['founding', 'active', 'suspended', 'ended']),
  }).strict().nullable(),
}).strict()

/** The body of `PUT /sales/orders/<id>/subscription`: every key but the optional workspace address, and a first billing day that is not before today. */
export const SalesOrderSubscriptionPutSchema = z.object({
  cycle: SubscriptionCycleSchema,
  founding_ends_on: IsoDay,
  admin_name: z.string().trim().min(1).max(SALES_SUBSCRIPTION_LIMITS.adminName),
  admin_login: AdminLoginSchema,
  workspace_slug: WorkspaceSlugSchema.nullable().optional(),
}).strict()

/** `GET /subscriptions/<id>/contract`: the quotation that opened a subscription. */
export const SubscriptionContractSchema = z.object({
  order: z.object({ id: Id, number: z.string().min(1), state: z.enum(['draft', 'sent', 'confirmed', 'cancelled']) }).strict(),
  cycle: SubscriptionCycleSchema,
  // The day the customer signed; the subscription's own day may have been moved since.
  founding_ends_on: IsoDay,
  currency: z.string().min(1),
  amount_total: Amount,
  // What the order received, less what it gave back.
  prepaid: Amount,
  answer: z.enum(['accepted', 'declined']).nullable(),
  answered_at: z.string().nullable(),
  signed_by: z.string().nullable(),
  signed_at: z.string().nullable(),
  signature_method: z.enum(['drawn', 'typed']).nullable(),
}).strict()

export type SalesSubscriptionProblemReason = z.infer<typeof SalesSubscriptionProblemReasonSchema>
export type SalesSubscriptionLine = z.infer<typeof SalesSubscriptionLineSchema>
export type SalesSubscriptionTerms = z.infer<typeof SalesSubscriptionTermsSchema>
export type SalesOrderSubscription = z.infer<typeof SalesOrderSubscriptionSchema>
export type SalesOrderSubscriptionPut = z.infer<typeof SalesOrderSubscriptionPutSchema>
export type SubscriptionContract = z.infer<typeof SubscriptionContractSchema>
