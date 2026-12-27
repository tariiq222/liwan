import { z } from 'zod'
import { IntegrationKeyScopeSchema } from './keys'

// The two scope routes of the integration keys settings page (part P1a): the scopes the installed applications
// register, and the records a key with one of them can be bound to. Spec:
// docs/superpowers/specs/2026-12-21-integration-keys-and-events-contract.md section 8.

/** One scope an installed application with its feature on registers. */
export const IntegrationKeyScopeOptionSchema = z.object({
  key: IntegrationKeyScopeSchema,
  browser_safe: z.boolean(),
  /** The model a key with this scope is bound to; null for a scope that needs no binding. */
  binding_model: z.string().min(1).nullable(),
  /** Whether a key with this scope names the customer its records belong to. */
  needs_customer: z.boolean(),
}).strict()

export const IntegrationKeyScopeListSchema = z.object({
  items: z.array(IntegrationKeyScopeOptionSchema),
  total: z.number().int().nonnegative(),
}).strict()

/** One record a key can be bound to: a record of the current company, or a customer of a scope that needs one. */
export const IntegrationKeyBindingOptionSchema = z.object({
  id: z.number().int().positive(),
  name: z.string().min(1),
}).strict()

export const IntegrationKeyBindingOptionListSchema = z.object({
  items: z.array(IntegrationKeyBindingOptionSchema),
  total: z.number().int().nonnegative(),
}).strict()

export type IntegrationKeyScopeOption = z.infer<typeof IntegrationKeyScopeOptionSchema>
export type IntegrationKeyScopeList = z.infer<typeof IntegrationKeyScopeListSchema>
export type IntegrationKeyBindingOption = z.infer<typeof IntegrationKeyBindingOptionSchema>
export type IntegrationKeyBindingOptionList = z.infer<typeof IntegrationKeyBindingOptionListSchema>
