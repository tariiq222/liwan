import { describe, expect, it } from 'vitest'
import type { PoolClient } from 'pg'
import { BUSINESS_TIME_ZONE } from '@liwan/commercial-contracts'
import { loadSignupOffer } from './offer.js'

const PLAN_ID = '00000000-0000-4000-8000-000000000010'
const PLAN_REV_ID = '00000000-0000-4000-8000-000000000011'
const POLICY_ID = '00000000-0000-4000-8000-000000000012'
const RELEASE_ID = '00000000-0000-4000-8000-000000000013'
const BUNDLE_CRM_ID = '00000000-0000-4000-8000-000000000021'
const BUNDLE_HR_ID = '00000000-0000-4000-8000-000000000022'
const DIGEST = 'a'.repeat(64)
const CREATED_AT = '2026-10-01T00:00:00Z'

const money = (minor: number, currency = 'SAR', exponent = 2) => ({ minor, currency, exponent })
const monthly = (minor: number) => ({ cadence: { unit: 'month', count: 1 }, amount: money(minor) })
const annual = (minor: number) => ({ cadence: { unit: 'year', count: 1 }, amount: money(minor) })

function makeClient(opts: {
  planPrices: unknown[]
  crmPrices: unknown[]
  hrPrices: unknown[]
}): Pick<PoolClient, 'query'> {
  const planRow = {
    id: PLAN_REV_ID,
    plan_id: PLAN_ID,
    version: 1,
    edit_revision: 1,
    name: 'Liwan Starter',
    status: 'published',
    available: true,
    audience: { kind: 'public' },
    prices: opts.planPrices,
    term_months: 1,
    platform_limits: {},
    included_bundle_revision_ids: [],
    optional_bundle_revision_ids: [BUNDLE_CRM_ID, BUNDLE_HR_ID],
    included_extra_branches: 0,
    extra_branch_prices: [],
    extra_branches_limit: null,
    included_users: 5,
    included_storage_mb: 10240,
    storage_step_mb: 10240,
    storage_step_threshold_mb: 102400,
    storage_large_step_mb: 51200,
    user_prices: [],
    storage_prices: [],
    policy_revision_id: POLICY_ID,
    currency: 'SAR',
    trial_days: 14,
    grace_days: 7,
    auto_suspend: true,
    auto_renew_allowed: true,
    content_digest: DIGEST,
    validated_digest: DIGEST,
    customer_count: 0,
    created_at: CREATED_AT,
    published_at: CREATED_AT,
    _policy_id: POLICY_ID,
    _policy_timezone: BUSINESS_TIME_ZONE,
    _policy_rounding: 'half_up_per_line',
    _policy_tax_kind: 'none',
    _policy_tax_rate_bps: 0,
    _policy_currency: 'SAR',
  }

  const bundleRows = [
    {
      id: BUNDLE_CRM_ID,
      bundle_id: '00000000-0000-4000-8000-000000000031',
      version: 1,
      edit_revision: 1,
      name: 'CRM',
      description: '',
      status: 'published',
      available: true,
      audience: { kind: 'public' },
      catalog_release_id: RELEASE_ID,
      selections: [{ app_id: 'crm', feature_keys: ['crm.enabled'] }],
      domain_limits: {},
      prices: opts.crmPrices,
      content_digest: DIGEST,
      validated_digest: DIGEST,
      customer_count: 0,
      created_at: CREATED_AT,
      published_at: CREATED_AT,
    },
    {
      id: BUNDLE_HR_ID,
      bundle_id: '00000000-0000-4000-8000-000000000032',
      version: 1,
      edit_revision: 1,
      name: 'HR',
      description: '',
      status: 'published',
      available: true,
      audience: { kind: 'public' },
      catalog_release_id: RELEASE_ID,
      selections: [{ app_id: 'hr', feature_keys: ['hr.enabled'] }],
      domain_limits: {},
      prices: opts.hrPrices,
      content_digest: DIGEST,
      validated_digest: DIGEST,
      customer_count: 0,
      created_at: CREATED_AT,
      published_at: CREATED_AT,
    },
  ]

  const releaseRow = {
    id: RELEASE_ID,
    catalog_version: '2026.1',
    source_digest: DIGEST,
    artifact_digest: DIGEST,
    base_modules: ['liwan_core', 'liwan_platform', 'liwan_api'],
    applications: [
      {
        id: 'crm',
        name_ar: 'المبيعات',
        name_en: 'CRM',
        selectable: true,
        sellable: true,
        modules: ['liwan_crm'],
        requires_apps: [],
        conflicts_with_apps: [],
        features: [{ key: 'crm.enabled', kind: 'boolean', selectable: true, requires: [], enforcement_refs: [] }],
      },
      {
        id: 'hr',
        name_ar: 'الموارد البشرية',
        name_en: 'HR',
        selectable: true,
        sellable: true,
        modules: ['liwan_hr'],
        requires_apps: [],
        conflicts_with_apps: [],
        features: [{ key: 'hr.enabled', kind: 'boolean', selectable: true, requires: [], enforcement_refs: [] }],
      },
    ],
    created_at: CREATED_AT,
  }

  return {
    query: (async (sql: string) => {
      if (sql.includes('FROM plan_revisions')) return { rowCount: 1, rows: [planRow] }
      if (sql.includes('FROM bundle_revisions')) return { rowCount: bundleRows.length, rows: bundleRows }
      if (sql.includes('FROM catalog_releases')) return { rowCount: 1, rows: [releaseRow] }
      throw new Error(`unexpected query: ${sql}`)
    }) as PoolClient['query'],
  }
}

