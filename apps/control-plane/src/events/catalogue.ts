import { z } from 'zod'
import { capacityMapSchema, MAX_ENTITLEMENT_LIMIT } from '@liwan/commercial-contracts'
import { calendarDateSchema, utcTimestampSchema } from './envelope.js'

// The `data` schemas of catalogue v1 that the control plane handles (contract sections 6 and 7), proven on the shared fixtures.
// Every key is always present, except a line's `options` and `limits` and the snapshot's `workspace_slug`; "or null" means present with null.

const text = z.string()
const nullableText = z.string().nullable()
const recordId = z.int().positive()
const httpsUrl = z.string().refine(value => URL.canParse(value) && new URL(value).protocol === 'https:')

/** The most limits one line may override. */
const MAX_LINE_LIMITS = 50
/** The shape of a catalog limit key. A key like `token` or `email` stored here would stop every export of the billing archive, which denies those names. */
const lineLimitKey = capacityMapSchema.keyType.max(64)

const addressSchema = z.strictObject({
  street: nullableText,
  city: nullableText,
  postal_code: nullableText,
  country_code: z.string().regex(/^[A-Z]{2}$/).nullable(),
})

export const subscriptionSnapshotSchema = z.strictObject({
  id: recordId,
  revision: z.int().min(1),
  external_ref: nullableText,
  customer: z.strictObject({ id: recordId, external_ref: nullableText }),
  company_profile: z.strictObject({
    name: text,
    legal_name: nullableText,
    tax_number: nullableText,
    commercial_registration: nullableText,
    address: addressSchema.nullable(),
    phone: nullableText,
    email: nullableText,
    logo_url: nullableText,
  }),
  admin: z.strictObject({ name: text, login: text }),
  lines: z.array(z.strictObject({
    product_code: text, quantity: z.int().min(1), free_until: calendarDateSchema.nullable(),
    // The modules chosen for the line's application, as feature keys: the full choice, so an empty list is the base alone.
    // Optional only until the sender always sends it; a line without the key buys the application whole.
    options: z.array(text).optional(),
    // The line's own numbers for limits of its application, as limit key to whole number; absent when it overrides none.
    limits: z.record(lineLimitKey, z.int().min(0).max(MAX_ENTITLEMENT_LIMIT)).refine(limits => Object.keys(limits).length <= MAX_LINE_LIMITS).optional(),
  })),
  cycle: z.enum(['monthly', 'quarterly', 'yearly']),
  status: z.enum(['founding', 'active', 'suspended', 'ended']),
  founding_ends_on: calendarDateSchema.nullable(),
  renewal_date: calendarDateSchema.nullable(),
  covered_until: calendarDateSchema.nullable(),
  delivery_state: z.enum(['pending', 'delivered', 'failed']),
  // An exception to the rule above: absent until the instance sends it.
  workspace_slug: nullableText.optional(),
  customer_portal_url: httpsUrl.nullable(),
  updated_at: utcTimestampSchema,
})
export type SubscriptionSnapshot = z.infer<typeof subscriptionSnapshotSchema>

/** `finance.invoice.paid`: sent once for every customer invoice that becomes paid. */
export const invoicePaidSchema = z.strictObject({
  invoice_id: recordId,
  customer_external_ref: nullableText,
  lines: z.array(z.strictObject({ product_code: nullableText, quantity: z.number().positive() })),
})
export type InvoicePaid = z.infer<typeof invoicePaidSchema>
