import { z } from 'zod'

const Id = z.number().int().positive()
const Quantity = z.number().int().positive().safe().max(1000000)
const Token = z.string().min(20).max(128).regex(/^[A-Za-z0-9_-]+$/)
const NamedRecord = z.object({ id: Id, name: z.string().min(1) }).strict()
const Bounds = { min_quantity: Quantity, max_quantity: Quantity }
const orderedBounds = (value: { min_quantity: number; max_quantity: number }) => value.max_quantity >= value.min_quantity

/** Only the server selects commercial terms and determines whether a product requires customer binding. */
export const BuyLinkCreateSchema = z.object({
  product_id: Id, customer_id: Id.nullable(), ...Bounds, expires_at: z.string().datetime(),
}).strict().refine(orderedBounds, { path: ['max_quantity'], message: 'maximum must include minimum' })

/** Staff see metadata, never the stored bearer token. */
export const BuyLinkSchema = z.object({
  id: Id, product: NamedRecord, customer: NamedRecord.nullable(), ...Bounds,
  expires_at: z.string().datetime(), state: z.enum(['active', 'expired', 'revoked']),
}).strict().refine(orderedBounds)
export const BuyLinkListSchema = z.object({ items: z.array(BuyLinkSchema), total: z.number().int().nonnegative() }).strict()
export const BuyLinkOptionsSchema = z.object({ items: z.array(NamedRecord), total: z.number().int().nonnegative() }).strict()
export const BuyLinkIssuedSchema = z.object({
  link: BuyLinkSchema, path: z.string().regex(/^\/pay\/buy\/[A-Za-z0-9_-]{20,128}$/),
}).strict()
export const BuyLinkTokenSchema = z.object({ access_token: Token }).strict()
export const BuyLinkPreviewSchema = z.object({
  product_name: z.string().min(1), ...Bounds, expires_at: z.string().datetime(), customer_bound: z.boolean(),
}).strict().refine(orderedBounds)
export const BuyLinkChallengeRequestSchema = BuyLinkTokenSchema.extend({ email: z.email().max(254) }).strict()
export const BuyLinkChallengeSchema = z.object({ challenge_id: z.uuid(), resend_after: z.number().int().nonnegative() }).strict()
export const BuyLinkVerifyRequestSchema = BuyLinkTokenSchema.extend({ challenge_id: z.uuid(), code: z.string().regex(/^\d{6}$/) }).strict()
export const BuyLinkVerifiedSchema = z.object({ buyer_token: Token }).strict()
export const BuyLinkQuoteRequestSchema = BuyLinkTokenSchema.extend({ buyer_token: Token, quantity: Quantity }).strict()
export const BuyLinkQuoteSchema = z.object({
  quote_token: Token, quantity: Quantity, total: z.number().positive(), currency: z.string().length(3), product_name: z.string().min(1),
}).strict()
export const BuyLinkOrderRequestSchema = BuyLinkQuoteRequestSchema.extend({ quote_token: Token }).strict()
/** A strictly same-origin existing order pay page; no arbitrary URL, query additions or caller-selected document. */
export const BuyLinkOrderSchema = z.object({ path: z.string().regex(/^\/pay\/order\/[1-9]\d{0,11}\?access_token=[A-Za-z0-9_-]{1,128}$/) }).strict()

export type BuyLink = z.infer<typeof BuyLinkSchema>
export type BuyLinkCreate = z.infer<typeof BuyLinkCreateSchema>
export type BuyLinkList = z.infer<typeof BuyLinkListSchema>
export type BuyLinkOption = z.infer<typeof NamedRecord>
export type BuyLinkIssued = z.infer<typeof BuyLinkIssuedSchema>
export type BuyLinkPreview = z.infer<typeof BuyLinkPreviewSchema>
export type BuyLinkQuote = z.infer<typeof BuyLinkQuoteSchema>
