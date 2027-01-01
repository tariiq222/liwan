import channelFixture from '../../../fixtures/inbox/channel-list.json'
import {
  InboxContactDetailSchema,
  InboxChannelCreateSchema,
  InboxChannelPatchSchema,
  InboxChannelSchema,
  InboxChannelWorkListSchema,
  InboxAutomationChannelListSchema,
  InboxEventListSchema,
  InboxConversationCountsSchema,
  InboxConversationListSchema,
  InboxConversationPatchSchema,
  InboxInteractiveSchema,
  InboxMessageListSchema,
  InboxPresetPreviewSchema,
  InboxReplyCreateSchema,
  InboxAgentAvailabilityPatchSchema,
  InboxAgentListSchema,
  InboxAgentShiftsSchema,
  InboxTeamSchema,
  InboxTeamWriteSchema,
  InboxSettingsPatchSchema,
  InboxChannelAutomationSchema,
  InboxRuleSchema,
  InboxRuleWriteSchema,
  InboxSettingsSchema,
  InboxTemplateSchema,
  InboxWorkingHoursSchema,
  InboxTemplateWriteSchema,
  templatePlaceholderCount,
} from '../index'

const CONVERSATION = {
  id: 1,
  contact: { id: 2, name: 'Sara', phone: '+966500000000', email: null, erased: false },
  channel: { id: 3, name: 'Main WhatsApp', kind: 'whatsapp' },
  team: null,
  assignee: { id: 4, name: 'Agent' },
  state: 'open',
  priority: 'normal',
  tags: [],
  revision: 3,
  last_message_at: '2026-10-28T09:00:00Z',
  last_message_preview: 'Hello',
  last_message_kind: 'text',
  unread: true,
  reply_window_ends_at: '2026-10-29T09:00:00Z',
  waiting_since: null,
  waiting_overdue: false,
  csat: null,
  referral_source: null,
  referral_ref: null,
}

describe('InboxConversationListSchema', () => {
  it('accepts the list envelope and rejects extra keys', () => {
    expect(InboxConversationListSchema.parse({ items: [CONVERSATION], total: 1 }).items[0]).toEqual(CONVERSATION)
    expect(() => InboxConversationListSchema.parse({ items: [{ ...CONVERSATION, secret: 1 }], total: 1 })).toThrow()
  })

  it('requires the erased flag of the contact', () => {
    const { erased: _erased, ...unflagged } = CONVERSATION.contact
    expect(() => InboxConversationListSchema.parse({ items: [{ ...CONVERSATION, contact: unflagged }], total: 1 })).toThrow()
  })

  it('accepts a waiting, overdue conversation', () => {
    const waiting = { ...CONVERSATION, waiting_since: '2026-10-28T08:00:00Z', waiting_overdue: true }
    expect(InboxConversationListSchema.parse({ items: [waiting], total: 1 }).items[0]).toEqual(waiting)
  })

  it('requires UTC timestamps', () => {
    expect(() => InboxConversationListSchema.parse({ items: [{ ...CONVERSATION, last_message_at: '2026-10-28 09:00' }], total: 1 })).toThrow()
  })
})

describe('InboxConversationCountsSchema', () => {
  const COUNTS = { open: 5, pending: 2, unassigned: 3, mine: 1 }

  it('accepts the four counts and rejects missing, extra, negative or fractional values', () => {
    expect(InboxConversationCountsSchema.parse(COUNTS)).toEqual(COUNTS)
    expect(InboxConversationCountsSchema.parse({ open: 0, pending: 0, unassigned: 0, mine: 0 })).toEqual({ open: 0, pending: 0, unassigned: 0, mine: 0 })
    const { mine: _mine, ...missing } = COUNTS
    expect(InboxConversationCountsSchema.safeParse(missing).success).toBe(false)
    expect(InboxConversationCountsSchema.safeParse({ ...COUNTS, resolved: 1 }).success).toBe(false)
    expect(InboxConversationCountsSchema.safeParse({ ...COUNTS, open: -1 }).success).toBe(false)
    expect(InboxConversationCountsSchema.safeParse({ ...COUNTS, pending: 1.5 }).success).toBe(false)
  })
})

