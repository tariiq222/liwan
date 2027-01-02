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
  business_email_only: true, allow_sales_requests: false, submission_purpose: 'any',
  human_check: 'turnstile',
  human_check_available: true,
  turnstile_site_key: '0x4AAAA',
  rate_limit_per_minute: 60,
  per_client_limit_per_minute: 5,
  revision: 2,
}

describe('CrmIntakeSchema', () => {
  it('reads the serialized shape and the list envelope', () => {
    expect(CrmIntakeSchema.parse(intake).source_code).toBe('website')
    expect(CrmIntakeListSchema.parse({ items: [intake], total: 1 }).total).toBe(1)
  })

  it('refuses a web form without the human check and unknown fields', () => {
    expect(() => CrmIntakeSchema.parse({ ...intake, human_check: 'off' })).toThrow()
    expect(CrmIntakeSchema.parse({ ...intake, mode: 'server', human_check: 'off', turnstile_site_key: null }).mode).toBe('server')
    expect(() => CrmIntakeSchema.parse({ ...intake, mode: 'server' })).toThrow()
    expect(() => CrmIntakeSchema.parse({ ...intake, extra: 1 })).toThrow()
  })

  it('keeps the revision positive', () => {
    expect(() => CrmIntakeSchema.parse({ ...intake, revision: 0 })).toThrow()
  })

  it('keeps the limits', () => {
    expect(() => CrmIntakeSchema.parse({ ...intake, per_client_limit_per_minute: 61 })).toThrow()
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
      business_email_only: false, allow_sales_requests: false, submission_purpose: 'any',
      human_check: 'off',
      rate_limit_per_minute: 60,
      per_client_limit_per_minute: 5,
    })
    expect(() => CrmIntakeCreateSchema.parse({ name: 'x' })).toThrow()
    expect(() => CrmIntakeCreateSchema.parse({ name: ' ', source_id: 2 })).toThrow()
    expect(() => CrmIntakeCreateSchema.parse({ name: 'x'.repeat(201), source_id: 2 })).toThrow()
  })

  it('needs the Turnstile check for a web form', () => {
    expect(() => CrmIntakeCreateSchema.parse({ name: 'x', source_id: 2, mode: 'web_form' })).toThrow()
    expect(CrmIntakeCreateSchema.parse({ name: 'x', source_id: 2, mode: 'web_form', human_check: 'turnstile' }).mode).toBe('web_form')
  })

  it('refuses the Turnstile check on a server intake', () => {
    expect(() => CrmIntakeCreateSchema.parse({ name: 'x', source_id: 2, human_check: 'turnstile' })).toThrow()
    expect(() => CrmIntakeCreateSchema.parse({ name: 'x', source_id: 2, mode: 'server', human_check: 'turnstile' })).toThrow()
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

describe('CrmLeadIntakeResponseSchema', () => {
  it('is received, with the lead id for a secret key', () => {
    expect(CrmLeadIntakeResponseSchema.parse({ status: 'received' })).toEqual({ status: 'received' })
    expect(CrmLeadIntakeResponseSchema.parse({ status: 'received', lead_id: 7 })).toEqual({ status: 'received', lead_id: 7 })
    expect(() => CrmLeadIntakeResponseSchema.parse({ status: 'ok' })).toThrow()
  })
})

describe('CRM intake submission purposes', () => {
  const server = { ...intake, mode: 'server', human_check: 'off', allow_sales_requests: true }

  it('requires a known purpose in reads and defaults new intakes to any', () => {
    const { submission_purpose: _purpose, ...missing } = intake
    expect(CrmIntakeSchema.safeParse(missing).success).toBe(false)
    expect(CrmIntakeSchema.safeParse({ ...intake, submission_purpose: 'other' }).success).toBe(false)
    expect(CrmIntakeCreateSchema.parse({ name: 'General', source_id: 2 }).submission_purpose).toBe('any')
  })

  it.each(['registration', 'quote'])('restricts %s to server intakes with identity review enabled', submission_purpose => {
    expect(CrmIntakeSchema.safeParse({ ...server, submission_purpose }).success).toBe(true)
    expect(CrmIntakeSchema.safeParse({ ...server, submission_purpose, allow_sales_requests: false }).success).toBe(false)
    expect(CrmIntakeSchema.safeParse({ ...intake, submission_purpose }).success).toBe(false)
    const create = { name: 'Restricted', source_id: 2, submission_purpose }
    expect(CrmIntakeCreateSchema.safeParse({ ...create, allow_sales_requests: true }).success).toBe(true)
    expect(CrmIntakeCreateSchema.safeParse(create).success).toBe(false)
    expect(CrmIntakeCreateSchema.safeParse({ ...create, mode: 'web_form', human_check: 'turnstile' }).success).toBe(false)
    expect(CrmIntakePatchSchema.safeParse({ revision: 2, submission_purpose }).success).toBe(true)
    expect(CrmIntakePatchSchema.safeParse({ revision: 2, submission_purpose, allow_sales_requests: false }).success).toBe(false)
  })

  it('keeps a patch partial and permits explicit return to general handling', () => {
    expect(CrmIntakePatchSchema.parse({ revision: 2, name: 'Renamed' })).toEqual({ revision: 2, name: 'Renamed' })
    expect(CrmIntakePatchSchema.parse({ revision: 2, submission_purpose: 'any', allow_sales_requests: false })).toEqual({ revision: 2, submission_purpose: 'any', allow_sales_requests: false })
    expect(CrmIntakePatchSchema.safeParse({ revision: 2, submission_purpose: 'other' }).success).toBe(false)
  })
})
