import {
  CrmAccessSchema,
  ConversationOpportunityAnswerSchema,
  ConversationOpportunityConflictErrorSchema,
  ConversationOpportunityLinkSchema,
  ConversationOpportunityModeSchema,
  TicketOpportunityAnswerSchema,
  TicketOpportunityLinkSchema,
  InboxChannelCrmSettingsPatchSchema,
  InboxChannelCrmSettingsSchema,
  CrmOpportunityCreateSchema,
  CrmOpportunityMeetingCreateSchema,
  CrmOpportunityFiltersSchema,
  CrmOpportunityHistorySchema,
  CrmOpportunityRefSchema,
  CrmOpportunityListSchema,
  CrmOpportunityPatchSchema,
  CrmOpportunityWriteReasonSchema,
  CrmOpportunitySchema,
  CrmViewLogListSchema,
} from '../index'

const opportunity = {
  id: 7,
  contact_name: 'Customer',
  company_name: 'Visitor organization',
  tags: [{ id: 8, name: 'Quotation requested' }],
  phone: '+966501234567',
  email: '',
  notes: '',
  stage: { id: 1, name: 'New' },
  user: { id: 3, name: 'Agent' },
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
  properties: [
    { key: 'sector', label: 'القطاع', type: 'selection', options: [{ key: 'retail', label: 'تجزئة' }], value: 'retail' },
    { key: 'followers', label: 'المتابعون', type: 'integer', value: 3 },
    { key: 'notes', label: 'ملاحظات', type: 'char', value: null },
  ],
  references: [],
}

describe('CrmOpportunitySchema', () => {
  it('accepts the serializer shape', () => {
    expect(CrmOpportunitySchema.parse(opportunity)).toEqual(opportunity)
    expect(CrmOpportunityListSchema.parse({ items: [opportunity], total: 1 }).total).toBe(1)
  })

  it('requires the visitor organization and tags without widening tag references', () => {
    const { company_name: _company, ...withoutCompany } = opportunity
    const { tags: _tags, ...withoutTags } = opportunity
    expect(() => CrmOpportunitySchema.parse(withoutCompany)).toThrow()
    expect(() => CrmOpportunitySchema.parse(withoutTags)).toThrow()
    expect(CrmOpportunitySchema.parse({ ...opportunity, company_name: '', tags: [] }).company_name).toBe('')
    expect(() => CrmOpportunitySchema.parse({ ...opportunity, company_name: null })).toThrow()
    expect(() => CrmOpportunitySchema.parse({ ...opportunity, tags: [{ id: 8, name: 'Quote', color: 1 }] })).toThrow()
    expect(() => CrmOpportunitySchema.parse({ ...opportunity, tags: [{ id: '8', name: 'Quote' }] })).toThrow()
    expect(() => CrmOpportunitySchema.parse({ ...opportunity, tags: [{ id: 8 }] })).toThrow()
  })

  it('says whether an order, not a package, wins the opportunity', () => {
    expect(CrmOpportunitySchema.parse({ ...opportunity, win_by_order: true }).win_by_order).toBe(true)
    const { win_by_order: _flag, ...without } = opportunity
    expect(() => CrmOpportunitySchema.parse(without)).toThrow()
    expect(() => CrmOpportunitySchema.parse({ ...opportunity, win_by_order: 'yes' })).toThrow()
    const { can_quote: _quote, ...withoutQuote } = opportunity
    expect(() => CrmOpportunitySchema.parse(withoutQuote)).toThrow()
    expect(CrmOpportunitySchema.parse({ ...opportunity, win_by_order: true, can_quote: true }).can_quote).toBe(true)
  })

  it('carries the lead references and requires the list', () => {
    const references = [{ kind: 'trial', id: 'a1', title: 'Trial', state: 'pending', detail: null, url: null, expires_at: null, reported_at: '2026-12-23T09:00:00Z' }]
    expect(CrmOpportunitySchema.parse({ ...opportunity, references }).references).toEqual(references)
    const { references: _references, ...without } = opportunity
    expect(() => CrmOpportunitySchema.parse(without)).toThrow()
  })

  it('rejects an unknown key and an unknown status', () => {
    expect(() => CrmOpportunitySchema.parse({ ...opportunity, agent_id: 3 })).toThrow()
    expect(() => CrmOpportunitySchema.parse({ ...opportunity, status: 'open' })).toThrow()
  })

  it('carries the company definition in order, each field with its value', () => {
    const fields = CrmOpportunitySchema.parse(opportunity).properties
    expect(fields.map(field => [field.key, field.value])).toEqual([['sector', 'retail'], ['followers', 3], ['notes', null]])
  })

  it('refuses a record field without a value or with options it may not carry', () => {
    expect(() => CrmOpportunitySchema.parse({ ...opportunity, properties: [{ key: 'k', label: 'x', type: 'char' }] })).toThrow()
    expect(() => CrmOpportunitySchema.parse({ ...opportunity, properties: [{ key: 'k', label: 'x', type: 'char', options: [], value: null }] })).toThrow()
    expect(() => CrmOpportunitySchema.parse({ ...opportunity, properties: [{ key: 'k', label: 'x', type: 'tags', options: [{ key: 'a', label: 'أ' }], value: [1] }] })).toThrow()
  })
})