describe('InboxReplyCreateSchema', () => {
  it('takes either free text or a template with params, never both', () => {
    expect(InboxReplyCreateSchema.parse({ body: 'hi' })).toEqual({ body: 'hi' })
    expect(InboxReplyCreateSchema.parse({ template_id: 5, params: ['Sara'] })).toEqual({ template_id: 5, params: ['Sara'] })
    expect(() => InboxReplyCreateSchema.parse({ body: 'hi', template_id: 5, params: [] })).toThrow()
    expect(() => InboxReplyCreateSchema.parse({ body: '' })).toThrow()
  })
})

describe('InboxConversationPatchSchema', () => {
  it('allows clearing the assignee and rejects unknown fields', () => {
    expect(InboxConversationPatchSchema.parse({ revision: 1, assignee_id: null })).toEqual({ revision: 1, assignee_id: null })
    expect(() => InboxConversationPatchSchema.parse({ revision: 1, contact_id: 1 })).toThrow()
  })

  it('names the revision it was made from', () => {
    expect(() => InboxConversationPatchSchema.parse({ priority: 'high' })).toThrow()
    expect(() => InboxConversationPatchSchema.parse({ revision: 0, priority: 'high' })).toThrow()
  })
})

describe('WhatsApp provider channel payloads', () => {
  const base = { name: 'Support', kind: 'whatsapp', connection_id: 5 }
  const link = { meta_connection_id: 4, meta_phone_number_id: '100000000001' }

  it('accepts both Meta number IDs and Twilio international numbers with an optional complete pair', () => {
    expect(InboxChannelCreateSchema.parse({ ...base, phone_number_id: '100000000001' })).toBeTruthy()
    expect(InboxChannelCreateSchema.parse({ ...base, phone_number_id: '+966500000000', ...link })).toBeTruthy()
    expect(InboxChannelCreateSchema.safeParse({ ...base, phone_number_id: '+0966500000000' }).success).toBe(false)
    expect(InboxChannelCreateSchema.safeParse({ ...base, phone_number_id: '+966500000000', meta_connection_id: 4 }).success).toBe(false)
    expect(InboxChannelCreateSchema.safeParse({ ...base, phone_number_id: '100000000001', ...link }).success).toBe(false)
    const detached = { meta_connection_id: null, meta_phone_number_id: null }
    expect(InboxChannelCreateSchema.safeParse({ ...base, phone_number_id: '100000000001', ...detached }).success).toBe(false)
    expect(InboxChannelCreateSchema.safeParse({ ...base, phone_number_id: '+966500000000', ...detached }).success).toBe(true)
    expect(InboxChannelCreateSchema.safeParse({ ...base, kind: 'tiktok', ...link }).success).toBe(false)
  })

  it('patches or detaches both Meta settings together', () => {
    expect(InboxChannelPatchSchema.parse(link)).toEqual(link)
    expect(InboxChannelPatchSchema.parse({ meta_connection_id: null, meta_phone_number_id: null })).toBeTruthy()
    expect(InboxChannelPatchSchema.safeParse({ meta_connection_id: 4 }).success).toBe(false)
    expect(InboxChannelPatchSchema.safeParse({ ...link, meta_phone_number_id: null }).success).toBe(false)
  })
})

describe('InboxChannelPatchSchema', () => {
  it('only disables a channel: a passing connection test is what connects it', () => {
    expect(InboxChannelPatchSchema.parse({ state: 'disabled' })).toEqual({ state: 'disabled' })
    expect(() => InboxChannelPatchSchema.parse({ state: 'connected' })).toThrow()
  })
})

describe('InboxSettingsPatchSchema', () => {
  it('bounds the numeric policies', () => {
    expect(InboxSettingsPatchSchema.parse({ retention_months: 24 })).toEqual({ retention_months: 24 })
    expect(() => InboxSettingsPatchSchema.parse({ retention_months: 0 })).toThrow()
    expect(() => InboxSettingsPatchSchema.parse({ visibility_policy: 'everyone' })).toThrow()
  })
})

