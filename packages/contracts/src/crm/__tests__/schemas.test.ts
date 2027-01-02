import {
  CrmCapabilityKeySchema,
  CrmLostReasonListSchema,
  CrmOpportunityPatchSchema,
  CrmOpportunitySchema,
  CrmOutcomeCreateSchema,
  CrmOutcomeSchema,
  CrmPackageAddSchema,
  CrmPackageSchema,
  CrmStageArchiveSchema,
  CrmStagePatchSchema,
  CrmStageSchema,
  CrmSettingsPatchSchema,
  CrmSettingsSchema,
} from '../index'

describe('CrmCapabilityKeySchema', () => {
  it('accepts exactly the nine CRM capability keys', () => {
    expect(CrmCapabilityKeySchema.options).toEqual([
      'crm.leads.read',
      'crm.leads.work',
      'crm.leads.assign',
      'crm.leads.import',
      'crm.leads.export',
      'crm.discount.approve',
      'crm.settings.read',
      'crm.settings.manage',
      'crm.audit.read',
    ])
  })

  it('rejects a retired or foreign key', () => {
    expect(() => CrmCapabilityKeySchema.parse('crm.records.read')).toThrow()
    expect(() => CrmCapabilityKeySchema.parse('hr.employees.read')).toThrow()
  })
})

const term = (ar: [string, string], en: [string, string], gender: 'm' | 'f') => ({
  ar: { singular: ar[0], plural: ar[1] },
  en: { singular: en[0], plural: en[1] },
  gender,
})

const settings = {
  values: {
    preset: 'phone_packages',
    followup_attempts: 2,
    followup_interval_hours: 24,
    after_attempts: 'lost',
    recycle_enabled: true,
    recycle_after_days: 30,
    recycle_cycles: 1,
    distribution_mode: 'round_robin',
    start_stage_mode: 'auto',
    start_stage_id: null,
    distribution_user_ids: [3],
    visibility: 'own',
    view_log_enabled: false,
    view_log_retention_months: 12,
    discount_allowed: false,
    discount_max_percent: 0,
    price_above_list: 'managers',
    terms: {
      customer: term(['عميل', 'عملاء'], ['customer', 'customers'], 'm'),
      opportunity: term(['فرصة', 'فرص'], ['opportunity', 'opportunities'], 'f'),
      package: term(['باقة', 'باقات'], ['plan', 'plans'], 'f'),
    },
    lead_properties: [
      { key: 'sector', label: 'القطاع', type: 'selection', options: [{ key: 'retail', label: 'تجزئة' }] },
      { key: 'budget', label: 'الميزانية', type: 'float' },
    ],
  },
  distribution_users: [{ id: 3, name: 'Agent' }],
  options: {
    preset: ['general', 'phone_packages', 'professional_services', 'projects_contracts', 'education'],
    after_attempts: ['lost', 'manager'],
    distribution_mode: ['round_robin', 'manual', 'on_import'],
    start_stage_mode: ['auto', 'stage'],
    visibility: ['own', 'all'],
    price_above_list: ['forbid', 'managers', 'everyone'],
    term_gender: ['m', 'f'],
    followup_attempts: { min: 0, max: 10 },
    followup_interval_hours: { min: 1, max: 720 },
    recycle_after_days: { min: 1, max: 365 },
    recycle_cycles: { min: 0, max: 5 },
    view_log_retention_months: { min: 1, max: 60 },
    discount_max_percent: { min: 0, max: 100 },
    property_types: ['char', 'text', 'integer', 'float', 'boolean', 'date', 'datetime', 'selection', 'tags'],
    property_limits: { max_properties: 50, max_options: 100, max_label: 64 },
  },
  revision: 0,
  can_manage_tenant_lists: true,
}

