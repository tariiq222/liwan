import { describe, expect, it } from 'vitest'
import { hostingModelSchema, operationRequestSchema, sharedJobSchema, sharedOnboardingRequestSchema, tenantCreateSchema, vendorCapabilitySchema } from '../index'
import { signServiceRequest, readServiceAssertion, verifyServiceRequest } from '../server'

describe('commercial input contracts', () => {
  it('knows exactly three hosting models and no bare managed', () => {
    expect(hostingModelSchema.options).toEqual(['shared_managed', 'dedicated_managed', 'customer_hosted'])
    expect(hostingModelSchema.safeParse('managed').success).toBe(false)
  })
  it('registers vendor tenants as dedicated or customer-hosted, never shared', () => {
    const base = { name: 'A', commercial_mode: 'saas', inventory_target: 'scratch-a', reason: 'Create' }
    expect(tenantCreateSchema.safeParse({ ...base, hosting_model: 'dedicated_managed' }).success).toBe(true)
    expect(tenantCreateSchema.safeParse({ ...base, hosting_model: 'customer_hosted' }).success).toBe(true)
    expect(tenantCreateSchema.safeParse({ ...base, hosting_model: 'shared_managed' }).success).toBe(false)
    expect(tenantCreateSchema.safeParse({ ...base, hosting_model: 'managed' }).success).toBe(false)
  })
  it('rejects a browser supplied target coordinate or authority', () => {
    expect(tenantCreateSchema.safeParse({ name: 'A', commercial_mode: 'saas', hosting_model: 'dedicated_managed', inventory_target: 'scratch-a', reason: 'Create', host: 'evil' }).success).toBe(false)
    expect(operationRequestSchema.safeParse({ type: 'health', request_id: 'ed71479b-938e-44f5-ae60-12f83bbcb521', reason: 'Check', actor: 9 }).success).toBe(false)
  })

  it('requires a complete entitlement request and forbids unsupported fields', () => {
    const base = { type: 'tenant.entitle', request_id: 'ed71479b-938e-44f5-ae60-12f83bbcb521', reason: 'Approved', expected_revision: 0, features: { 'pmo.enabled': true } }
    expect(operationRequestSchema.safeParse(base).success).toBe(true)
    expect(operationRequestSchema.safeParse({ ...base, expected_revision: undefined }).success).toBe(false)
    expect(operationRequestSchema.safeParse({ ...base, features: { local_policy: true } }).success).toBe(false)
  })

  it('takes exactly the catalog keys in shared onboarding, each one required, and nothing else', () => {
    const base = {
      request_id: '11111111-1111-4111-8111-111111111111', name: 'Acme',
      catalog_version: 'v1', catalog_tier: 'core',
      admin_name: 'Admin', admin_login: 'admin@example.com', slug: 'acme', reason: 'Enroll tenant',
    }
    // The onboarding has one source, the catalog: no second authority has a key here.
    expect(Object.keys(sharedOnboardingRequestSchema.shape)).toEqual(['request_id', 'name', 'catalog_version', 'catalog_tier', 'admin_name', 'admin_login', 'slug', 'reason'])
    const { slug: _slug, ...withoutSlug } = base
    const { catalog_version: _version, ...withoutVersion } = base
    const { catalog_tier: _tier, ...withoutTier } = base
    expect(sharedOnboardingRequestSchema.safeParse(base).success).toBe(true)
    expect(sharedOnboardingRequestSchema.safeParse({ ...base, slug: 'API' }).success).toBe(false)
    expect(sharedOnboardingRequestSchema.safeParse(withoutSlug).success).toBe(false)
    expect(sharedOnboardingRequestSchema.safeParse(withoutVersion).success).toBe(false)
    expect(sharedOnboardingRequestSchema.safeParse(withoutTier).success).toBe(false)
    expect(sharedOnboardingRequestSchema.safeParse({ ...base, extra: 'unexpected' }).success).toBe(false)
    expect(sharedOnboardingRequestSchema.safeParse({ ...base, admin_mobile: '+966555000111' }).success).toBe(false)
  })

  it('gives a provision job exactly its binding, catalog and policy keys, and refuses any other', () => {
    const provision = {
      schemaVersion: 1, requestId: '11111111-1111-4111-8111-111111111111', operation: 'provision',
      binding: { tenantId: 't1', database: 'liwan_scratch_1', filestore: 'liwan_scratch_1', registryRevision: 1 },
      catalog: { version: 'v1', tier: 'core', sourceSha256: 'a'.repeat(64) },
      policy: { schema_version: 1, channel: 'control_plane', modules: ['liwan_core'], features: { 'users.limit': null, 'storage.limit_mb': null } },
    }
    const schema = sharedJobSchema.options[0].shape
    // The policy is the job's only authority: nothing may sit above or inside it.
    expect(Object.keys(schema)).toEqual(['schemaVersion', 'requestId', 'binding', 'operation', 'catalog', 'policy', 'foundingSha256'])
    expect(Object.keys(schema.catalog.shape)).toEqual(['version', 'tier', 'sourceSha256'])
    expect(Object.keys(schema.policy.shape)).toEqual(['schema_version', 'channel', 'modules', 'features'])
    expect(sharedJobSchema.safeParse(provision).success).toBe(true)
    for (const key of ['extra', 'authority']) {
      expect(sharedJobSchema.safeParse({ ...provision, [key]: { schemaVersion: 2 } }).success).toBe(false)
      expect(sharedJobSchema.safeParse({ ...provision, policy: { ...provision.policy, [key]: 1 } }).success).toBe(false)
    }
  })
})