describe('InboxChannelSchema', () => {
  it('exposes the configured HTTPS webhook on Twilio admin channels only', () => {
    const native = channelFixture.items[0]!
    const twilio = {
      ...native, phone_number_id: '+966500000000', connection: { ...native.connection, provider: 'twilio' },
      meta_connection: null, meta_phone_number_id: null, twilio_webhook_url: 'https://liwan.example/api/v1/inbox/hooks/whatsapp',
    }
    expect(InboxChannelSchema.parse(twilio).twilio_webhook_url).toBe(twilio.twilio_webhook_url)
    expect(InboxChannelSchema.safeParse({ ...twilio, twilio_webhook_url: null }).success).toBe(true)
    expect(InboxChannelSchema.safeParse({ ...twilio, twilio_webhook_url: 'http://liwan.example' }).success).toBe(false)
    expect(InboxChannelSchema.safeParse({ ...native, twilio_webhook_url: twilio.twilio_webhook_url }).success).toBe(false)
  })

  it('carries what TikTok is being told to stop or restore, none by default', () => {
    const channel = channelFixture.items[0]!
    const pause = { type: 'welcome', state: 'stopping', error: null }
    const parsed = (tiktok_pauses?: unknown) => InboxChannelSchema.safeParse({ ...channel, tiktok_pauses })
    expect(parsed().data?.tiktok_pauses).toEqual([])
    expect(parsed([pause, { type: 'prompt', state: 'restoring', error: 'refused' }]).success).toBe(true)
    expect(parsed([{ ...pause, type: 'away' }]).success).toBe(false)
    expect(parsed([{ ...pause, state: 'done' }]).success).toBe(false)
    expect(parsed([{ ...pause, attempts: 1 }]).success).toBe(false)
  })

  it('never carries a secret value', () => {
    const keys = Object.keys(InboxChannelSchema.shape)
    expect(keys).not.toContain('access_token')
    expect(keys).not.toContain('app_secret')
    expect(keys).not.toContain('has_access_token')
    expect(keys).toContain('connection')
  })
})

describe('InboxEventListSchema', () => {
  const EVENT = { id: 9, state: 'failed', attempts: 5, error: 'item 2: RuntimeError', created_at: '2026-11-11T08:00:00Z' }

  it('accepts a failed delivery and rejects a widened shape', () => {
    expect(InboxEventListSchema.parse({ items: [EVENT], total: 1 }).items[0]).toEqual(EVENT)
    expect(() => InboxEventListSchema.parse({ items: [{ ...EVENT, provider_payload: '{}' }], total: 1 })).toThrow()
    expect(InboxEventListSchema.parse({ items: [{ ...EVENT, error: null }], total: 1 }).items[0].error).toBeNull()
  })
})

describe('InboxChannelWorkListSchema', () => {
  const WORK = { id: 3, company_id: 1, name: 'Main WhatsApp', kind: 'whatsapp', team: { id: 7, name: 'Support' } }

  it('carries provider and Meta availability for Twilio references', () => {
    const twilio = { provider: 'twilio', has_meta: true }
    const channel = { ...CONVERSATION.channel, ...twilio }
    expect(InboxConversationListSchema.parse({ items: [{ ...CONVERSATION, channel }], total: 1 }).items[0]?.channel).toEqual(channel)
    expect(InboxChannelWorkListSchema.parse({ items: [{ ...WORK, ...twilio }], total: 1 }).items[0]).toEqual({ ...WORK, ...twilio })
    expect(InboxChannelWorkListSchema.safeParse({ items: [{ ...WORK, provider: 'twilio' }], total: 1 }).success).toBe(false)
  })

  it('accepts the picker shape and rejects any administrator field', () => {
    expect(InboxChannelWorkListSchema.parse({ items: [WORK], total: 1 }).items[0]).toEqual(WORK)
    expect(() => InboxChannelWorkListSchema.parse({
      items: [{ ...WORK, phone_number_id: '100000000001' }], total: 1,
    })).toThrow()
    expect(() => InboxChannelWorkListSchema.parse({
      items: [{ ...WORK, has_access_token: true }], total: 1,
    })).toThrow()
    expect(InboxChannelWorkListSchema.parse({ items: [{ ...WORK, team: null }], total: 1 }).items[0].team).toBeNull()
  })

  it('names the company of every channel reference', () => {
    const { company_id: company, ...work } = WORK
    const { team: _team, ...reference } = work
    const automation = { ...reference, state: 'connected' }
    expect(InboxChannelWorkListSchema.safeParse({ items: [work], total: 1 }).success).toBe(false)
    expect(InboxAutomationChannelListSchema.safeParse({ items: [automation], total: 1 }).success).toBe(false)
    expect(InboxAutomationChannelListSchema.parse({ items: [{ ...automation, company_id: company }], total: 1 }).items[0]?.company_id).toBe(1)
    expect(InboxChannelSchema.parse(channelFixture.items[0]).company_id).toBe(1)
  })
})

