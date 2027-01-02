import { z } from 'zod'

// Integration keys of `liwan_integrations_sa` (part 0.1 of the runs-on-itself plan): the machine
// credentials of the `integration_key` auth method on `/api/v1/integration/*` (owner decision F, 2026-12-21).
// Spec: docs/superpowers/specs/2026-12-21-integration-keys-and-events-contract.md.

export const IntegrationKeyScopeSchema = z.enum([
  'crm.leads.create',
  'helpdesk.tickets.create',
  'subscriptions.read',
  'subscriptions.delivery.write',
  'subscriptions.usage.write',
  'subscriptions.founding.execute',
  'crm.leads.reference.write',
  'finance.paid_invoices.read',
])

export const INTEGRATION_KEY_RATE_LIMIT_DEFAULT = 60
export const IntegrationKeyRateLimitSchema = z.number().int().min(1).max(600)

/** The one record a key is bound to, in the key's company. The model name is the owning part's (P5 names the CRM intake model). */
export const IntegrationKeyBindingSchema = z.object({
  model: z.string().min(1),
  id: z.number().int().positive(),
}).strict()

/** The customer whose tickets a key creates; `name` is null unless the reader holds `integrations.manage` and may read that customer. */
export const IntegrationKeyCustomerSchema = z.object({
  id: z.number().int().positive(),
  name: z.string().min(1).nullable(),
}).strict()

/** `liwan_sk_` + 32 random bytes in base64url (43 characters). Shown once. A website's key belongs to its site (`sites.ts`). */
export const IntegrationKeyValueSchema = z.string().regex(/^liwan_sk_[A-Za-z0-9_-]{43}$/)

interface KeyRules {
  scopes: z.infer<typeof IntegrationKeyScopeSchema>[]
}

/** A key holding `helpdesk.tickets.create` carries the customer its tickets belong to; no other key carries one. */
function checkCustomerRule(key: KeyRules, customer: { field: 'customer' | 'customer_id'; named: boolean }, ctx: z.RefinementCtx) {
  const createsTickets = key.scopes.includes('helpdesk.tickets.create')
  if (createsTickets && !customer.named) {
    ctx.addIssue({ code: 'custom', path: [customer.field], message: 'a ticket key names its customer' })
  }
  if (!createsTickets && customer.named) {
    ctx.addIssue({ code: 'custom', path: [customer.field], message: 'only a ticket key names a customer' })
  }
}

const keyFields = {
  name: z.string().trim().min(1),
  scopes: z.array(IntegrationKeyScopeSchema).min(1),
  bound_record: IntegrationKeyBindingSchema.nullable(),
  rate_limit_per_minute: IntegrationKeyRateLimitSchema,
}

/** A key as the settings API reads it. The value never appears; `prefix` identifies it in lists. */
export const IntegrationKeySchema = z.object({
  id: z.number().int().positive(),
  /** Fixed at create to the creator's current company; every request with the key runs in that company only. */
  company_id: z.number().int().positive(),
  ...keyFields,
  customer: IntegrationKeyCustomerSchema.nullable(),
  /** The first 12 characters after `liwan_sk_`. */
  prefix: z.string().regex(/^[A-Za-z0-9_-]{12}$/),
  active: z.boolean(),
  created_at: z.iso.datetime(),
  /** Read from the key's usage row (written at most once a minute by the technical user); never written on the key row. */
  last_used_at: z.iso.datetime().nullable(),
  rotated_at: z.iso.datetime().nullable(),
}).strict().superRefine((key, ctx) => checkCustomerRule(key, { field: 'customer', named: key.customer !== null }, ctx))

export const IntegrationKeyListSchema = z.object({
  items: z.array(IntegrationKeySchema),
  total: z.number().int().nonnegative(),
}).strict()

export const IntegrationKeyCreateSchema = z.object({
  ...keyFields,
  bound_record: IntegrationKeyBindingSchema.nullable().default(null),
  /** An active customer of the current company or a shared one, as the scope's `customer-options` lists them. */
  customer_id: z.number().int().positive().nullable().default(null),
  rate_limit_per_minute: IntegrationKeyRateLimitSchema.default(INTEGRATION_KEY_RATE_LIMIT_DEFAULT),
}).strict().superRefine((key, ctx) => checkCustomerRule(key, { field: 'customer_id', named: key.customer_id !== null }, ctx))

/** Name, limit and the active switch change in place; company, scopes, binding and customer are fixed at create. */
export const IntegrationKeyUpdateSchema = z.object({
  name: keyFields.name.optional(),
  rate_limit_per_minute: IntegrationKeyRateLimitSchema.optional(),
  active: z.boolean().optional(),
}).strict()

/** The answer of create and of rotate: the only time the full value is shown. */
export const IntegrationKeyWithValueSchema = z.object({
  key: IntegrationKeySchema,
  value: IntegrationKeyValueSchema,
}).strict()

export type IntegrationKeyScope = z.infer<typeof IntegrationKeyScopeSchema>
export type IntegrationKeyBinding = z.infer<typeof IntegrationKeyBindingSchema>
export type IntegrationKey = z.infer<typeof IntegrationKeySchema>
export type IntegrationKeyList = z.infer<typeof IntegrationKeyListSchema>
export type IntegrationKeyCreate = z.input<typeof IntegrationKeyCreateSchema>
export type IntegrationKeyUpdate = z.infer<typeof IntegrationKeyUpdateSchema>
export type IntegrationKeyWithValue = z.infer<typeof IntegrationKeyWithValueSchema>