describe('the opportunity journey', () => {
  it('carries the won date or null, and requires it', () => {
    expect(CrmOpportunitySchema.parse({ ...opportunity, won_at: '2026-12-01T10:00:00Z' }).won_at).toBe('2026-12-01T10:00:00Z')
    const { won_at: _won, ...without } = opportunity
    expect(() => CrmOpportunitySchema.parse(without)).toThrow()
  })

  it('filters the list by the linked customer', () => {
    expect(CrmOpportunityFiltersSchema.parse({ customer_id: 4 })).toEqual({ customer_id: 4 })
    expect(() => CrmOpportunityFiltersSchema.parse({ customer_id: 0 })).toThrow()
  })

  it('serves the history as a page of tracked changes', () => {
    const change = { field: 'user_id', label: 'Salesperson', old: 'A', new: 'B', old_id: 3, new_id: 5 }
    const page = { items: [{ id: 1, author: { id: 9, name: 'Manager' }, at: '2026-12-01T10:00:00Z', changes: [change] }], total: 1 }
    expect(CrmOpportunityHistorySchema.parse(page)).toEqual(page)
  })
})

describe('CrmOpportunityCreateSchema', () => {
  it('requires a name and a phone and accepts the pool as user_id null', () => {
    expect(CrmOpportunityCreateSchema.parse({ contact_name: 'A', phone: '0501234567', user_id: null }).user_id).toBeNull()
    expect(() => CrmOpportunityCreateSchema.parse({ contact_name: 'A' })).toThrow()
    expect(() => CrmOpportunityCreateSchema.parse({ contact_name: 'A', phone: '1', stage_id: 1 })).toThrow()
  })
})

describe('CrmOpportunityPatchSchema', () => {
  it('accepts whitelisted fields only and refuses an empty body', () => {
    expect(CrmOpportunityPatchSchema.parse({ stage_id: 2 })).toEqual({ stage_id: 2 })
    expect(() => CrmOpportunityPatchSchema.parse({})).toThrow()
    expect(() => CrmOpportunityPatchSchema.parse({ user_id: 2 })).toThrow()
  })

  it('accepts a partial set of custom-field values, null clearing one', () => {
    const properties = { sector: 'retail', followers: 4, note: null }
    expect(CrmOpportunityPatchSchema.parse({ properties })).toEqual({ properties })
    expect(() => CrmOpportunityPatchSchema.parse({ properties: { sector: { key: 'retail' } } })).toThrow()
  })
})

describe('CrmViewLogListSchema', () => {
  it('accepts a view log page', () => {
    const page = { items: [{ id: 1, user: { id: 3, name: 'Agent' }, opportunity_id: 7, viewed_at: '2026-10-28T09:00:00Z' }], total: 1 }
    expect(CrmViewLogListSchema.parse(page)).toEqual(page)
  })
})