describe('InboxInteractiveSchema', () => {
  const base = { body: 'اختر', header: null, footer: null }
  it('accepts up to three reply buttons and rejects a fourth or a long title', () => {
    const buttons = [1, 2, 3].map(id => ({ id: `b${id}`, title: `زر ${id}` }))
    expect(InboxInteractiveSchema.parse({ type: 'buttons', ...base, buttons }).type).toBe('buttons')
    expect(() => InboxInteractiveSchema.parse({ type: 'buttons', ...base, buttons: [...buttons, { id: 'b4', title: 'x' }] })).toThrow()
    expect(() => InboxInteractiveSchema.parse({ type: 'buttons', ...base, buttons: [{ id: 'b', title: 'x'.repeat(21) }] })).toThrow()
  })

  it('caps a list at ten rows across its sections', () => {
    const rows = (count: number) => Array.from({ length: count }, (_, i) => ({ id: `r${i}`, title: `خيار ${i}`, description: null }))
    expect(InboxInteractiveSchema.parse({ type: 'list', ...base, button: 'القائمة', sections: [{ title: 'أ', rows: rows(6) }, { title: 'ب', rows: rows(4) }] }).type).toBe('list')
    expect(() => InboxInteractiveSchema.parse({ type: 'list', ...base, button: 'القائمة', sections: [{ title: 'أ', rows: rows(6) }, { title: 'ب', rows: rows(5) }] })).toThrow()
  })

  it('takes only an https call-to-action URL', () => {
    expect(InboxInteractiveSchema.parse({ type: 'cta_url', ...base, display_text: 'افتح', url: 'https://example.com/a' }).type).toBe('cta_url')
    expect(() => InboxInteractiveSchema.parse({ type: 'cta_url', ...base, display_text: 'افتح', url: 'http://example.com' })).toThrow()
  })
})

describe('InboxReplyCreateSchema free-form kinds', () => {
  it('accepts a file, a location and an interactive reply, each with an optional reply_to_id', () => {
    expect(InboxReplyCreateSchema.parse({ attachment_id: 3, caption: 'تقرير', reply_to_id: 9 })).toEqual({ attachment_id: 3, caption: 'تقرير', reply_to_id: 9 })
    expect(InboxReplyCreateSchema.parse({ location: { latitude: 24.7, longitude: 46.7, name: null, address: null } })).toBeTruthy()
    expect(() => InboxReplyCreateSchema.parse({ attachment_id: 3, template_id: 1, params: [] })).toThrow()
    expect(() => InboxReplyCreateSchema.parse({ location: { latitude: 91, longitude: 0, name: null, address: null } })).toThrow()
  })
})

const STANDARD = {
  name: 'appointment_reminder',
  language: 'ar',
  category: 'utility',
  allow_category_change: false,
  header: { type: 'text', text: 'موعدك {{1}}', example: 'غدًا' },
  body: 'مرحبًا {{1}}، موعدك يوم {{2}}.',
  body_examples: ['سارة', 'الأحد'],
  footer: 'عيادة النخبة',
  buttons: [
    { type: 'quick_reply', text: 'تأكيد' },
    { type: 'quick_reply', text: 'إلغاء' },
    { type: 'url', text: 'التفاصيل', url: 'https://example.com/b/{{1}}', example: 'https://example.com/b/42' },
  ],
}

