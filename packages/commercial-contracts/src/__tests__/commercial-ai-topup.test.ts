import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { catalogApplicationsFromSolution } from '../commercial/catalog.js'
import { compileEntitlements } from '../commercial/entitlements.js'
import { AI_ALLOWANCE_MONTHLY_KEY, AI_ALLOWANCE_TRIAL_KEY, AI_BALANCE_GRANTED_KEY, AI_UNITS_MAX, aiBillingSettingsInputSchema, aiBillingSettingsSchema, aiEntitlementFeatures, aiTopupRequestSchema, sarMinorToAiUnits } from '../commercial/ai-topup.js'
import type { CapacityMap, CatalogRelease } from '../commercial/types.js'

const err = (f: () => unknown) => { try { f() } catch (e) { return (e as { code: string }).code } return 'none' }

const settings = { topup_amounts_minor: [2500, 5000, 10000, 25000, 50000], topup_minimum_minor: 2500, usd_rate: '3.75', trial_allowance_minor: 500, monthly_allowance_minor: 0 }

describe('sarMinorToAiUnits', () => {
  it('is exact and rounds down', () => {
    expect(sarMinorToAiUnits(2500, '3.75')).toBe(666_666) // 6.666... USD
    expect(sarMinorToAiUnits(500, '3.75')).toBe(133_333)
    expect(sarMinorToAiUnits(375, '3.75')).toBe(100_000) // exactly 1 USD
    expect(sarMinorToAiUnits(50000, '3.75')).toBe(13_333_333)
    expect(sarMinorToAiUnits(0, '3.75')).toBe(0)
  })
  it('honours a six-decimal rate without float drift', () => {
    expect(sarMinorToAiUnits(100, '1')).toBe(100_000)
    expect(sarMinorToAiUnits(99, '3.333333')).toBe(Math.floor((99 * 1000 * 1_000_000) / 3_333_333))
    expect(sarMinorToAiUnits(1, '3.75')).toBe(266) // 0.00266 USD
  })
  it('refuses bad input and a total outside the delivered range', () => {
    expect(err(() => sarMinorToAiUnits(-1, '3.75'))).toBe('invalid_quantity')
    expect(err(() => sarMinorToAiUnits(1.5, '3.75'))).toBe('invalid_quantity')
    expect(err(() => sarMinorToAiUnits(100, '0'))).toBe('invalid')
    expect(err(() => sarMinorToAiUnits(100, '3.75e1'))).toBe('invalid')
    expect(err(() => sarMinorToAiUnits(100_000_000, '0.01'))).toBe('ai_balance_limit_exceeded')
  })
})

describe('AI billing settings', () => {
  it('accepts the seed', () => { expect(aiBillingSettingsSchema.safeParse(settings).success).toBe(true) })
  it('refuses unsorted or duplicate amounts, an amount under the minimum, a bad rate and unknown fields', () => {
    expect(aiBillingSettingsSchema.safeParse({ ...settings, topup_amounts_minor: [5000, 2500] }).success).toBe(false)
    expect(aiBillingSettingsSchema.safeParse({ ...settings, topup_amounts_minor: [2500, 2500] }).success).toBe(false)
    expect(aiBillingSettingsSchema.safeParse({ ...settings, topup_amounts_minor: [1000, 2500] }).success).toBe(false)
    expect(aiBillingSettingsSchema.safeParse({ ...settings, topup_amounts_minor: [] }).success).toBe(false)
    expect(aiBillingSettingsSchema.safeParse({ ...settings, usd_rate: 3.75 }).success).toBe(false)
    expect(aiBillingSettingsSchema.safeParse({ ...settings, usd_rate: '0.000000' }).success).toBe(false)
    expect(aiBillingSettingsSchema.safeParse({ ...settings, extra: 1 }).success).toBe(false)
    expect(aiBillingSettingsSchema.safeParse({ ...settings, monthly_allowance_minor: -1 }).success).toBe(false)
  })
  it('the input needs a reason and allows partial fields', () => {
    expect(aiBillingSettingsInputSchema.safeParse({ usd_rate: '3.80', reason: 'Rate change' }).success).toBe(true)
    expect(aiBillingSettingsInputSchema.safeParse({ usd_rate: '3.80' }).success).toBe(false)
  })
})

describe('AI top-up order', () => {
  it('a tenant orders an amount and never sets the units or the rate', () => {
    const order = { amount_minor: 2500, expected_subscription_revision: 3, idempotency_key: '00000000-0000-4000-8000-000000000007' }
    expect(aiTopupRequestSchema.parse(order)).toEqual(order)
    for (const change of [{ amount_minor: 0 }, { amount_minor: 25.5 }, { units: 5 }, { usd_rate: '3.75' }, { idempotency_key: 'k' }])
      expect(aiTopupRequestSchema.safeParse({ ...order, ...change }).success).toBe(false)
  })
})

describe('AI entitlement keys', () => {
  it('delivers the three keys and refuses values outside the delivered range', () => {
    expect(aiEntitlementFeatures({ granted_units: 7, trial_units: 3, monthly_units: 0 }))
      .toEqual({ [AI_BALANCE_GRANTED_KEY]: 7, [AI_ALLOWANCE_TRIAL_KEY]: 3, [AI_ALLOWANCE_MONTHLY_KEY]: 0 })
    expect(err(() => aiEntitlementFeatures({ granted_units: AI_UNITS_MAX + 1, trial_units: 0, monthly_units: 0 }))).toBe('ai_balance_limit_exceeded')
    expect(err(() => aiEntitlementFeatures({ granted_units: -1, trial_units: 0, monthly_units: 0 }))).toBe('ai_balance_limit_exceeded')
  })
  const solution = JSON.parse(readFileSync(new URL('../../../../deploy/catalog/solutions/platform_v5.json', import.meta.url), 'utf8'))
  const release: CatalogRelease = { id: '00000000-0000-4000-8000-000000000001', version: 'v1', source_digest: 'a'.repeat(64), artifact_digest: 'b'.repeat(64), applications: catalogApplicationsFromSolution(solution, 'v1') }
  const CATALOG_LIMITS = { 'ai.messages.monthly': 500, 'ai.tokens.monthly': 2500000, 'ai.assist.monthly': 100, 'ai.tool_calls.per_run': 8, 'ai.output_tokens.per_run': 2000 }
  const compile = (limits: CapacityMap) =>
    compileEntitlements({ release, apps: [], quantities: { users: 5, storage_mb: 0, extra_branches: 0 }, limits: { ...CATALOG_LIMITS, ...limits } })
  it('no limit that is set may be one of them, the same refusal as users.limit', () => {
    expect(compile({}).features).toMatchObject(CATALOG_LIMITS)
    for (const key of [AI_BALANCE_GRANTED_KEY, AI_ALLOWANCE_TRIAL_KEY, AI_ALLOWANCE_MONTHLY_KEY, 'users.limit'])
      expect(() => compile({ [key]: 1 })).toThrowError(expect.objectContaining({ code: 'platform_limit_derived', field: 'limits' }))
  })
})
