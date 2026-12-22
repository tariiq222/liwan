import { describe, expect, it } from 'vitest'
import { MeCommercialSchema, MePlatformSchema, MeSchema } from '../me'

const legacy = {
  id: 1, name: 'Test', login: 'test', email: '', lang: 'ar_001', tz: 'UTC',
  role: 'employee', company: { id: 1, name: 'Institution' }, companies: [{ id: 1, name: 'Institution' }], home_company_id: 1, home_capabilities: [],
  platform: {
    schema_version: 1, policy_revision: 3, is_demo: false, demo_expires_at: null, state: 'active', valid_until: null,
    read_only: false, readable_features: ['pmo.enabled'], writable_features: ['pmo.enabled'],
  },
}

describe('optional commercial metadata compatibility', () => {
  it('accepts old payloads without guessing a mode or enabling self-service', () => {
    const result = MeSchema.parse(legacy)
    expect(result.commercial).toBeUndefined()
    expect(result.platform).toEqual(legacy.platform)
  })

  it.each(['saas', 'non_saas'] as const)('accepts %s with self-service disabled', (mode) => {
    const commercial = { schema_version: 1, mode, self_service_available: false }
    const payload = { ...legacy, commercial }
    expect(MeSchema.parse(payload).commercial).toEqual(commercial)
    expect(MeSchema.parse(payload).capabilities).toEqual([])
  })

  it.each([
    { schema_version: 1, mode: 'government', self_service_available: false },
    { schema_version: 2, mode: 'saas', self_service_available: false },
    { schema_version: 1, mode: 'non_saas', self_service_available: true },
    { schema_version: 1, mode: 'saas', self_service_available: true },
    { schema_version: 1, mode: 'saas', self_service_available: 'false' },
    { schema_version: 1, mode: 'saas' },
    { schema_version: 1, mode: 'saas', self_service_available: false, billing_token: 'forbidden' },
    null,
  ])('rejects unsupported or unsafe commercial shape: %j', (commercial) => {
    expect(MeCommercialSchema.safeParse(commercial).success).toBe(false)
    expect(MeSchema.safeParse({ ...legacy, commercial }).success).toBe(false)
  })

  it('keeps platform v1 strict and unchanged', () => {
    expect(MePlatformSchema.parse(legacy.platform)).toEqual(legacy.platform)
    expect(MePlatformSchema.safeParse({ ...legacy.platform, commercial_mode: 'saas' }).success).toBe(false)
  })

  it.each(['is_demo', 'demo_expires_at'] as const)('rejects a platform without %s', (key) => {
    const { [key]: _omitted, ...platform } = legacy.platform
    expect(MePlatformSchema.safeParse(platform).success).toBe(false)
    expect(MeSchema.safeParse({ ...legacy, platform }).success).toBe(false)
  })

  it('parses an expired demo platform', () => {
    const platform = { ...legacy.platform, is_demo: true, demo_expires_at: '2026-12-22T10:00:00Z', state: 'demo_expired' }
    expect(MePlatformSchema.parse(platform)).toEqual(platform)
    expect(MeSchema.parse({ ...legacy, platform }).platform).toEqual(platform)
  })
})