describe('InboxTemplateWriteSchema', () => {
  it('accepts a full utility template and an authentication template', () => {
    expect(InboxTemplateWriteSchema.parse(STANDARD)).toEqual(STANDARD)
    const otp = { name: 'login_code', language: 'en', category: 'authentication', add_security_recommendation: true, code_expiration_minutes: 10, otp_button_text: 'Copy code' }
    expect(InboxTemplateWriteSchema.parse(otp)).toEqual(otp)
  })

  it('needs one example per body variable and consecutive variables', () => {
    expect(() => InboxTemplateWriteSchema.parse({ ...STANDARD, body_examples: ['سارة'] })).toThrow()
    expect(() => InboxTemplateWriteSchema.parse({ ...STANDARD, body: 'مرحبًا {{1}} {{3}}' })).toThrow()
  })

  it('applies Meta button limits and grouping', () => {
    const url = { type: 'url', text: 'x', url: 'https://example.com', example: null }
    expect(() => InboxTemplateWriteSchema.parse({ ...STANDARD, buttons: [url, url, url] })).toThrow()
    expect(() => InboxTemplateWriteSchema.parse({ ...STANDARD, buttons: [{ type: 'quick_reply', text: 'a' }, url, { type: 'quick_reply', text: 'b' }] })).toThrow()
    expect(() => InboxTemplateWriteSchema.parse({ ...STANDARD, buttons: [{ ...url, url: 'https://example.com/{{1}}' }] })).toThrow()
    expect(() => InboxTemplateWriteSchema.parse({ ...STANDARD, buttons: [{ ...url, url: 'http://example.com' }] })).toThrow()
  })

  it('rejects a header variable without an example and bad names', () => {
    expect(() => InboxTemplateWriteSchema.parse({ ...STANDARD, header: { type: 'text', text: 'x {{1}}', example: null } })).toThrow()
    expect(() => InboxTemplateWriteSchema.parse({ ...STANDARD, name: 'Bad Name' })).toThrow()
  })

  it('counts placeholders', () => {
    expect(templatePlaceholderCount('a {{2}} b {{1}}')).toBe(2)
    expect(templatePlaceholderCount('none')).toBe(0)
  })
})

describe('InboxTemplateSchema', () => {
  it('parses a synced template with a media header', () => {
    const template = {
      id: 1, name: 'offer', language: 'ar', category: 'marketing', status: 'rejected', status_reason: 'INVALID_FORMAT',
      quality: 'unknown', header: { type: 'image', example_attachment: null }, body: 'خصم {{1}}', body_examples: ['20%'],
      footer: null, buttons: [{ type: 'copy_code', example: 'SALE20' }], add_security_recommendation: false,
      code_expiration_minutes: null, otp_button_text: null, param_count: 1, editable: true, supported: true,
    }
    expect(InboxTemplateSchema.parse(template)).toEqual(template)
  })

  it('reads a WhatsApp Manager template whose values break the write rules', () => {
    const buttons = [{ type: 'url', text: 'Site', url: 'http://example.com/{{1}}', example: null }, { type: 'copy_code', example: '' }]
    const template = {
      id: 2, name: 'legacy', language: 'en', category: 'utility', status: 'approved', status_reason: null, quality: 'green',
      header: null, body: 'Hi', body_examples: [], footer: null, buttons, add_security_recommendation: false,
      code_expiration_minutes: null, otp_button_text: null, param_count: 0, editable: true, supported: true,
    }
    expect(InboxTemplateSchema.parse(template)).toEqual(template)
  })
})

describe('InboxReplyCreateSchema template member', () => {
  it('carries header and button parameters', () => {
    const reply = { template_id: 3, params: ['سارة'], header_attachment_id: 9, button_params: [{ index: 2, value: '42' }] }
    expect(InboxReplyCreateSchema.parse(reply)).toEqual(reply)
    expect(() => InboxReplyCreateSchema.parse({ ...reply, reply_to_id: 4 })).toThrow()
  })
})

