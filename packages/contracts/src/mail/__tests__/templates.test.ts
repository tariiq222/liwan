import {
  MessageTemplateChannelSchema,
  MessageTemplateDraftSchema,
  MessageTemplateLangSchema,
  MessageTemplateListSchema,
  MessageTemplatePatchSchema,
  MessageTemplatePreviewSchema,
  MessageTemplateResetSchema,
  MessageTemplateSchema,
  MessageTemplateTestEmailSchema,
  MessageTemplateTestResultSchema,
  MessageTemplateTestSchema,
  MessageTemplateTestSmsSchema,
  MessageTemplateValuesSchema,
  MessageTemplateVariableSchema,
  SmsEncodingSchema,
  SmsMetricsSchema,
} from '../index'

const VALID_SID = 'HX0123456789abcdefABCDEF0123456789'

const PREVIEW = {
  subject_ar: 'فاتورة رقم INV-001',
  subject_en: 'Invoice INV-001',
  body_ar: 'مرحبًا سارة، فاتورتك جاهزة.',
  body_en: 'Hello Sara, your invoice is ready.',
  sms_ar: 'فاتورتك INV-001 جاهزة.',
  sms_en: 'Your invoice INV-001 is ready.',
}

const VALUES = {
  ...PREVIEW,
  whatsapp_template_sid: null as string | null,
}

const TEMPLATE = {
  key: 'finance.invoice_sent',
  app: 'finance',
  owner: 'liwan_finance',
  channels: ['email', 'sms', 'whatsapp'],
  auto_channels: ['email'],
  title_ar: 'إرسال الفاتورة',
  title_en: 'Invoice sent',
  description_ar: 'يرسل عند إصدار فاتورة للعميل.',
  description_en: 'Sent when an invoice is issued to a customer.',
  is_customized: false,
  revision: 0,
  updated_at: null as string | null,
  variables: [
    {
      key: 'customer_name',
      label_ar: 'اسم العميل',
      label_en: 'Customer name',
      sample_ar: 'سارة',
      sample_en: 'Sara',
    },
  ],
  values: VALUES,
  defaults: VALUES,
  preview: PREVIEW,
  sms_metrics: {
    ar: { encoding: 'ucs2', chars: 23, segments: 1, per_segment: 70 },
    en: { encoding: 'gsm7', chars: 30, segments: 1, per_segment: 160 },
  },
}

describe('enum schemas', () => {
  it('accepts valid channels, langs and encodings and rejects unknown values', () => {
    expect(MessageTemplateChannelSchema.parse('email')).toBe('email')
    expect(MessageTemplateChannelSchema.parse('sms')).toBe('sms')
    expect(MessageTemplateChannelSchema.parse('whatsapp')).toBe('whatsapp')
    expect(MessageTemplateChannelSchema.safeParse('push').success).toBe(false)

    expect(MessageTemplateLangSchema.parse('ar')).toBe('ar')
    expect(MessageTemplateLangSchema.parse('en')).toBe('en')
    expect(MessageTemplateLangSchema.safeParse('fr').success).toBe(false)

    expect(SmsEncodingSchema.parse('gsm7')).toBe('gsm7')
    expect(SmsEncodingSchema.parse('ucs2')).toBe('ucs2')
    expect(SmsEncodingSchema.safeParse('utf8').success).toBe(false)
  })
})

describe('SmsMetricsSchema', () => {
  it('accepts zero-length metrics and multi-segment metrics', () => {
    const empty = { encoding: 'gsm7', chars: 0, segments: 0, per_segment: 160 }
    expect(SmsMetricsSchema.parse(empty)).toEqual(empty)
    const multi = { encoding: 'ucs2', chars: 134, segments: 2, per_segment: 67 }
    expect(SmsMetricsSchema.parse(multi)).toEqual(multi)
  })

  it('rejects invalid counts, non-integers, unknown encoding and extra keys', () => {
    expect(SmsMetricsSchema.safeParse({ encoding: 'gsm7', chars: -1, segments: 0, per_segment: 160 }).success).toBe(false)
    expect(SmsMetricsSchema.safeParse({ encoding: 'gsm7', chars: 10, segments: -1, per_segment: 160 }).success).toBe(false)
    expect(SmsMetricsSchema.safeParse({ encoding: 'gsm7', chars: 10, segments: 1, per_segment: 0 }).success).toBe(false)
    expect(SmsMetricsSchema.safeParse({ encoding: 'gsm7', chars: 1.5, segments: 1, per_segment: 160 }).success).toBe(false)
    expect(SmsMetricsSchema.safeParse({ encoding: 'ucs2', chars: 10, segments: 1, per_segment: 70, extra: 1 }).success).toBe(false)
  })
})

