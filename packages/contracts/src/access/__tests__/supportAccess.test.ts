import { describe, expect, it } from 'vitest'
import { SupportAccessPatchSchema, SupportAccessSchema } from '..'

describe('support access contracts', () => {
  it('carries the tenant-wide and approval switches and the version a change names', () => {
    expect(SupportAccessSchema.parse({ support_access_enabled: true, approval_settings: false, version: 'p1-v7' })).toEqual({ support_access_enabled: true, approval_settings: false, version: 'p1-v7' })
    for (const body of [{ support_access_enabled: 'on', approval_settings: false, version: 'p1-v7' }, { version: 'p1-v7' }, { support_access_enabled: true, approval_settings: 'on', version: 'p1-v7' }, { support_access_enabled: true, approval_settings: true, version: '' }]) {
      expect(SupportAccessSchema.safeParse(body).success).toBe(false)
    }
  })

  it('requires an explicit general switch rather than guessing it', () => {
    expect(SupportAccessSchema.safeParse({ approval_settings: false, version: 'p1-v7' }).success).toBe(false)
    expect(SupportAccessPatchSchema.safeParse({ approval_settings: false, expected_version: 'p1-v7' }).success).toBe(false)
  })

  it('changes the switch with a version and nothing else', () => {
    expect(SupportAccessPatchSchema.safeParse({ support_access_enabled: true, approval_settings: true, expected_version: 'p1-v7' }).success).toBe(true)
    for (const body of [{ support_access_enabled: true, approval_settings: true }, { expected_version: 'p1-v7' }, { support_access_enabled: true, approval_settings: true, expected_version: 'p1-v7', extra: 1 }]) {
      expect(SupportAccessPatchSchema.safeParse(body).success).toBe(false)
    }
  })
})
