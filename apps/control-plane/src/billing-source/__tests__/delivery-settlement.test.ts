import { randomUUID } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import { sharedReconfigureJobSchema, type SharedReconfigureJob } from '@liwan/commercial-contracts/shared'
import { RETIRED_BASE_FEATURES, settlementOf } from '../delivery-settlement.js'

const previous = randomUUID(), target = randomUUID(), digest = 'd'.repeat(64), postTrialDigest = 'c'.repeat(64)
const features = { 'users.limit': 3, 'inbox.enabled': true, 'inbox.channels': null, 'crm.enabled': false }
const jobFrom = (previousRevision: string | null, over: Partial<SharedReconfigureJob['authority']> = {}) => sharedReconfigureJobSchema.parse({
  schemaVersion: 1, operation: 'reconfigure', requestId: randomUUID(), controlTenantId: randomUUID(), host: 'a.example.test',
  binding: { tenantId: 'a', database: 'db_a', filestore: 'db_a', registryRevision: 1 },
  authority: { order_id: randomUUID(), operation_id: randomUUID(), previous_revision_id: previousRevision, target_revision_id: target,
    entitlement: { modules: ['liwan_core', 'liwan_inbox'], features: { ...features, 'ai.balance.granted': 0, 'documents.enabled': true, 'operations.enabled': true }, digest, compiler_version: 1 },
    branches: { apply: [], archive: [] }, trial_ends_at: null, commercial_valid_until: null, commercial_valid_until_revision: 4, ...over },
})
/** The tenant after the whole target landed: it grew an AI balance and a closed feature since, and stores no retired base feature. */
const landed = { commercial_revision_id: target, commercial_digest: digest, status: 'active' as const, commercial_valid_until: null, commercial_valid_until_revision: 4, commercial_expiry_supported: true,
  trial_ends_at: null, branches: [], modules: ['liwan_core', 'liwan_crm', 'liwan_inbox'], features: { ...features, 'ai.balance.granted': 900, 'hr.enabled': false } }

describe('retired base features', () => {
  it('are the ones the subscription effect drops', () => {
    const effect = readFileSync(join(import.meta.dirname, '../../../../../tools/shared_saas_lifecycle/subscription_effect.py'), 'utf8')
    const dropped = [.../^RETIRED_BASE_FEATURES = \(([^)]+)\)$/m.exec(effect)![1]!.matchAll(/'([a-z_.]+)'/g)].map(match => match[1]!)
    expect(dropped).toEqual(RETIRED_BASE_FEATURES)
  })
})

describe('settlementOf', () => {
  it.each([false, true])('is verified when the tenant runs the whole target, its release applied=%s', applied => {
    expect(settlementOf({ job: jobFrom(previous), applied }, landed)).toBe('verified')
  })

  it.each<[string, object]>([
    ['another digest', { commercial_digest: 'e'.repeat(64) }],
    ['a missing module', { modules: ['liwan_core'] }],
    ['no modules in the observation', { modules: undefined }],
    ['a different feature', { features: { ...landed.features, 'users.limit': 4 } }],
    ['a number where the job has a boolean', { features: { ...landed.features, 'inbox.enabled': 1 } }],
    ['a missing feature', { features: { 'users.limit': 3, 'inbox.enabled': true, 'inbox.channels': null } }],
    ['no features in the observation', { features: undefined }],
    ['an expiry date', { commercial_valid_until: '2027-02-01' }],
    ['another expiry revision', { commercial_valid_until_revision: 3 }],
    ['no expiry revision in the observation', { commercial_valid_until_revision: undefined }],
    ['a trial that was not cleared', { trial_ends_at: '2027-02-01T00:00:00Z' }],
    ['another revision', { commercial_revision_id: randomUUID() }],
    ['no revision although one ran before', { commercial_revision_id: null, commercial_digest: null }],
  ])('still needs the operator with %s', (_what, over) => {
    for (const applied of [false, true]) expect(settlementOf({ job: jobFrom(previous), applied }, { ...landed, ...over })).toBe('still_needs_intervention')
  })

  it('asks no expiry of a tenant that cannot store one, as long as the job sets no date', () => {
    const old = { ...landed, commercial_expiry_supported: false, commercial_valid_until_revision: 0 }
    expect(settlementOf({ job: jobFrom(previous), applied: false }, old)).toBe('verified')
    expect(settlementOf({ job: jobFrom(previous, { commercial_valid_until: '2027-02-01' }), applied: false }, old)).toBe('still_needs_intervention')
    // Not said is not the same as not supported.
    expect(settlementOf({ job: jobFrom(previous), applied: false }, { ...old, commercial_expiry_supported: undefined })).toBe('still_needs_intervention')
  })

  it('leaves a delivery with a trial, before and after its end, or with branches to the operator: this source sends none', () => {
    const trial = { trial_ends_at: '2026-12-01T00:00:00Z', post_trial_features: features, post_trial_modules: ['liwan_core'], post_trial_digest: postTrialDigest }
    const branch = { branches: { apply: [{ branch_id: randomUUID(), name: 'Jeddah' }], archive: [] } }
    for (const seen of [{ trial_ends_at: trial.trial_ends_at }, { trial_ends_at: null, commercial_digest: postTrialDigest }, {}]) {
      expect(settlementOf({ job: jobFrom(previous, trial), applied: false }, { ...landed, ...seen })).toBe('still_needs_intervention')
    }
    expect(settlementOf({ job: jobFrom(previous, branch), applied: false }, landed)).toBe('still_needs_intervention')
  })

  it('was not applied while the tenant runs the revision before, unless its release is recorded as applied', () => {
    const observed = { ...landed, commercial_revision_id: previous, commercial_digest: 'e'.repeat(64) }
    expect(settlementOf({ job: jobFrom(previous), applied: false }, observed)).toBe('not_applied')
    expect(settlementOf({ job: jobFrom(previous), applied: true }, observed)).toBe('still_needs_intervention')
  })

  it('was not applied in a workspace that never ran a revision', () => {
    expect(settlementOf({ job: jobFrom(null), applied: false }, { ...landed, commercial_revision_id: null, commercial_digest: null })).toBe('not_applied')
  })
})