describe('MessageTemplateVariableSchema', () => {
  it('accepts snake_case keys and empty samples', () => {
    const variable = { key: 'a1_b2', label_ar: 'تسمية', label_en: 'Label', sample_ar: '', sample_en: '' }
    expect(MessageTemplateVariableSchema.parse(variable)).toEqual(variable)
  })

  it('rejects malformed keys, empty labels and extra keys', () => {
    const base = TEMPLATE.variables[0]!
    expect(MessageTemplateVariableSchema.safeParse({ ...base, key: 'CustomerName' }).success).toBe(false)
    expect(MessageTemplateVariableSchema.safeParse({ ...base, key: '1name' }).success).toBe(false)
    expect(MessageTemplateVariableSchema.safeParse({ ...base, key: '_name' }).success).toBe(false)
    expect(MessageTemplateVariableSchema.safeParse({ ...base, key: 'a.b' }).success).toBe(false)
    expect(MessageTemplateVariableSchema.safeParse({ ...base, label_ar: '' }).success).toBe(false)
    expect(MessageTemplateVariableSchema.safeParse({ ...base, label_en: '' }).success).toBe(false)
    expect(MessageTemplateVariableSchema.safeParse({ ...base, required: true }).success).toBe(false)
  })
})

describe('MessageTemplateValuesSchema and MessageTemplatePreviewSchema', () => {
  it('accepts null and valid HX WhatsApp template SIDs', () => {
    expect(MessageTemplateValuesSchema.parse(VALUES)).toEqual(VALUES)
    const withSid = { ...VALUES, whatsapp_template_sid: VALID_SID }
    expect(MessageTemplateValuesSchema.parse(withSid)).toEqual(withSid)
    expect(MessageTemplatePreviewSchema.parse(PREVIEW)).toEqual(PREVIEW)
  })

  it('rejects invalid WhatsApp template SIDs and extra fields', () => {
    expect(MessageTemplateValuesSchema.safeParse({ ...VALUES, whatsapp_template_sid: '' }).success).toBe(false)
    expect(MessageTemplateValuesSchema.safeParse({ ...VALUES, whatsapp_template_sid: `hx${'a'.repeat(32)}` }).success).toBe(false)
    expect(MessageTemplateValuesSchema.safeParse({ ...VALUES, whatsapp_template_sid: `HX${'a'.repeat(31)}` }).success).toBe(false)
    expect(MessageTemplateValuesSchema.safeParse({ ...VALUES, whatsapp_template_sid: `HX${'a'.repeat(33)}` }).success).toBe(false)
    expect(MessageTemplateValuesSchema.safeParse({ ...VALUES, whatsapp_template_sid: `HX${'a'.repeat(31)}g` }).success).toBe(false)
    expect(MessageTemplateValuesSchema.safeParse({ ...VALUES, extra: 'x' }).success).toBe(false)
    expect(MessageTemplatePreviewSchema.safeParse({ ...PREVIEW, whatsapp_template_sid: null }).success).toBe(false)
  })
})

