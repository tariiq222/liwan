import { z } from 'zod'

/**
 * What the customer allows the vendor support account (GET/PATCH /admin/support-access).
 * `approval_settings`: whether support may change approval settings, that is who approves, up to what limit, and how
 * far other people's roles reach. Off by default; support reads it and never changes it.
 */
export const SupportAccessSchema = z.object({ approval_settings: z.boolean(), version: z.string().min(1) }).strict()
export type SupportAccess = z.infer<typeof SupportAccessSchema>
export const SupportAccessPatchSchema = z.object({ approval_settings: z.boolean(), expected_version: z.string().trim().min(1) }).strict()
export type SupportAccessPatch = z.infer<typeof SupportAccessPatchSchema>
