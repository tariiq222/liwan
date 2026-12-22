import { z } from 'zod'
import { platformInstantSchema, platformListSchema } from './common.js'

/** A demo workspace, as the demo registry of the control plane will hold it (docs/superpowers/specs/2026-12-21-disposable-24h-demo-design.md, `demo_sessions`). */
export const platformDemoSchema = z.strictObject({
  slug: z.string(), workspace_id: z.uuid().nullable(), state: z.enum(['provisioning', 'active', 'dropping', 'dropped', 'failed']),
  created_at: platformInstantSchema, expires_at: platformInstantSchema.nullable(), extended_count: z.int().nonnegative(),
  /** The CRM lead the demo request belongs to (an Odoo record id); null until the lead exists. */
  lead_id: z.int().positive().nullable(),
})
export type PlatformDemo = z.infer<typeof platformDemoSchema>

/** Until the demo engine exists the list is empty and says so. */
export const PLATFORM_DEMOS_NOT_BUILT = 'demo_workspaces_not_built'
export const platformDemoListSchema = platformListSchema(platformDemoSchema).extend({ note: z.literal(PLATFORM_DEMOS_NOT_BUILT) })
export type PlatformDemoList = z.infer<typeof platformDemoListSchema>
