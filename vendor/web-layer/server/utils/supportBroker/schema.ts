import { z } from 'zod'
import { platformActorSubjectSchema, platformIssuerSchema } from '@liwan/commercial-contracts/platform'
import { supportEntryClaimsSchema } from '@liwan/commercial-contracts/support-entry'

const uuid = z.string().regex(/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/)
const employee = supportEntryClaimsSchema.shape.employee.shape
export const principalSchema = z.strictObject({
  actor_user_id: employee.id, actor_subject: platformActorSubjectSchema,
  employee_name: employee.name, staff_grant: z.string().regex(/^[0-9a-f]{64}$/),
})
export type Principal = z.infer<typeof principalSchema>
export const issueSchema = z.strictObject({ workspace_id: uuid, reason: z.string().trim().min(1).max(500).regex(/^[^\u0000-\u001f\u007f-\u009f]*$/) })
export const checkSchema = z.strictObject({ entry_id: uuid, workspace_id: uuid, database: z.string().regex(/^[A-Za-z0-9_][A-Za-z0-9_.-]{0,62}$/) })
export const pinSchema = z.strictObject({
  entry_id: uuid, workspace_id: uuid, host: z.string().max(253).regex(/^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$/),
  database: checkSchema.shape.database, grant_id: uuid,
})
export const issuedSchema = pinSchema.extend({ token: z.string().min(1).max(2048), expires_at: z.int().nonnegative() })
export const issuerSchema = platformIssuerSchema
export function denied(): never { throw new Error('support_denied') }
