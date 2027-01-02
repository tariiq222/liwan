import { describe, expect, it } from 'vitest'
import { SubscriptionEditSchema } from '../index'

describe('subscription contact edit revision', () => {
  it.each(['admin_name', 'admin_login', 'workspace_slug'])('requires a positive revision for %s', (field) => {
    const value = field === 'workspace_slug' ? 'my-company' : field === 'admin_login' ? 'admin@example.com' : 'Admin'
    expect(SubscriptionEditSchema.safeParse({ reason: 'correct', [field]: value }).success).toBe(false)
    for (const expected_revision of [0, -1, true, '1']) expect(SubscriptionEditSchema.safeParse({ reason: 'correct', [field]: value, expected_revision }).success).toBe(false)
    expect(SubscriptionEditSchema.safeParse({ reason: 'correct', [field]: value, expected_revision: 2 }).success).toBe(true)
  })
  it('keeps existing unrelated edits available without a contact revision', () => {
    expect(SubscriptionEditSchema.safeParse({ reason: 'assigned', user_id: 2 }).success).toBe(true)
  })
})