describe('MessageTemplateSchema and MessageTemplateListSchema', () => {
  it('accepts default and customized templates and list envelopes', () => {
    expect(MessageTemplateSchema.parse(TEMPLATE)).toEqual(TEMPLATE)
    const customized = {
      ...TEMPLATE,
      auto_channels: [],
      is_customized: true,
      revision: 3,
      updated_at: '2026-12-25T10:30:00Z',
      variables: [],
      values: { ...VALUES, whatsapp_template_sid: VALID_SID },
    }
    expect(MessageTemplateSchema.parse(customized)).toEqual(customized)
    expect(MessageTemplateListSchema.parse({ items: [TEMPLATE, customized], total: 2 }).total).toBe(2)
    expect(MessageTemplateListSchema.parse({ items: [], total: 0 })).toEqual({ items: [], total: 0 })
  })

  it('rejects malformed keys, empty channels, invalid updated_at, extra keys and invalid list totals', () => {
    expect(MessageTemplateSchema.safeParse({ ...TEMPLATE, key: 'invoice_sent' }).success).toBe(false)
    expect(MessageTemplateSchema.safeParse({ ...TEMPLATE, key: 'a.b.c' }).success).toBe(false)
    expect(MessageTemplateSchema.safeParse({ ...TEMPLATE, key: 'Finance.invoice_sent' }).success).toBe(false)
    expect(MessageTemplateSchema.safeParse({ ...TEMPLATE, key: '1a.b' }).success).toBe(false)
    expect(MessageTemplateSchema.safeParse({ ...TEMPLATE, channels: [] }).success).toBe(false)
    expect(MessageTemplateSchema.safeParse({ ...TEMPLATE, app: '' }).success).toBe(false)
    expect(MessageTemplateSchema.safeParse({ ...TEMPLATE, owner: '' }).success).toBe(false)
    expect(MessageTemplateSchema.safeParse({ ...TEMPLATE, updated_at: '' }).success).toBe(false)
    expect(MessageTemplateSchema.safeParse({ ...TEMPLATE, revision: -1 }).success).toBe(false)
    expect(MessageTemplateSchema.safeParse({ ...TEMPLATE, sms_metrics: { ar: TEMPLATE.sms_metrics.ar } }).success).toBe(false)
    expect(MessageTemplateSchema.safeParse({
      ...TEMPLATE,
      sms_metrics: { ...TEMPLATE.sms_metrics, fr: TEMPLATE.sms_metrics.en },
    }).success).toBe(false)
    expect(MessageTemplateSchema.safeParse({ ...TEMPLATE, extra: true }).success).toBe(false)
    expect(MessageTemplateListSchema.safeParse({ items: [], total: -1 }).success).toBe(false)
    expect(MessageTemplateListSchema.safeParse({ items: [], total: 0, next: null }).success).toBe(false)
  })
})

describe('MessageTemplatePatchSchema, MessageTemplateResetSchema and MessageTemplateDraftSchema', () => {
  it('accepts valid patch, reset and draft payloads at boundary lengths', () => {
    expect(MessageTemplatePatchSchema.parse({ revision: 0 })).toEqual({ revision: 0 })
    const fullPatch = {
      revision: 2,
      subject_ar: 'أ'.repeat(200),
      subject_en: 'a'.repeat(200),
      body_ar: 'ب'.repeat(4000),
      body_en: 'b'.repeat(4000),
      sms_ar: 'ج'.repeat(1000),
      sms_en: 'c'.repeat(1000),
      whatsapp_template_sid: VALID_SID,
    }
    expect(MessageTemplatePatchSchema.parse(fullPatch)).toEqual(fullPatch)
    expect(MessageTemplatePatchSchema.parse({ revision: 2, whatsapp_template_sid: null })).toEqual({
      revision: 2,
      whatsapp_template_sid: null,
    })

    expect(MessageTemplateResetSchema.parse({ revision: 5 })).toEqual({ revision: 5 })
    expect(MessageTemplateDraftSchema.parse({})).toEqual({})
    expect(MessageTemplateDraftSchema.parse({ subject_en: 'Hi', sms_en: 'Short' })).toEqual({
      subject_en: 'Hi',
      sms_en: 'Short',
    })
  })

  it('rejects over-length strings, bad revision, bad SID and extra keys', () => {
    expect(MessageTemplatePatchSchema.safeParse({}).success).toBe(false)
    expect(MessageTemplatePatchSchema.safeParse({ revision: -1 }).success).toBe(false)
    expect(MessageTemplatePatchSchema.safeParse({ revision: 0, subject_ar: 'a'.repeat(201) }).success).toBe(false)
    expect(MessageTemplatePatchSchema.safeParse({ revision: 0, subject_en: 'a'.repeat(201) }).success).toBe(false)
    expect(MessageTemplatePatchSchema.safeParse({ revision: 0, body_ar: 'a'.repeat(4001) }).success).toBe(false)
    expect(MessageTemplatePatchSchema.safeParse({ revision: 0, body_en: 'a'.repeat(4001) }).success).toBe(false)
    expect(MessageTemplatePatchSchema.safeParse({ revision: 0, sms_ar: 'a'.repeat(1001) }).success).toBe(false)
    expect(MessageTemplatePatchSchema.safeParse({ revision: 0, sms_en: 'a'.repeat(1001) }).success).toBe(false)
    expect(MessageTemplatePatchSchema.safeParse({ revision: 0, whatsapp_template_sid: 'BAD' }).success).toBe(false)
    expect(MessageTemplatePatchSchema.safeParse({ revision: 0, key: 'finance.invoice_sent' }).success).toBe(false)

    expect(MessageTemplateResetSchema.safeParse({}).success).toBe(false)
    expect(MessageTemplateResetSchema.safeParse({ revision: -1 }).success).toBe(false)
    expect(MessageTemplateResetSchema.safeParse({ revision: 1, force: true }).success).toBe(false)

    expect(MessageTemplateDraftSchema.safeParse({ sms_ar: 'a'.repeat(1001) }).success).toBe(false)
    expect(MessageTemplateDraftSchema.safeParse({ whatsapp_template_sid: VALID_SID }).success).toBe(false)
    expect(MessageTemplateDraftSchema.safeParse({ revision: 1 }).success).toBe(false)
  })
})