describe('loadSignupOffer annual pricing', () => {
  it('omits base_annual_minor and annual_minor when the plan and bundles are monthly-only', async () => {
    const { offer } = await loadSignupOffer(makeClient({
      planPrices: [monthly(19900)],
      crmPrices: [monthly(9900)],
      hrPrices: [monthly(7900)],
    }), PLAN_ID)
    expect(offer.base_monthly_minor).toBe(19900)
    expect(offer).not.toHaveProperty('base_annual_minor')
    expect(offer.apps).toEqual([
      { id: 'crm', name_ar: 'المبيعات', name_en: 'CRM', monthly_minor: 9900, limits: {} },
      { id: 'hr', name_ar: 'الموارد البشرية', name_en: 'HR', monthly_minor: 7900, limits: {} },
    ])
  })

  it('includes base_annual_minor and every app annual_minor when plan and all optional bundles have annual prices', async () => {
    const { offer } = await loadSignupOffer(makeClient({
      planPrices: [monthly(19900), annual(199000)],
      crmPrices: [monthly(9900), annual(99000)],
      hrPrices: [monthly(7900), annual(0)],
    }), PLAN_ID)
    expect(offer.base_annual_minor).toBe(199000)
    expect(offer.apps).toEqual([
      { id: 'crm', name_ar: 'المبيعات', name_en: 'CRM', monthly_minor: 9900, annual_minor: 99000, limits: {} },
      { id: 'hr', name_ar: 'الموارد البشرية', name_en: 'HR', monthly_minor: 7900, annual_minor: 0, limits: {} },
    ])
  })

  it('omits all annual prices when any optional bundle lacks an annual price', async () => {
    const { offer } = await loadSignupOffer(makeClient({
      planPrices: [monthly(19900), annual(199000)],
      crmPrices: [monthly(9900), annual(99000)],
      hrPrices: [monthly(7900)],
    }), PLAN_ID)
    expect(offer).not.toHaveProperty('base_annual_minor')
    expect(offer.apps.every(app => app.annual_minor === undefined)).toBe(true)
  })

  it('omits all annual prices when the plan lacks an annual price even if all optional bundles have one', async () => {
    const { offer } = await loadSignupOffer(makeClient({
      planPrices: [monthly(19900)],
      crmPrices: [monthly(9900), annual(99000)],
      hrPrices: [monthly(7900), annual(79000)],
    }), PLAN_ID)
    expect(offer).not.toHaveProperty('base_annual_minor')
    expect(offer.apps.every(app => app.annual_minor === undefined)).toBe(true)
  })
})