describe('CrmSettingsSchema', () => {
  it('accepts the default settings payload', () => {
    expect(CrmSettingsSchema.parse(settings)).toEqual(settings)
  })

  it('carries the names of the distribution agents next to the values', () => {
    const { distribution_users: _names, ...withoutNames } = settings
    expect(() => CrmSettingsSchema.parse(withoutNames)).toThrow()
    expect(() => CrmSettingsSchema.parse({ ...settings, distribution_users: [{ id: 3 }] })).toThrow()
  })

  it('says whether the caller may manage the stages', () => {
    const { can_manage_tenant_lists: _flag, ...without } = settings
    expect(() => CrmSettingsSchema.parse(without)).toThrow()
    expect(CrmSettingsSchema.parse({ ...settings, can_manage_tenant_lists: false }).can_manage_tenant_lists).toBe(false)
    expect(() => CrmSettingsSchema.parse({ ...settings, can_manage_tenant_lists: 'no' })).toThrow()
  })

  it('rejects an out-of-range value and an unknown enum option', () => {
    expect(() => CrmSettingsSchema.parse({ ...settings, values: { ...settings.values, followup_attempts: 11 } })).toThrow()
    expect(() => CrmSettingsSchema.parse({ ...settings, values: { ...settings.values, visibility: 'everyone' } })).toThrow()
  })

  it('rejects a settings value the contract does not name', () => {
    expect(() => CrmSettingsSchema.parse({ ...settings, values: { ...settings.values, unknown_internal_field: 3 } })).toThrow()
    expect(() => CrmSettingsSchema.parse({ ...settings, options: { ...settings.options, extra: [] } })).toThrow()
    expect(() => CrmSettingsSchema.parse({ ...settings, values: { ...settings.values, terms: { ...settings.values.terms, extra: 1 } } })).toThrow()
  })

  it('carries the custom-field definition of the company and the limits of its options', () => {
    expect(CrmSettingsSchema.parse(settings).values.lead_properties).toHaveLength(2)
    const bad = (lead_properties: unknown) => ({ ...settings, values: { ...settings.values, lead_properties } })
    expect(() => CrmSettingsSchema.parse(bad([{ key: 'k', label: 'x', type: 'selection' }]))).toThrow()
    expect(() => CrmSettingsSchema.parse(bad([{ label: 'x', type: 'char' }]))).toThrow()
    expect(() => CrmSettingsSchema.parse({ ...settings, options: { ...settings.options, property_limits: { max_properties: 0, max_options: 100, max_label: 64 } } })).toThrow()
    expect(() => CrmSettingsSchema.parse({ ...settings, options: { ...settings.options, property_types: ['money'] } })).toThrow()
  })
})

describe('CrmSettingsPatchSchema', () => {
  it('accepts a partial values patch with partial terms', () => {
    const patch = { revision: 1, values: { visibility: 'all', terms: { package: { en: { plural: 'plans' } } } } }
    expect(CrmSettingsPatchSchema.parse(patch)).toEqual(patch)
  })

  it('accepts a preset patch', () => {
    expect(CrmSettingsPatchSchema.parse({ revision: 0, preset: 'phone_packages' })).toEqual({
      revision: 0,
      preset: 'phone_packages',
    })
  })

  it('rejects preset together with values, an empty patch and a preset inside values', () => {
    expect(() => CrmSettingsPatchSchema.parse({ revision: 0, preset: 'general', values: { visibility: 'all' } })).toThrow()
    expect(() => CrmSettingsPatchSchema.parse({ revision: 0, values: {} })).toThrow()
    expect(() => CrmSettingsPatchSchema.parse({ revision: 0, values: { preset: 'general' } })).toThrow()
    expect(() => CrmSettingsPatchSchema.parse({ revision: 0, values: { followup_attempts: 11 } })).toThrow()
  })

  it('accepts a custom-field list whose new field and new option carry no key', () => {
    const values = {
      lead_properties: [
        { key: 'sector', label: 'القطاع', type: 'selection', options: [{ key: 'retail', label: 'تجزئة' }, { label: 'تعليم' }] },
        { label: 'المدينة', type: 'char' },
      ],
    }
    expect(CrmSettingsPatchSchema.parse({ revision: 2, values })).toEqual({ revision: 2, values })
  })

  it('refuses a custom-field patch that breaks the options rule', () => {
    for (const field of [
      { label: 'القطاع', type: 'selection' },
      { label: 'اسم', type: 'char', options: [{ label: 'أ' }] },
    ]) {
      expect(() => CrmSettingsPatchSchema.parse({ revision: 0, values: { lead_properties: [field] } })).toThrow()
    }
  })
})

