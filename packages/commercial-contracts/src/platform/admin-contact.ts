import { z } from 'zod'
import { platformReasonSchema } from './actions.js'
import { platformInstantSchema } from './read/common.js'

/** The address rule of the vendor's change; an answer carries what is on record, which older rules let in. */
const adminLogin = z.email().max(100)

export const platformAdminLoginPreviewInputSchema = z.strictObject({ admin_login: adminLogin })
export type PlatformAdminLoginPreviewInput = z.infer<typeof platformAdminLoginPreviewInputSchema>

/** What the change would meet: how many other customers already hold the address. It does not stop the change. */
export const platformAdminLoginPreviewSchema = z.strictObject({ other_customers_with_address: z.int().nonnegative() })
export type PlatformAdminLoginPreview = z.infer<typeof platformAdminLoginPreviewSchema>

export const platformAdminLoginChangeInputSchema = z.strictObject({ admin_login: adminLogin, reason: platformReasonSchema })
export type PlatformAdminLoginChangeInput = z.infer<typeof platformAdminLoginChangeInputSchema>

/** The address on record after the call and the one it replaced; `deletion_code_invalidated` when a deletion code sent to the old address was killed. */
export const platformAdminLoginChangeSchema = z.strictObject({ admin_login: z.string(), previous_admin_login: z.string().nullable(), deletion_code_invalidated: z.boolean() })
export type PlatformAdminLoginChange = z.infer<typeof platformAdminLoginChangeSchema>

export const platformInvitationResendInputSchema = z.strictObject({ reason: platformReasonSchema })
export type PlatformInvitationResendInput = z.infer<typeof platformInvitationResendInputSchema>

/** The new invitation, queued for the mailer. It never carries the link or its token. */
export const platformInvitationResendSchema = z.strictObject({ invitation_id: z.uuid(), expires_at: platformInstantSchema, delivery_status: z.literal('queued') })
export type PlatformInvitationResend = z.infer<typeof platformInvitationResendSchema>