describe('automation schemas', () => {
  const RULE = {
    channel_id: null, name: 'Hours', active: true, match_kind: 'contains', keywords: ['الدوام', 'hours'], option_id: null,
    flow_field_key: null, flow_answer_value: null,
    hours: 'any', stop: true, reply: { body: 'نعمل من 9 إلى 5' }, resolve: false, flow_id: null,
    team_id: null, assignee_id: null, tag_ids: [], priority: null,
  }

  it('accepts a keyword rule, an option rule and an order rule', () => {
    expect(InboxRuleWriteSchema.parse(RULE)).toEqual(RULE)
    const option = { ...RULE, match_kind: 'option', keywords: [], option_id: 'menu_booking', reply: null, team_id: 3 }
    expect(InboxRuleWriteSchema.parse(option)).toEqual(option)
    const order = { ...RULE, match_kind: 'order', keywords: [], reply: null, team_id: 3 }
    expect(InboxRuleWriteSchema.parse(order)).toEqual(order)
  })

  it('rejects mismatched match fields and rules without an action', () => {
    expect(() => InboxRuleWriteSchema.parse({ ...RULE, keywords: [] })).toThrow()
    expect(() => InboxRuleWriteSchema.parse({ ...RULE, match_kind: 'option', option_id: 'x' })).toThrow()
    expect(() => InboxRuleWriteSchema.parse({ ...RULE, reply: null })).toThrow()
    expect(() => InboxRuleWriteSchema.parse({ ...RULE, flow_field_key: 'service', flow_answer_value: 'o1' })).toThrow()
    expect(() => InboxRuleWriteSchema.parse({ ...RULE, match_kind: 'order', keywords: [], flow_field_key: 'service', flow_answer_value: 'o1' })).toThrow()
  })

  it('validates the read rule schema with flow answer fields', () => {
    const readRule = {
      id: 10, company_id: 1, sequence: 1, channel: null, name: 'Hours', active: true, match_kind: 'contains', keywords: ['hours'],
      option_id: null, flow_field_key: null, flow_answer_value: null, hours: 'any', stop: true,
      reply: { body: '9-5' }, resolve: false, flow: null, team: null, assignee: null, tags: [], priority: null,
    }
    expect(InboxRuleSchema.parse(readRule)).toEqual(readRule)
    const { flow_field_key: _key, ...missingFieldKey } = readRule
    expect(InboxRuleSchema.safeParse(missingFieldKey).success).toBe(false)
    const { company_id: _company, ...missingCompany } = readRule
    expect(InboxRuleSchema.safeParse(missingCompany).success).toBe(false)
  })

  it('validates working hours ranges', () => {
    const hours = { timezone: 'Asia/Riyadh', days: [{ weekday: 6, from: '09:00', to: '17:00' }], holidays: [{ name: 'العيد', date_from: '2027-03-20', date_to: '2027-03-23' }] }
    expect(InboxWorkingHoursSchema.parse(hours)).toEqual(hours)
    expect(() => InboxWorkingHoursSchema.parse({ ...hours, days: [{ weekday: 1, from: '17:00', to: '09:00' }] })).toThrow()
  })

  it('needs content for an enabled automatic message', () => {
    const automation = {
      welcome: { enabled: true, idle_days: 0, content: { body: 'أهلًا' } },
      away: { enabled: true, repeat_hours: 12, content: null },
      csat: { enabled: false, question: 'كيف كانت الخدمة؟', good: 'ممتازة', neutral: 'مقبولة', bad: 'سيئة' },
    }
    expect(() => InboxChannelAutomationSchema.parse(automation)).toThrow()
    const fixed = { ...automation, away: { ...automation.away, content: { body: 'نحن خارج الدوام' } } }
    expect(InboxChannelAutomationSchema.parse(fixed)).toEqual(fixed)
  })

  it('carries the assignment policy in settings', () => {
    const settings = { visibility_policy: 'team', auto_close_hours: 72, retention_months: 24, assignment_policy: 'round_robin', first_response_alert_minutes: 15, report_retention_months: 36, agent_shifts_enabled: true, unavailable_release: 'release' }
    expect(InboxSettingsSchema.parse(settings)).toEqual(settings)
    expect(InboxSettingsPatchSchema.parse({ agent_shifts_enabled: false, unavailable_release: 'keep' })).toEqual({ agent_shifts_enabled: false, unavailable_release: 'keep' })
    expect(InboxSettingsPatchSchema.safeParse({ unavailable_release: 'drop' }).success).toBe(false)
  })
})

