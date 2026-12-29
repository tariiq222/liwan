import { z } from 'zod'
import { platformDemoDropInputSchema } from './platform/actions.js'
import { platformDemoListSchema, platformDemoSchema } from './platform/read/demos.js'
import { PLATFORM_READ_MAX_PAGE, PLATFORM_READ_PAGE_SIZE } from './platform/read/common.js'

/** Stable pagination bounds for the vendor demo surface. */
export const VENDOR_DEMO_PAGE_SIZE = PLATFORM_READ_PAGE_SIZE
export const VENDOR_DEMO_MAX_PAGE = PLATFORM_READ_MAX_PAGE

/** Staff may end a demo, but this surface never releases its abuse cooldown. */
export const vendorDemoDropInputSchema = platformDemoDropInputSchema.omit({ clear_cooldown: true })
export type VendorDemoDropInput = z.infer<typeof vendorDemoDropInputSchema>

/** Operational data only: the visitor, CRM record and entry handles stay private. */
export const vendorDemoSchema = platformDemoSchema.omit({ lead_id: true }).extend({ cleanup: z.enum(['not_requested', 'pending', 'retrying', 'complete']) })
export const vendorDemoListSchema = platformDemoListSchema.extend({ items: z.array(vendorDemoSchema).max(VENDOR_DEMO_PAGE_SIZE) })
export type VendorDemo = z.infer<typeof vendorDemoSchema>
export type VendorDemoList = z.infer<typeof vendorDemoListSchema>
