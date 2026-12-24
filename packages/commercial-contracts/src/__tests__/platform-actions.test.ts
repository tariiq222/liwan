import { randomUUID } from 'node:crypto'
import { describe, expect, it } from 'vitest'
import {
  platformDeletionStateInputSchema, platformDeletionStateSchema, platformOperationAbandonInputSchema, platformOperationActionSchema, platformOperationRecoverInputSchema,
  platformOperationsSwitchChangeSchema, platformOperationsSwitchInputSchema, platformOperationsSwitchSchema, platformOperationsSwitchSetInputSchema,
  platformSuspensionChangeInputSchema, platformSuspensionChangeSchema, platformSuspensionInputSchema, platformSuspensionSchema,
} from '../platform/index'

describe('platform action contracts', () => {
  const at = '2026-12-23T09:00:00.000Z'

  it.each([
    ['recover', platformOperationRecoverInputSchema, {}], ['abandon', platformOperationAbandonInputSchema, { confirm_operation_id: randomUUID() }], ['suspend and resume', platformSuspensionChangeInputSchema, {}],
    ['set the operations switch', platformOperationsSwitchSetInputSchema, { enabled: false }],
  ] as const)('%s takes a trimmed reason of 3 to 1000 characters and nothing it does not name', (_name, schema, rest) => {
    expect(schema.parse({ ...rest, reason: '  Checked on the host  ' }).reason).toBe('Checked on the host')
    for (const reason of [undefined, '', '  a  ', 'x'.repeat(1001)]) expect(schema.safeParse({ ...rest, reason }).success).toBe(false)
    expect(schema.safeParse({ ...rest, reason: 'Checked on the host', tenant_id: randomUUID() }).success).toBe(false)
  })

  it('abandon needs the operation id repeated as a uuid', () => {
    expect(platformOperationAbandonInputSchema.safeParse({ reason: 'Checked on the host' }).success).toBe(false)
    expect(platformOperationAbandonInputSchema.safeParse({ reason: 'Checked on the host', confirm_operation_id: 'yes' }).success).toBe(false)
  })

  it('the reads take no input', () => {
    for (const schema of [platformSuspensionInputSchema, platformDeletionStateInputSchema, platformOperationsSwitchInputSchema]) {
      expect(schema.safeParse({}).success).toBe(true)
      expect(schema.safeParse({ reason: 'none' }).success).toBe(false)
    }
  })

  it('answers a recorded request as pending', () => {
    const answer = { operation_id: randomUUID(), state: 'pending', replay: false }
    expect(platformOperationActionSchema.parse(answer)).toEqual(answer)
    expect(platformOperationActionSchema.safeParse({ ...answer, state: 'verified' }).success).toBe(false)
    expect(platformOperationActionSchema.safeParse({ ...answer, job_id: answer.operation_id }).success).toBe(false)
  })

  it('carries a suspension, a workspace without a status included, and says whether a call changed it', () => {
    const fresh = { workspace_id: randomUUID(), source: 'billing', status: null, suspension_reason: null }
    expect(platformSuspensionSchema.parse(fresh)).toEqual(fresh)
    expect(platformSuspensionSchema.safeParse({ ...fresh, source: 'other' }).success).toBe(false)
    expect(platformSuspensionChangeSchema.safeParse(fresh).success).toBe(false)
    expect(platformSuspensionChangeSchema.parse({ ...fresh, status: 'suspended', suspension_reason: 'vendor', changed: true }).changed).toBe(true)
  })

  it('carries the operations switch and says whether a call changed it', () => {
    const answer = { workspace_id: randomUUID(), enabled: true }
    expect(platformOperationsSwitchSchema.parse(answer)).toEqual(answer)
    expect(platformOperationsSwitchSchema.safeParse({ ...answer, changed: false }).success).toBe(false)
    expect(platformOperationsSwitchChangeSchema.safeParse(answer).success).toBe(false)
    expect(platformOperationsSwitchChangeSchema.parse({ ...answer, changed: false }).changed).toBe(false)
    expect(platformOperationsSwitchSetInputSchema.safeParse({ enabled: 'yes', reason: 'Checked on the host' }).success).toBe(false)
  })

  it('carries a deletion by dates and codes, and refuses a plan, evidence, an intent or free text', () => {
    const step = { step: 'drop_database', state: 'failed', attempts: 2, failures: 1, started_at: at, finished_at: null, next_attempt_at: at, error_code: 'step_failed' }
    const deletion = {
      id: randomUUID(), state: 'deleting', requested_at: at, confirmed_at: at, due_at: at, due_marked_at: at, hold_until: at, deleting_at: at, committed_at: null, deleted_at: null,
      withdrawn_at: null, withdrawn_by: null, stuck_at: at, stuck_code: 'drop_database:step_failed', restore_hold_until: null,
      prechecks: { blocked_by: 'no_shared_job', checks: [{ code: 'no_shared_job', ok: false }] }, steps: [step],
    }
    expect(platformDeletionStateSchema.parse({ deletion })).toEqual({ deletion })
    expect(platformDeletionStateSchema.parse({ deletion: null })).toEqual({ deletion: null })
    for (const extra of [{ plan: {} }, { plan_digest: 'a'.repeat(64) }, { withdraw_reason: 'typed' }, { requested_by: '7' }]) expect(platformDeletionStateSchema.safeParse({ deletion: { ...deletion, ...extra } }).success).toBe(false)
    for (const extra of [{ evidence: {} }, { intent: 'dry run' }, { error_code: 'could not reach db.internal' }]) expect(platformDeletionStateSchema.safeParse({ deletion: { ...deletion, steps: [{ ...step, ...extra }] } }).success).toBe(false)
  })
})
