const subject = 'a9e00877-ec70-45ec-a031-e667fbd97394'
import { randomUUID } from 'node:crypto'
import { describe, expect, it } from 'vitest'
import { PLATFORM_CAPABILITIES, platformActorGrantSchema, platformAuditEventSchema, platformDeletionWithdrawInputSchema, platformRequestEnvelopeSchema } from '../platform/index'

describe('platform contract', () => {
  it('lists the independently grantable platform capabilities', () => {
    expect([...PLATFORM_CAPABILITIES]).toEqual(['workspaces.read', 'workspaces.suspend', 'workspaces.deletion.withdraw', 'workspaces.admin_contact.manage', 'workspaces.support.enter', 'operations.manage', 'releases.read', 'backups.read', 'backups.start', 'health.read', 'ai_provider.manage', 'audit.read'])
  })

  it('takes an actor id and a JSON object input, and nothing else', () => {
    expect(platformRequestEnvelopeSchema.parse({ actor_user_id: 7, actor_subject: subject, input: { reason: 'x' } })).toEqual({ actor_user_id: 7, actor_subject: subject, input: { reason: 'x' } })
    expect(platformRequestEnvelopeSchema.safeParse({ actor_user_id: 7, actor_subject: subject, input: {}, extra: 1 }).success).toBe(false)
    expect(platformRequestEnvelopeSchema.safeParse({ actor_user_id: 7 }).success).toBe(false)
    expect(platformRequestEnvelopeSchema.safeParse({ actor_user_id: 7, actor_subject: subject, input: [] }).success).toBe(false)
    expect(platformRequestEnvelopeSchema.safeParse({ actor_user_id: 7, actor_subject: subject, input: 'text' }).success).toBe(false)
  })

  it.each([0, -1, 1.5, '7', null, Number.MAX_SAFE_INTEGER + 1])('refuses the actor %s', actor => {
    expect(platformRequestEnvelopeSchema.safeParse({ actor_user_id: actor, input: {} }).success).toBe(false)
  })

  it('shapes a grant and an audit event', () => {
    const grant = { grant_id: randomUUID(), issuer: 'liwan-instance', subject, user_id: 7, capability: 'audit.read', granted_at: '2026-12-21T09:00:00.000Z', granted_by: 'cli:owner', grant_reason: 'Support rota', revoked_at: null, revoked_by: null, revoke_reason: null }
    expect(platformActorGrantSchema.parse(grant).revoked_at).toBeNull()
    expect(platformActorGrantSchema.safeParse({ ...grant, capability: 'everything' }).success).toBe(false)
    const event = { issuer: 'liwan-instance', actor_subject: subject, grant_id: null, id: randomUUID(), actor_user_id: 7, capability: 'workspaces.read', method: 'POST', route: 'workspaces.read', target: null, result: 'refused', status: 403, code: 'forbidden', created_at: '2026-12-21T09:00:00.000Z' }
    expect(platformAuditEventSchema.parse(event).result).toBe('refused')
    expect(platformAuditEventSchema.parse({ ...event, result: 'authorized', status: null, code: null }).status).toBeNull()
    expect(platformAuditEventSchema.safeParse({ ...event, result: 'maybe' }).success).toBe(false)
  })

  it('accepts an explicit support-entry grant and records its audited use', () => {
    const grant = { grant_id: randomUUID(), issuer: 'liwan-instance', subject, user_id: 7, capability: 'workspaces.support.enter', granted_at: '2026-12-28T09:00:00.000Z', granted_by: 'cli:owner', grant_reason: 'Assigned support visit', revoked_at: null, revoked_by: null, revoke_reason: null }
    expect(platformActorGrantSchema.parse(grant).capability).toBe('workspaces.support.enter')
    const event = { issuer: grant.issuer, actor_subject: subject, grant_id: grant.grant_id, id: randomUUID(), actor_user_id: 7, capability: 'workspaces.support.enter', method: 'POST', route: 'workspaces.support.enter', target: 'workspace-123', result: 'authorized', status: null, code: null, created_at: grant.granted_at }
    expect(platformAuditEventSchema.parse(event).target).toBe('workspace-123')
    for (const capability of ['workspaces.support', 'workspaces.support.manage']) {
      expect(platformActorGrantSchema.safeParse({ ...grant, capability }).success).toBe(false)
      expect(platformAuditEventSchema.safeParse({ ...event, capability }).success).toBe(false)
    }
  })

  it('keeps the vendor withdrawal reason bounds', () => {
    expect(platformDeletionWithdrawInputSchema.parse({ reason: '  Customer asked  ' }).reason).toBe('Customer asked')
    expect(platformDeletionWithdrawInputSchema.safeParse({ reason: 'no' }).success).toBe(false)
    expect(platformDeletionWithdrawInputSchema.safeParse({ reason: 'x'.repeat(1001) }).success).toBe(false)
    expect(platformDeletionWithdrawInputSchema.safeParse({ reason: 'valid reason', by: 'vendor' }).success).toBe(false)
  })
})
