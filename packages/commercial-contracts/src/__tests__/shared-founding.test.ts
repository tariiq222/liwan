import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { FOUNDING_SKIPPABLE, sharedJobSchema, sharedObservationSchema } from '../shared/provisioning'

const binding = { tenantId: 't1', database: 'db_t1', filestore: 'db_t1', registryRevision: 1 }
const requestId = '11111111-1111-4111-8111-111111111111'

describe('the founding digest of a shared provision job', () => {
  const provision = {
    schemaVersion: 1, requestId, operation: 'provision', binding,
    catalog: { version: 'v1', tier: 'core', sourceSha256: 'a'.repeat(64) },
    policy: { schema_version: 1, channel: 'control_plane', modules: ['liwan_core'], features: { 'users.limit': null, 'storage.limit_mb': null } },
  }

  it('is optional, and a job without it parses to exactly what it was', () => {
    expect(JSON.stringify(sharedJobSchema.parse(provision))).toBe(JSON.stringify({ schemaVersion: 1, requestId, binding, operation: 'provision', catalog: provision.catalog, policy: provision.policy }))
    expect(sharedJobSchema.parse({ ...provision, foundingSha256: 'b'.repeat(64) })).toEqual({ ...provision, foundingSha256: 'b'.repeat(64) })
  })

  it('is a digest, never the payload, and belongs to a provision only', () => {
    for (const foundingSha256 of [null, 'B'.repeat(64), 'b'.repeat(63), {}]) expect(sharedJobSchema.safeParse({ ...provision, foundingSha256 }).success).toBe(false)
    expect(sharedJobSchema.safeParse({ ...provision, founding: {} }).success).toBe(false)
    expect(sharedJobSchema.safeParse({ schemaVersion: 1, requestId, operation: 'backup', binding, foundingSha256: 'b'.repeat(64) }).success).toBe(false)
  })
})

describe('what an effect reports as skipped', () => {
  const present = { state: 'present', binding, businessKey: 'k', payloadDigest: 'a'.repeat(64), verified: true }

  it('is a list of known names on a present observation, or absent', () => {
    expect(sharedObservationSchema.parse(present)).toEqual(present)
    for (const foundingSkipped of [[], ['logo', 'vatRegistered'], [...FOUNDING_SKIPPABLE]]) expect(sharedObservationSchema.parse({ ...present, foundingSkipped })).toEqual({ ...present, foundingSkipped })
  })

  it('refuses an unknown name, anything that is not a list, and a list on another state', () => {
    for (const foundingSkipped of [['logo', 'supportAccount'], 'logo', null]) expect(sharedObservationSchema.safeParse({ ...present, foundingSkipped }).success).toBe(false)
    expect(sharedObservationSchema.safeParse({ state: 'partial', foundingSkipped: [] }).success).toBe(false)
  })

  it('has exactly the names of FOUNDING_SKIPPABLE in the effect schema, in its order', () => {
    const source = readFileSync(new URL('../../../../tools/shared_saas_lifecycle/effect_schema.py', import.meta.url), 'utf8')
    const block = /^_FOUNDING_PROFILE = \{[\s\S]*?^FOUNDING_SKIPPABLE = \(\*_FOUNDING_PROFILE, .*\)$/m.exec(source)
    expect([...block![0].matchAll(/'([A-Za-z0-9]+)'/g)].map(match => match[1])).toEqual([...FOUNDING_SKIPPABLE])
  })
})