describe('service request signature', () => {
  const key = 'a'.repeat(64)
  const args = { method: 'POST', path: '/v1/tenants?q=one', body: '{"name":"One"}', actor: 17, issuer: 'company-installation', key, timestamp: 1_800_000_000, nonce: 'dc580fb5-3a64-43f6-b998-126591cbf2e0' }

  it('binds method, full path, actor, issuer, nonce, timestamp and exact body', () => {
    const headers = signServiceRequest(args)
    expect(verifyServiceRequest({ ...args, headers, now: 1_800_000_000 })).toEqual({ actor: 17, issuer: args.issuer, nonce: args.nonce, timestamp: args.timestamp })
    for (const change of [{ path: '/v1/tenants?q=two' }, { body: '{"name":"Two"}' }, { method: 'PUT' }, { actor: 18 }, { issuer: 'another' }, { timestamp: 1_800_000_001 }, { nonce: 'another' }]) {
      expect(verifyServiceRequest({ ...args, ...change, headers, now: 1_800_000_000 })).toBeNull()
    }
  })

  it('reads what an assertion claims before the body is known, and refuses a missing, malformed or stale header', () => {
    const headers = signServiceRequest(args), now = args.timestamp
    expect(readServiceAssertion({ headers, now })).toMatchObject({ actor: 17, issuer: args.issuer, nonce: args.nonce, timestamp: now })
    for (const header of Object.keys(headers)) expect(readServiceAssertion({ headers: { ...headers, [header]: undefined }, now }), header).toBeNull()
    expect(readServiceAssertion({ headers: { ...headers, 'x-liwan-signature': 'short' }, now })).toBeNull()
    expect(readServiceAssertion({ headers, now: now + 31 })).toBeNull()
  })

  it('rejects stale signatures and short keys', () => {
    const headers = signServiceRequest(args)
    expect(verifyServiceRequest({ ...args, headers, now: 1_800_000_031 })).toBeNull()
    expect(() => signServiceRequest({ ...args, key: 'short' })).toThrow()
  })
})

const anonKey = 'k'.repeat(40)
describe('anonymous service requests', () => {
  it('signs and verifies an anonymous request only when asked to', () => {
    const headers = signServiceRequest({ method: 'POST', path: '/v1/admin/auth/passkey/options', body: '{}', actor: 'anonymous', anonymous: true, issuer: 'vendor-a', key: anonKey })
    expect(verifyServiceRequest({ method: 'POST', path: '/v1/admin/auth/passkey/options', body: '{}', key: anonKey, headers, anonymous: true })).toMatchObject({ actor: 'anonymous', issuer: 'vendor-a' })
    expect(verifyServiceRequest({ method: 'POST', path: '/v1/admin/auth/passkey/options', body: '{}', key: anonKey, headers })).toBeNull()
  })
  it('refuses anonymous actor without the flag', () => {
    expect(() => signServiceRequest({ method: 'GET', path: '/v1/context', actor: 'anonymous', issuer: 'vendor-a', key: anonKey })).toThrow()
  })
  it('does not accept a numeric actor in anonymous mode', () => {
    const headers = signServiceRequest({ method: 'GET', path: '/v1/context', actor: 7, issuer: 'vendor-a', key: anonKey })
    expect(verifyServiceRequest({ method: 'GET', path: '/v1/context', key: anonKey, headers, anonymous: true })).toBeNull()
  })
  it('knows the accounts capability', () => {
    expect(vendorCapabilitySchema.parse('vendor.accounts.manage')).toBe('vendor.accounts.manage')
    expect(vendorCapabilitySchema.parse('vendor.ai.manage')).toBe('vendor.ai.manage')
  })
})
