import { randomUUID } from 'node:crypto'
import { describe, expect, it } from 'vitest'
import {
  platformAdminLoginChangeInputSchema, platformAdminLoginChangeSchema, platformAdminLoginPreviewInputSchema, platformAdminLoginPreviewSchema,
  platformInvitationResendInputSchema, platformInvitationResendSchema,
} from '../platform/index'

describe('platform admin contact contracts', () => {
  const admin_login = 'manager@example.test', reason = 'The first manager left'

  it.each([['preview', platformAdminLoginPreviewInputSchema, {}], ['change', platformAdminLoginChangeInputSchema, { reason }]] as const)('%s takes an address of up to 100 characters and nothing it does not name', (_name, schema, rest) => {
    expect(schema.parse({ ...rest, admin_login })).toEqual({ ...rest, admin_login })
    for (const bad of [undefined, null, '', 'not an address', `${'a'.repeat(95)}@e.test`]) expect(schema.safeParse({ ...rest, admin_login: bad }).success, String(bad)).toBe(false)
    expect(schema.safeParse({ ...rest, admin_login, dry_run: true }).success).toBe(false)
  })

  it.each([['change', platformAdminLoginChangeInputSchema, { admin_login }], ['resend', platformInvitationResendInputSchema, {}]] as const)('%s takes a trimmed reason of 3 to 1000 characters', (_name, schema, rest) => {
    expect(schema.parse({ ...rest, reason: `  ${reason}  ` }).reason).toBe(reason)
    for (const bad of [undefined, '', '  a  ', 'x'.repeat(1001)]) expect(schema.safeParse({ ...rest, reason: bad }).success).toBe(false)
  })

  it('the preview takes no reason and the resend takes no address and no lifetime', () => {
    expect(platformAdminLoginPreviewInputSchema.safeParse({ admin_login, reason }).success).toBe(false)
    expect(platformInvitationResendInputSchema.safeParse({ reason, admin_login }).success).toBe(false)
    expect(platformInvitationResendInputSchema.safeParse({ reason, ttl_seconds: 300 }).success).toBe(false)
  })

  it('the preview answers a count only', () => {
    expect(platformAdminLoginPreviewSchema.parse({ other_customers_with_address: 0 })).toEqual({ other_customers_with_address: 0 })
    for (const bad of [-1, 1.5, '2']) expect(platformAdminLoginPreviewSchema.safeParse({ other_customers_with_address: bad }).success).toBe(false)
    expect(platformAdminLoginPreviewSchema.safeParse({ other_customers_with_address: 1, customers: [] }).success).toBe(false)
  })

  it('the change answers both addresses, the previous one null when there was none', () => {
    const answer = { admin_login, previous_admin_login: null, deletion_code_invalidated: false }
    expect(platformAdminLoginChangeSchema.parse(answer)).toEqual(answer)
    expect(platformAdminLoginChangeSchema.safeParse({ ...answer, tenant_id: randomUUID() }).success).toBe(false)
  })

  it('the resend answers a queued invitation and never its token', () => {
    const answer = { invitation_id: randomUUID(), expires_at: '2026-12-26T09:00:00.000Z', delivery_status: 'queued' }
    expect(platformInvitationResendSchema.parse(answer)).toEqual(answer)
    expect(platformInvitationResendSchema.safeParse({ ...answer, delivery_status: 'sent' }).success).toBe(false)
    expect(platformInvitationResendSchema.safeParse({ ...answer, token: 'secret' }).success).toBe(false)
  })
})
