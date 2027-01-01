import {
  CrmIntakeCreateSchema,
  CrmIntakeListSchema,
  CrmIntakePatchSchema,
  CrmIntakeSchema,
  CrmLeadIntakeRequestSchema,
  CrmLeadIntakeResponseSchema,
} from '../index'

const intake = {
  id: 4,
  name: 'نموذج الموقع',
  active: true,
  mode: 'web_form',
  source_id: 2,
  source_name: 'الموقع',
  source_code: 'website',
  team_id: null,
  team_name: null,
  user_id: 9,
  user_name: 'سارة',
  tag_ids: [1],
  tags: [{ id: 1, name: 'ساخن' }],
  dedup: 'email_or_phone',
  business_email_only: true, allow_sales_requests: false,
  rate_limit_per_minute: 60,
  revision: 2,
}

describe('CrmIntakeSchema', () => {
  it('reads the serialized shape and the list envelope', () => {
    expect(CrmIntakeSchema.parse(intake).source_code).toBe('website')
    expect(CrmIntakeListSchema.parse({ items: [intake], total: 1 }).total).toBe(1)
  })

  it('refuses unknown fields', () => {
    expect(() => CrmIntakeSchema.parse({ ...intake, extra: 1 })).toThrow()
  })

  it('an intake has no human_check and no per_client_limit_per_minute', () => {
    for (const gone of [{ human_check: 'turnstile' }, { human_check_available: true }, { turnstile_site_key: null }, { per_client_limit_per_minute: 5 }]) {
      expect(CrmIntakeSchema.safeParse({ ...intake, ...gone }).success).toBe(false)
      expect(CrmIntakeCreateSchema.safeParse({ name: 'x', source_id: 2, ...gone }).success).toBe(false)
      expect(CrmIntakePatchSchema.safeParse({ revision: 2, ...gone }).success).toBe(false)
    }
  })

  it('keeps the revision positive', () => {
    expect(() => CrmIntakeSchema.parse({ ...intake, revision: 0 })).toThrow()
  })

  it('keeps the limits', () => {
    expect(() => CrmIntakeSchema.parse({ ...intake, rate_limit_per_minute: 0 })).toThrow()
  })
})

describe('CrmIntakeCreateSchema', () => {
  it('needs only a name and a source and fills the defaults', () => {
    expect(CrmIntakeCreateSchema.parse({ name: ' نموذج ', source_id: 2 })).toEqual({
      mode: 'server',
      name: 'نموذج',
      source_id: 2,
      active: true,
      team_id: null,
      user_id: null,
      tag_ids: [],
      dedup: 'email_or_phone',
      business_email_only: false, allow_sales_requests: false,
      rate_limit_per_minute: 60,
    })
    expect(() => CrmIntakeCreateSchema.parse({ name: 'x' })).toThrow()
    expect(() => CrmIntakeCreateSchema.parse({ name: ' ', source_id: 2 })).toThrow()
    expect(() => CrmIntakeCreateSchema.parse({ name: 'x'.repeat(201), source_id: 2 })).toThrow()
  })
})

describe('CrmIntakePatchSchema', () => {
  it('takes any subset with the revision, never the mode', () => {
    expect(CrmIntakePatchSchema.parse({ revision: 2, active: false })).toEqual({ revision: 2, active: false })
    expect(() => CrmIntakePatchSchema.parse({ active: false })).toThrow()
    expect(() => CrmIntakePatchSchema.parse({ revision: 2, mode: 'server' })).toThrow()
    expect(() => CrmIntakePatchSchema.parse({ revision: 2, rate_limit_per_minute: 601 })).toThrow()
    expect(() => CrmIntakePatchSchema.parse({ revision: 0, active: false })).toThrow()
  })
})

describe('CrmLeadIntakeRequestSchema', () => {
  it('accepts a lead with an email or a phone', () => {
    expect(CrmLeadIntakeRequestSchema.parse({ name: 'منى', email: 'mona@example.com' }).name).toBe('منى')
    expect(CrmLeadIntakeRequestSchema.parse({ name: 'منى', phone: '+966500000000', page_url: 'https://example.com/a' }).phone).toBe('+966500000000')
  })

  it('needs one of email and phone', () => {
    expect(() => CrmLeadIntakeRequestSchema.parse({ name: 'منى' })).toThrow()
    expect(() => CrmLeadIntakeRequestSchema.parse({ name: 'منى', phone: '  ' })).toThrow()
  })

  it('holds the limits, https and no unknown field', () => {
    const base = { name: 'منى', email: 'mona@example.com' }
    expect(() => CrmLeadIntakeRequestSchema.parse({ ...base, email: 'nope' })).toThrow()
    expect(() => CrmLeadIntakeRequestSchema.parse({ ...base, phone: '1'.repeat(33) })).toThrow()
    expect(() => CrmLeadIntakeRequestSchema.parse({ ...base, company: 'c'.repeat(201) })).toThrow()
    expect(() => CrmLeadIntakeRequestSchema.parse({ ...base, message: 'm'.repeat(5001) })).toThrow()
    expect(() => CrmLeadIntakeRequestSchema.parse({ ...base, page_url: 'http://example.com' })).toThrow()
    expect(() => CrmLeadIntakeRequestSchema.parse({ ...base, human_check_token: 't'.repeat(2049) })).toThrow()
    expect(() => CrmLeadIntakeRequestSchema.parse({ ...base, source_id: 3 })).toThrow()
  })
})

describe('CrmLeadIntakeRequestSchema form', () => {
  it('a lead body takes form "pricing" and refuses "Pricing!"', () => {
    const base = { name: 'منى', email: 'mona@example.com' }
    expect(CrmLeadIntakeRequestSchema.parse({ ...base, form: 'pricing' }).form).toBe('pricing')
    for (const form of ['Pricing!', '1pricing', '', 'a'.repeat(33)]) {
      expect(CrmLeadIntakeRequestSchema.safeParse({ ...base, form }).success).toBe(false)
    }
  })
})

describe('CrmLeadIntakeResponseSchema', () => {
  it('is received, with the lead id for a secret key', () => {
    expect(CrmLeadIntakeResponseSchema.parse({ status: 'received' })).toEqual({ status: 'received' })
    expect(CrmLeadIntakeResponseSchema.parse({ status: 'received', lead_id: 7 })).toEqual({ status: 'received', lead_id: 7 })
    expect(() => CrmLeadIntakeResponseSchema.parse({ status: 'ok' })).toThrow()
  })
})
