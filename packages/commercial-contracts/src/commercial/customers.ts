import { z } from 'zod'
import { workspaceSlugSchema } from '../workspace-slug.js'

/** The terms a company accepted at public sign-up; the view carries it as `signup_acceptance`, null for a customer the vendor created. */
export const signupAcceptanceSchema = z.strictObject({
  terms_version: z.string().min(1).max(40),
  accepted_at: z.iso.datetime(),
})
export type SignupAcceptance = z.infer<typeof signupAcceptanceSchema>

/**
 * POST /v1/commercial/customers. `slug` is the workspace address the deal form chooses; the control plane reserves it with the customer. A customer that
 * already has a workspace (`tenant_id`) has its address, so the two never come together.
 */
export const customerCreateSchema = z.strictObject({
  name: z.string().trim().min(1).max(200),
  tenant_id: z.uuid().nullable().optional(),
  admin_name: z.string().trim().min(1).max(120).optional(),
  admin_login: z.email().max(100).optional(),
  slug: workspaceSlugSchema.optional(),
  request_id: z.uuid().optional(),
}).refine(body => body.slug === undefined || !body.tenant_id, { path: ['slug'], message: 'workspace_slug_with_tenant' })
export type CustomerCreate = z.infer<typeof customerCreateSchema>
