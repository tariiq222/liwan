import { z } from 'zod'
import { tenantBindingSchema } from '@liwan/commercial-contracts/shared'

const positive = z.number().int().positive().max(Number.MAX_SAFE_INTEGER)
const uuid = z.uuid().refine(value => value === value.toLowerCase())
const digest = z.string().regex(/^[a-f0-9]{64}$/)
const instant = z.string().regex(/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$/).refine(value => {
  const time = Date.parse(value)
  return Number.isFinite(time) && new Date(time).toISOString().replace('.000Z', 'Z') === value
})
export const foundingExecutionBindingSchema = z.strictObject({
  subscription_id: positive, source_revision: positive, job_id: uuid, request_id: uuid, control_tenant_id: uuid, attempt_id: uuid,
  fence: positive, payload_digest: digest, founding_digest: digest, database: tenantBindingSchema.shape.database,
  filestore: tenantBindingSchema.shape.filestore,
  host: z.string().max(253).regex(/^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$/),
})
export const foundingExecutionGrantSchema = z.strictObject({ execution_id: uuid, generation: positive, deadline_at: instant.nullable() })
export const foundingClosureSchema = z.strictObject({ host_closed: z.literal(true), route_disabled: z.literal(true), receipt_id: uuid })
export const foundingExecutionStateSchema = z.enum(['issued', 'consumed', 'publishing', 'delivered', 'confirmed', 'closing', 'closed'])
const common = { binding: foundingExecutionBindingSchema, grant: foundingExecutionGrantSchema }
export const foundingExecutionRequestSchema = z.discriminatedUnion('action', [
  z.strictObject({ action: z.literal('issue'), binding: common.binding }),
  ...(['consume', 'publish', 'confirm', 'status', 'abort'] as const).map(action => z.strictObject({ action: z.literal(action), ...common })),
  z.strictObject({ action: z.literal('deliver'), ...common, workspace_url: z.string() }),
  z.strictObject({ action: z.literal('close'), ...common, closure: foundingClosureSchema }),
]).refine(value => value.action !== 'deliver' || value.workspace_url === `https://${value.binding.host}`)
export const foundingExecutionReplySchema = z.union([
  z.strictObject({ ok: z.literal(true), ...common, state: foundingExecutionStateSchema }),
  z.strictObject({ ok: z.literal(false), reason: z.enum(['refused', 'expired', 'conflict', 'terminal']) }),
])
export type FoundingExecutionBinding = Readonly<z.infer<typeof foundingExecutionBindingSchema>>
export type FoundingExecutionGrant = Readonly<z.infer<typeof foundingExecutionGrantSchema>>
export type FoundingExecutionRequest = z.infer<typeof foundingExecutionRequestSchema>
export type FoundingExecutionReply = z.infer<typeof foundingExecutionReplySchema>
export type FoundingExecutionState = z.infer<typeof foundingExecutionStateSchema>
export type FoundingExecutionClosure = z.infer<typeof foundingClosureSchema>
export type FoundingExecutionProof = Readonly<{ binding: FoundingExecutionBinding; grant: FoundingExecutionGrant }>
export const sameExecutionBinding = (left: FoundingExecutionBinding, right: FoundingExecutionBinding): boolean =>
  (Object.keys(foundingExecutionBindingSchema.shape) as (keyof FoundingExecutionBinding)[]).every(key => left[key] === right[key])
export const sameExecutionGrant = (left: FoundingExecutionGrant, right: FoundingExecutionGrant): boolean =>
  left.execution_id === right.execution_id && left.generation === right.generation && left.deadline_at === right.deadline_at

/** Even a syntactically valid response cannot authorize another binding, generation or operation. Issue replay may report terminal state. */
export function validateFoundingExecutionReply(request: FoundingExecutionRequest, raw: unknown): FoundingExecutionReply {
  const reply = foundingExecutionReplySchema.parse(raw)
  if (!reply.ok) return reply
  const states: Record<FoundingExecutionRequest['action'], readonly FoundingExecutionState[]> = {
    issue: foundingExecutionStateSchema.options, status: foundingExecutionStateSchema.options, consume: ['consumed'],
    publish: ['publishing'], deliver: ['delivered'], confirm: ['confirmed'], abort: ['closing', 'closed'], close: ['closed'],
  }
  if (!sameExecutionBinding(request.binding, reply.binding) || ('grant' in request && !sameExecutionGrant(request.grant, reply.grant))
    || !states[request.action].includes(reply.state)) throw Error('invalid_body')
  return reply
}