describe('InboxTeamSchema and InboxTeamWriteSchema', () => {
  const TEAM = { id: 7, name: 'Support', members: [{ id: 4, name: 'منى' }], assignment_policy: null }
  const TEAM_WRITE = { name: 'Support', member_ids: [4], assignment_policy: null }

  it('accepts null and every assignment policy on read and write', () => {
    for (const assignment_policy of [null, 'manual', 'round_robin', 'least_open'] as const) {
      expect(InboxTeamSchema.parse({ ...TEAM, assignment_policy })).toEqual({ ...TEAM, assignment_policy })
      expect(InboxTeamWriteSchema.parse({ ...TEAM_WRITE, assignment_policy })).toEqual({ ...TEAM_WRITE, assignment_policy })
    }
  })

  it('rejects invalid, omitted or extra fields on team read and write', () => {
    for (const bad of ['random', '', 123]) {
      expect(InboxTeamSchema.safeParse({ ...TEAM, assignment_policy: bad }).success).toBe(false)
      expect(InboxTeamWriteSchema.safeParse({ ...TEAM_WRITE, assignment_policy: bad }).success).toBe(false)
    }
    const { assignment_policy: _a, ...teamWithoutPolicy } = TEAM
    const { assignment_policy: _b, ...writeWithoutPolicy } = TEAM_WRITE
    expect(InboxTeamSchema.safeParse(teamWithoutPolicy).success).toBe(false)
    expect(InboxTeamWriteSchema.safeParse(writeWithoutPolicy).success).toBe(false)
    expect(InboxTeamSchema.safeParse({ ...TEAM, extra: true }).success).toBe(false)
    expect(InboxTeamWriteSchema.safeParse({ ...TEAM_WRITE, extra: true }).success).toBe(false)
  })
})

describe('inbox agent availability', () => {
  const agent = { id: 4, name: 'منى', available: true, in_shift: false, effective_available: false }

  it('lists agents with their manual, shift and effective status', () => {
    expect(InboxAgentListSchema.parse({ items: [agent], total: 1 }).items[0]).toEqual(agent)
    expect(InboxAgentListSchema.safeParse({ items: [{ id: 4, name: 'منى' }], total: 1 }).success).toBe(false)
  })

  it('accepts only the available flag in the availability patch', () => {
    expect(InboxAgentAvailabilityPatchSchema.parse({ available: false })).toEqual({ available: false })
    expect(InboxAgentAvailabilityPatchSchema.safeParse({ available: false, in_shift: true }).success).toBe(false)
  })

  it('validates the ranges of a shift like the working hours do', () => {
    const range = { weekday: 0, from: '08:00', to: '16:00' }
    expect(InboxAgentShiftsSchema.parse({ ranges: [range] })).toEqual({ ranges: [range] })
    expect(InboxAgentShiftsSchema.parse({ ranges: [] })).toEqual({ ranges: [] })
    expect(InboxAgentShiftsSchema.safeParse({ ranges: [{ ...range, to: '07:00' }] }).success).toBe(false)
    expect(InboxAgentShiftsSchema.safeParse({ ranges: [{ ...range, weekday: 7 }] }).success).toBe(false)
  })
})