describe('CrmOpportunityWriteReasonSchema', () => {
  it('lists the codes of a refused phone or email', () => {
    expect(CrmOpportunityWriteReasonSchema.options).toEqual(['invalid_phone', 'duplicate_phone', 'invalid_email'])
    expect(() => CrmOpportunityWriteReasonSchema.parse('duplicate phone')).toThrow()
  })

  it('filters the list by status: open, won, lost or all', () => {
    for (const status of ['open', 'won', 'lost', 'all']) expect(CrmOpportunityFiltersSchema.parse({ status })).toEqual({ status })
    expect(() => CrmOpportunityFiltersSchema.parse({ status: 'pending' })).toThrow()
  })
})

describe('the linked customer', () => {
  it('is a ref or null, and nothing more', () => {
    expect(CrmOpportunitySchema.parse({ ...opportunity, customer: { id: 4, name: 'Mona' } }).customer).toEqual({ id: 4, name: 'Mona' })
    expect(() => CrmOpportunitySchema.parse({ ...opportunity, customer: { id: 4, name: 'Mona', phone: '+966501234567' } })).toThrow()
    const { customer: _customer, ...without } = opportunity
    expect(() => CrmOpportunitySchema.parse(without)).toThrow()
  })
})

describe('the bridge write bodies', () => {
  it('takes a meeting body without the series, the project and the minutes form', () => {
    expect(CrmOpportunityMeetingCreateSchema.parse({ name: 'Demo', attendee_ids: [3], location: 'HQ' }).attendee_ids).toEqual([3])
    expect(() => CrmOpportunityMeetingCreateSchema.parse({ name: 'Demo', series_id: 1 })).toThrow()
    expect(() => CrmOpportunityMeetingCreateSchema.parse({ name: 'Demo', project_id: 1 })).toThrow()
    expect(() => CrmOpportunityMeetingCreateSchema.parse({ attendee_ids: [3] })).toThrow()
  })
})

describe('the conversation opportunity bridge', () => {
  const ref = { id: 7, contact_name: 'Customer', stage: { id: 1, name: 'New' }, status: 'pending', active: true }

  it('reads the ref, an archived one, a missing link and a hidden one', () => {
    expect(CrmOpportunityRefSchema.parse(ref)).toEqual(ref)
    expect(CrmOpportunityRefSchema.parse({ ...ref, stage: null, active: false }).active).toBe(false)
    expect(() => CrmOpportunityRefSchema.parse({ ...ref, name: 'x' })).toThrow()
    expect(() => CrmOpportunityRefSchema.parse({ ...ref, status: 'open' })).toThrow()
    expect(ConversationOpportunityAnswerSchema.parse({ opportunity: ref, hidden: false })).toEqual({ opportunity: ref, hidden: false })
    expect(ConversationOpportunityAnswerSchema.parse({ opportunity: null, hidden: false })).toEqual({ opportunity: null, hidden: false })
    expect(ConversationOpportunityAnswerSchema.parse({ opportunity: null, hidden: true }).hidden).toBe(true)
  })

  it('refuses the old bare shapes of the answer', () => {
    expect(() => ConversationOpportunityAnswerSchema.parse(ref)).toThrow()
    expect(() => ConversationOpportunityAnswerSchema.parse(null)).toThrow()
    expect(() => ConversationOpportunityAnswerSchema.parse({ opportunity: null })).toThrow()
    expect(() => ConversationOpportunityAnswerSchema.parse({ opportunity: null, hidden: true, id: 3 })).toThrow()
  })

  it('links by an opportunity id only', () => {
    expect(ConversationOpportunityLinkSchema.parse({ opportunity_id: 7 }).opportunity_id).toBe(7)
    expect(() => ConversationOpportunityLinkSchema.parse({})).toThrow()
    expect(() => ConversationOpportunityLinkSchema.parse({ opportunity_id: 0 })).toThrow()
    expect(() => ConversationOpportunityLinkSchema.parse({ opportunity_id: 7, create_new: true })).toThrow()
  })

  it('reads and patches the channel opportunity mode with the two stored values only', () => {
    expect(ConversationOpportunityModeSchema.options).toEqual(['manual', 'auto_first_message'])
    const setting = { channel_id: 4, opportunity_mode: 'auto_first_message' }
    expect(InboxChannelCrmSettingsSchema.parse(setting)).toEqual(setting)
    expect(() => InboxChannelCrmSettingsSchema.parse({ ...setting, name: 'x' })).toThrow()
    expect(() => InboxChannelCrmSettingsSchema.parse({ ...setting, opportunity_mode: 'auto' })).toThrow()
    expect(InboxChannelCrmSettingsPatchSchema.parse({ opportunity_mode: 'manual' })).toEqual({ opportunity_mode: 'manual' })
    expect(() => InboxChannelCrmSettingsPatchSchema.parse({})).toThrow()
    expect(() => InboxChannelCrmSettingsPatchSchema.parse({ opportunity_mode: 'manual', channel_id: 4 })).toThrow()
  })

  it('names both customers of a mismatch conflict, either may be missing', () => {
    const conflict = { code: 'conflict', message: 'x', details: { contact_customer: { id: 1, name: 'A' }, opportunity_customer: null } }
    expect(ConversationOpportunityConflictErrorSchema.parse(conflict).details.contact_customer?.name).toBe('A')
    expect(() => ConversationOpportunityConflictErrorSchema.parse({ ...conflict, details: { contact_customer: null } })).toThrow()
  })
})

