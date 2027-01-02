import { z } from 'zod'
import { tenantDeletionStateSchema, tenantDeletionStepRowSchema } from '../commercial/tenant-deletion.js'
import { platformInstantSchema } from './read/common.js'

/** The reason a person types for an action; it is written to the audit log. */
export const platformReasonSchema = z.string().trim().min(3).max(1000)

/** Ask for a stuck shared job to be reconciled by observation; nothing is executed again. */
export const platformOperationRecoverInputSchema = z.strictObject({ reason: platformReasonSchema })
export type PlatformOperationRecoverInput = z.infer<typeof platformOperationRecoverInputSchema>

/** Ask for a stuck shared job to be closed as failed. `confirm_operation_id` repeats the operation's id. */
export const platformOperationAbandonInputSchema = z.strictObject({ reason: platformReasonSchema, confirm_operation_id: z.uuid() })
export type PlatformOperationAbandonInput = z.infer<typeof platformOperationAbandonInputSchema>

/** The request is recorded and the worker carries it out later; `replay` when the same request was already waiting. */
export const platformOperationActionSchema = z.strictObject({ operation_id: z.uuid(), state: z.literal('pending'), replay: z.boolean() })
export type PlatformOperationAction = z.infer<typeof platformOperationActionSchema>

/** The input of both `suspend` and `resume`. */
export const platformSuspensionChangeInputSchema = z.strictObject({ reason: platformReasonSchema })
export type PlatformSuspensionChangeInput = z.infer<typeof platformSuspensionChangeInputSchema>

export const platformSuspensionInputSchema = z.strictObject({})

/** Whether the workspace is stopped, by whom, and which source feeds it. `status` is null for a workspace nothing has fed yet. */
export const platformSuspensionSchema = z.strictObject({
  workspace_id: z.uuid(), source: z.enum(['billing', 'billing_source', 'manual']),
  status: z.enum(['active', 'suspended', 'ended']).nullable(), suspension_reason: z.enum(['non_payment', 'vendor']).nullable(),
})
export type PlatformSuspension = z.infer<typeof platformSuspensionSchema>

/** The suspension as it stands after the call; `changed` is false when it already stood so. */
export const platformSuspensionChangeSchema = platformSuspensionSchema.extend({ changed: z.boolean() })
export type PlatformSuspensionChange = z.infer<typeof platformSuspensionChangeSchema>

export const platformOperationsSwitchInputSchema = z.strictObject({})

export const platformOperationsSwitchSetInputSchema = z.strictObject({ enabled: z.boolean(), reason: platformReasonSchema })
export type PlatformOperationsSwitchSetInput = z.infer<typeof platformOperationsSwitchSetInputSchema>

/** Whether platform jobs run for the workspace. */
export const platformOperationsSwitchSchema = z.strictObject({ workspace_id: z.uuid(), enabled: z.boolean() })
export type PlatformOperationsSwitch = z.infer<typeof platformOperationsSwitchSchema>

/** The switch as it stands after the call; `changed` is false when it already stood so. */
export const platformOperationsSwitchChangeSchema = platformOperationsSwitchSchema.extend({ changed: z.boolean() })
export type PlatformOperationsSwitchChange = z.infer<typeof platformOperationsSwitchChangeSchema>

export const platformDeletionStateInputSchema = z.strictObject({})

const code = z.string().regex(/^[a-z0-9_]{1,64}$/)

/**
 * How far a customer's deletion request has come: its dates, the checks it waits for and its steps. Codes and dates only: the host, the
 * database, the frozen plan and its digest, a step's intent and evidence, and every typed reason stay in the control plane.
 */
export const platformDeletionStateSchema = z.strictObject({
  deletion: z.strictObject({
    id: z.uuid(), state: tenantDeletionStateSchema,
    requested_at: platformInstantSchema, confirmed_at: platformInstantSchema.nullable(), due_at: platformInstantSchema.nullable(), due_marked_at: platformInstantSchema.nullable(),
    hold_until: platformInstantSchema.nullable(), deleting_at: platformInstantSchema.nullable(), committed_at: platformInstantSchema.nullable(), deleted_at: platformInstantSchema.nullable(),
    withdrawn_at: platformInstantSchema.nullable(), withdrawn_by: z.enum(['customer', 'vendor']).nullable(),
    /** `<step>:<code>`, as the control plane stores it. */
    stuck_at: platformInstantSchema.nullable(), stuck_code: z.string().regex(/^[a-z0-9_:]{1,100}$/).nullable(),
    restore_hold_until: platformInstantSchema.nullable(),
    prechecks: z.strictObject({ blocked_by: code.nullable(), checks: z.array(z.strictObject({ code, ok: z.boolean() })) }),
    steps: z.array(tenantDeletionStepRowSchema.pick({ step: true, state: true, attempts: true, failures: true }).extend({
      started_at: platformInstantSchema.nullable(), finished_at: platformInstantSchema.nullable(), next_attempt_at: platformInstantSchema.nullable(), error_code: code.nullable(),
    })),
  }).nullable(),
})
export type PlatformDeletionState = z.infer<typeof platformDeletionStateSchema>

/** Extend the expiry the operator observed; a changed expiry is refused rather than extended twice. */
export const platformDemoExtendInputSchema = z.strictObject({
  hours: z.int().min(1).max(24), expected_expires_at: platformInstantSchema, reason: platformReasonSchema,
})
export type PlatformDemoExtendInput = z.infer<typeof platformDemoExtendInputSchema>

/** End a demo and optionally release its cooldown. The confirmation always repeats the target slug. */
export const platformDemoDropInputSchema = z.strictObject({
  confirm_slug: z.string().regex(/^demo-[a-f0-9]{12}$/), clear_cooldown: z.boolean().default(false), reason: platformReasonSchema,
})
export type PlatformDemoDropInput = z.infer<typeof platformDemoDropInputSchema>

/** `dropped` means cleanup was requested; the worker still has to remove the database and files. */
export const platformDemoActionSchema = z.strictObject({
  slug: z.string(), outcome: z.enum(['extended', 'dropped', 'cooldown_cleared', 'already_ended']), expires_at: platformInstantSchema.nullable(),
})
export type PlatformDemoAction = z.infer<typeof platformDemoActionSchema>