describe('InboxContactDetailSchema', () => {
  const contact = { id: 5, name: 'Mona', phone: '+966501234567', email: null, erased: false }

  it('is the contact with its linked customer, or null', () => {
    expect(InboxContactDetailSchema.parse({ ...contact, customer: null }).customer).toBeNull()
    expect(InboxContactDetailSchema.parse({ ...contact, customer: { id: 9, name: 'Mona Co' } }).customer).toEqual({ id: 9, name: 'Mona Co' })
    expect(() => InboxContactDetailSchema.parse(contact)).toThrow()
    expect(() => InboxContactDetailSchema.parse({ ...contact, customer: { id: 9, name: 'x', phone: '1' } })).toThrow()
  })
})

describe('InboxPresetPreviewSchema', () => {
  const PREVIEW = {
    key: 'clinic',
    applied: false,
    teams: [{ name: 'الاستقبال', exists: true }],
    tags: [{ name: 'استفسار', exists: false }],
    canned_replies: [{ shortcut: 'hours', body: 'ساعات الدوام: نستقبل رسائلكم في أي وقت.', exists: false }],
    welcome: { body: 'أهلًا', buttons: ['حجز موعد', 'ساعات الدوام', 'التحدث مع موظف'] },
    away: { body: 'نحن خارج الدوام' },
    rules: [{ name: 'قائمة: حجز موعد', button: 'حجز موعد', reply: 'يسعدنا حجز موعد لك', team: 'المواعيد', tags: ['حجز موعد'], exists: false }],
    campaigns: { stop_keywords: ['إيقاف التذكيرات'], start_keywords: ['تفعيل العروض'], stop_reply: 'تم الإيقاف', start_reply: 'تم التفعيل' },
    settings: null,
  }

  it('accepts a preview and a policy change, and rejects an unknown preset, a fourth button or a stray field', () => {
    expect(InboxPresetPreviewSchema.parse(PREVIEW)).toEqual(PREVIEW)
    const policy = { visibility_policy: 'assigned_only', retention_months: 60 }
    expect(InboxPresetPreviewSchema.parse({ ...PREVIEW, settings: policy }).settings).toEqual(policy)
    expect(InboxPresetPreviewSchema.safeParse({ ...PREVIEW, key: 'bank' }).success).toBe(false)
    expect(InboxPresetPreviewSchema.safeParse({ ...PREVIEW, welcome: { ...PREVIEW.welcome, buttons: ['a', 'b', 'c', 'd'] } }).success).toBe(false)
    expect(InboxPresetPreviewSchema.safeParse({ ...PREVIEW, extra: 1 }).success).toBe(false)
  })
})

describe('an erased thread', () => {
  const erased = (id: number, extra: Record<string, unknown> = {}) => ({
    id, direction: 'out', kind: 'text', body: '[erased]', author: null, template: null, delivery_state: 'sent', error: null,
    error_code: null, media_failed: false, unconfirmed: false, attachments: [], reply_to: null,
    reactions: { customer: null, agent: null }, location: null, interactive: null, selected_option: null, flow_response: null,
    automated: false, commerce: null, campaign: null, created_at: '2026-11-20T09:00:00Z', ...extra,
  })

  it('parses interactive, commerce, location and template messages as plain erased text', () => {
    const thread = [
      erased(1), erased(2), erased(3), erased(4), erased(5, { direction: 'in' }),
      erased(6, { kind: 'template', template: { name: 'otp', header_text: null, footer: null, buttons: [] } }),
      erased(7, {
        kind: 'flow_response', direction: 'in',
        flow_response: {
          id: 1, flow: null, conversation_id: 2, contact: { id: 3, name: 'Erased contact 3', erased: true }, request_message_id: null,
          message_id: 7, submitted_at: '2026-11-20T09:00:00Z',
          answers: [{ key: 'day', label: 'Day', kind: 'date', value: null }, { key: 'name', label: 'Name', kind: 'text_input', value: '' }],
        },
      }),
    ]
    expect(InboxMessageListSchema.safeParse({ items: thread, total: thread.length }).success).toBe(true)
  })

  it('still rejects an interactive block with nothing left in it', () => {
    expect(InboxMessageListSchema.safeParse({
      items: [erased(1, { kind: 'interactive', interactive: { type: 'buttons', body: '[erased]', header: null, footer: null, buttons: [] } })],
      total: 1,
    }).success).toBe(false)
  })
})