describe('MessageTemplateTestSchema and MessageTemplateTestResultSchema', () => {
  it('accepts email and sms test requests and trims sms recipient', () => {
    expect(MessageTemplateTestEmailSchema.parse({ channel: 'email' })).toEqual({ channel: 'email' })
    expect(MessageTemplateTestSchema.parse({
      channel: 'email',
      lang: 'ar',
      draft: { subject_ar: 'تجربة' },
    })).toEqual({
      channel: 'email',
      lang: 'ar',
      draft: { subject_ar: 'تجربة' },
    })

    expect(MessageTemplateTestSmsSchema.parse({
      channel: 'sms',
      to: '  +966501234567  ',
    })).toEqual({
      channel: 'sms',
      to: '+966501234567',
    })
    expect(MessageTemplateTestSchema.parse({
      channel: 'sms',
      lang: 'en',
      to: '+966501234567',
      sender_id: 7,
      draft: { sms_en: 'Test message' },
    })).toEqual({
      channel: 'sms',
      lang: 'en',
      to: '+966501234567',
      sender_id: 7,
      draft: { sms_en: 'Test message' },
    })
  })

  it('rejects invalid test request channels, missing/invalid sms fields and extra keys', () => {
    expect(MessageTemplateTestSchema.safeParse({ channel: 'whatsapp' }).success).toBe(false)
    expect(MessageTemplateTestSchema.safeParse({ channel: 'email', to: '+966501234567' }).success).toBe(false)
    expect(MessageTemplateTestSchema.safeParse({ channel: 'email', lang: 'fr' }).success).toBe(false)
    expect(MessageTemplateTestSchema.safeParse({ channel: 'sms' }).success).toBe(false)
    expect(MessageTemplateTestSchema.safeParse({ channel: 'sms', to: '   ' }).success).toBe(false)
    expect(MessageTemplateTestSchema.safeParse({ channel: 'sms', to: '1'.repeat(33) }).success).toBe(false)
    expect(MessageTemplateTestSchema.safeParse({ channel: 'sms', to: '+966501234567', sender_id: 0 }).success).toBe(false)
    expect(MessageTemplateTestSchema.safeParse({ channel: 'sms', to: '+966501234567', extra: 1 }).success).toBe(false)
  })

  it('accepts email and sms test results and rejects mismatched or extra fields', () => {
    expect(MessageTemplateTestResultSchema.parse({
      channel: 'email',
      mail_id: 12,
      state: 'outgoing',
    })).toEqual({
      channel: 'email',
      mail_id: 12,
      state: 'outgoing',
    })
    expect(MessageTemplateTestResultSchema.parse({
      channel: 'sms',
      message_id: 34,
      state: 'queued',
      segments: 2,
    })).toEqual({
      channel: 'sms',
      message_id: 34,
      state: 'queued',
      segments: 2,
    })

    expect(MessageTemplateTestResultSchema.safeParse({ channel: 'email', mail_id: 0, state: 'outgoing' }).success).toBe(false)
    expect(MessageTemplateTestResultSchema.safeParse({ channel: 'email', mail_id: 12, state: '' }).success).toBe(false)
    expect(MessageTemplateTestResultSchema.safeParse({ channel: 'email', message_id: 12, state: 'outgoing' }).success).toBe(false)
    expect(MessageTemplateTestResultSchema.safeParse({ channel: 'email', mail_id: 12, state: 'outgoing', segments: 1 }).success).toBe(false)
    expect(MessageTemplateTestResultSchema.safeParse({ channel: 'sms', message_id: 0, state: 'queued', segments: 1 }).success).toBe(false)
    expect(MessageTemplateTestResultSchema.safeParse({ channel: 'sms', message_id: 34, state: 'queued', segments: -1 }).success).toBe(false)
    expect(MessageTemplateTestResultSchema.safeParse({ channel: 'sms', message_id: 34, state: 'queued', segments: 1, extra: true }).success).toBe(false)
    expect(MessageTemplateTestResultSchema.safeParse({ channel: 'whatsapp', message_id: 1, state: 'sent', segments: 1 }).success).toBe(false)
  })
})