describe('CRM opportunity probability', () => {
  const opportunity = {
    id: 7,
    contact_name: 'Customer',
    phone: '+966501234567',
    email: '',
    company_name: '',
    tags: [],
    notes: '',
    stage: { id: 1, name: 'New' },
    user: null,
    source: null,
    customer: null,
    package: null,
    lost_reason: null,
    status: 'pending',
    win_by_order: false,
    can_quote: false,
    list_price: 0,
    discount_percent: 0,
    final_price: 0,
    expected_revenue: 0,
    probability: 0,
    attempt_count: 0,
    next_call_at: null,
    cycle: 0,
    recycle_at: null,
    needs_manager: false, sales_hot: false, sales_requests: [],
    active: true,
    created_at: '2026-10-28T09:00:00Z',
    won_at: null,
    properties: [{ key: 'sector', label: 'القطاع', type: 'selection', options: [{ key: 'retail', label: 'تجزئة' }], value: 'retail' }],
    references: [],
  }

  it('carries the chance to win as a percentage from 0 to 100', () => {
    expect(CrmOpportunitySchema.parse(opportunity).probability).toBe(0)
    expect(CrmOpportunitySchema.parse({ ...opportunity, probability: 100 }).probability).toBe(100)
    expect(() => CrmOpportunitySchema.parse({ ...opportunity, probability: 101 })).toThrow()
    expect(() => CrmOpportunitySchema.parse({ ...opportunity, probability: -1 })).toThrow()
  })

  it('accepts a probability patch and refuses one outside 0 to 100', () => {
    expect(CrmOpportunityPatchSchema.parse({ probability: 50 })).toEqual({ probability: 50 })
    expect(() => CrmOpportunityPatchSchema.parse({ probability: 101 })).toThrow()
    expect(() => CrmOpportunityPatchSchema.parse({ probability: -1 })).toThrow()
  })
})

describe('CRM configurable lists', () => {
  it('parses the stage, outcome and package shapes the API returns', () => {
    expect(CrmStageSchema.parse({ id: 1, name: 'New', sequence: 10, is_won: false, active: true }).name).toBe('New')
    expect(CrmOutcomeSchema.parse({ id: 2, name: 'Sold', effect: 'won', lost_reason_id: null, active: true }).effect).toBe('won')
    expect(CrmPackageSchema.parse({ id: 3, name: 'Basic', price: 150.5, description: '', active: true }).price).toBe(150.5)
    expect(CrmLostReasonListSchema.parse({ items: [{ id: 4, name: 'x', active: true, protected: true }], total: 1 }).total).toBe(1)
  })

  it('rejects an unknown effect, a negative price and an empty patch', () => {
    expect(() => CrmOutcomeCreateSchema.parse({ name: 'x', effect: 'sold' })).toThrow()
    expect(() => CrmPackageSchema.parse({ id: 3, name: 'x', price: -1, description: '', active: true })).toThrow()
    expect(() => CrmStagePatchSchema.parse({})).toThrow()
    expect(() => CrmStagePatchSchema.parse({ sequence: 3 })).toThrow()
  })

  it('archives a stage with an optional target stage and nothing else', () => {
    expect(CrmStageArchiveSchema.parse({})).toEqual({})
    expect(CrmStageArchiveSchema.parse({ move_to: 3 })).toEqual({ move_to: 3 })
    expect(() => CrmStageArchiveSchema.parse({ move_to: 0 })).toThrow()
    expect(() => CrmStageArchiveSchema.parse({ move_to: 3, active: false })).toThrow()
  })

  it('adds a package by the id of an existing product and nothing else', () => {
    expect(CrmPackageAddSchema.parse({ product_id: 9 })).toEqual({ product_id: 9 })
    expect(() => CrmPackageAddSchema.parse({})).toThrow()
    expect(() => CrmPackageAddSchema.parse({ product_id: 0 })).toThrow()
    expect(() => CrmPackageAddSchema.parse({ product_id: 9, name: 'x', price: 1 })).toThrow()
  })

  it('rejects an unknown key on every list row and envelope', () => {
    expect(() => CrmStageSchema.parse({ id: 1, name: 'New', sequence: 10, is_won: false, active: true, extra: 1 })).toThrow()
    expect(() => CrmOutcomeSchema.parse({ id: 2, name: 'x', effect: 'won', lost_reason_id: null, active: true, extra: 1 })).toThrow()
    expect(() => CrmPackageSchema.parse({ id: 3, name: 'x', price: 1, description: '', active: true, extra: 1 })).toThrow()
    expect(() => CrmLostReasonListSchema.parse({ items: [], total: 0, extra: 1 })).toThrow()
    expect(() => CrmLostReasonListSchema.parse({ items: [{ id: 4, name: 'x', active: true, protected: true, extra: 1 }], total: 1 })).toThrow()
  })
})
