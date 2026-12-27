import { describe, expect, it } from 'vitest'
import { SupportAccessPatchSchema, SupportAccessSchema } from '..'

describe('support access contracts', () => {
  it('carries the approval switch and the version a change names', () => {
    expect(SupportAccessSchema.parse({ approval_settings: false, version: 'p1-v7' })).toEqual({ approval_settings: false, version: 'p1-v7' })
    for (const body of [{ version: 'p1-v7' }, { approval_settings: 'on', version: 'p1-v7' }, { approval_settings: true, version: '' }]) {
      expect(SupportAccessSchema.safeParse(body).success).toBe(false)
    }
  })

  it('changes the switch with a version and nothing else', () => {
    expect(SupportAccessPatchSchema.safeParse({ approval_settings: true, expected_version: 'p1-v7' }).success).toBe(true)
    for (const body of [{ approval_settings: true }, { expected_version: 'p1-v7' }, { approval_settings: true, expected_version: 'p1-v7', extra: 1 }]) {
      expect(SupportAccessPatchSchema.safeParse(body).success).toBe(false)
    }
  })
})