describe('CrmAccessSchema', () => {
  it('carries exactly can_create', () => {
    expect(CrmAccessSchema.parse({ can_create: true })).toEqual({ can_create: true })
    expect(CrmAccessSchema.safeParse({ can_create: 'yes' }).success).toBe(false)
    expect(CrmAccessSchema.safeParse({ can_create: false, extra: 1 }).success).toBe(false)
    expect(CrmAccessSchema.safeParse({}).success).toBe(false)
  })
})

describe('the ticket opportunity bridge', () => {
  const ref = { id: 7, contact_name: 'Customer', stage: null, status: 'won', active: false }

  it('answers the ref, none, or a hidden link', () => {
    expect(TicketOpportunityAnswerSchema.parse({ opportunity: ref, hidden: false }).opportunity?.id).toBe(7)
    expect(TicketOpportunityAnswerSchema.parse({ opportunity: null, hidden: false }).opportunity).toBeNull()
    expect(TicketOpportunityAnswerSchema.parse({ opportunity: null, hidden: true }).hidden).toBe(true)
    expect(() => TicketOpportunityAnswerSchema.parse({ opportunity: null })).toThrow()
    expect(() => TicketOpportunityAnswerSchema.parse({ opportunity: null, hidden: false, extra: 1 })).toThrow()
  })

  it('links by id only', () => {
    expect(TicketOpportunityLinkSchema.parse({ opportunity_id: 7 }).opportunity_id).toBe(7)
    expect(() => TicketOpportunityLinkSchema.parse({ opportunity_id: 0 })).toThrow()
    expect(() => TicketOpportunityLinkSchema.parse({ opportunity_id: 7, create_new: true })).toThrow()
  })
})

describe('sales request details', () => {
  it('requires explicit hot state and request history on the opportunity', () => {
    const quote = { id: 1, request_id: '550e8400-e29b-41d4-a716-446655440000', kind: 'quote', state: 'linked', registration_name: 'Visitor', registration_email: 'visitor@example.com', registration_phone: '+966501234567', registration_company: 'Original company', company: 'Requested company', activity: 'Retail', contact: 'registered', contact_name: null, contact_mobile: null, created_at: '2026-12-29T12:00:00Z' }
    const parsed = CrmOpportunitySchema.safeParse({ ...opportunity, sales_hot: true, sales_requests: [quote] })
    expect(parsed.success).toBe(true)
    expect(CrmOpportunitySchema.safeParse({ ...opportunity, sales_hot: 'yes', sales_requests: [quote] }).success).toBe(false)
  })
})
