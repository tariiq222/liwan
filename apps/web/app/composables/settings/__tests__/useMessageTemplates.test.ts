import { ref } from 'vue'
import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  MessageTemplateListSchema,
  MessageTemplateSchema,
  MessageTemplateTestResultSchema,
  type MessageTemplate,
  type MessageTemplateVariable,
} from '@liwan/contracts'
import { ApiError } from '../../useApi'
import arSettings from '../../../../i18n/locales/ar/settings.json'
import enSettings from '../../../../i18n/locales/en/settings.json'
import {
  computeSmsMetrics,
  findInvalidPlaceholders,
  hasLineBreak,
  messageTemplateErrorKey,
  messageTemplateKeys,
  renderTemplatePreview,
  useMessageTemplate,
  useMessageTemplates,
  useResetMessageTemplate,
  useTestMessageTemplate,
  useUpdateMessageTemplate,
} from '../useMessageTemplates'

const mocks = vi.hoisted(() => ({
  api: vi.fn(),
  client: {
    cancelQueries: vi.fn(async () => {}),
    setQueryData: vi.fn(),
    invalidateQueries: vi.fn(async () => {}),
  },
}))

vi.mock('@tanstack/vue-query', async original => ({
  ...await original<object>(),
  useQuery: (options: unknown) => options,
  useMutation: (options: unknown) => options,
  useQueryClient: () => mocks.client,
}))

type QueryOptions = {
  queryKey: { value: readonly unknown[] }
  enabled: { value: boolean }
  queryFn: () => Promise<unknown>
  retry: boolean
}
type MutationOptions<TInput, TOutput> = {
  mutationFn: (input: TInput) => Promise<TOutput>
}

const sampleVariables: readonly MessageTemplateVariable[] = [
  { key: 'customer_name', label_ar: 'اسم العميل', label_en: 'Customer name', sample_ar: 'شركة النخيل', sample_en: 'Al-Nakheel Co.' },
  { key: 'amount', label_ar: 'المبلغ', label_en: 'Amount', sample_ar: '1,250 ر.س', sample_en: 'SAR 1,250' },
  { key: 'invoice_ref', label_ar: 'رقم الفاتورة', label_en: 'Invoice reference', sample_ar: 'INV-2026-001', sample_en: 'INV-2026-001' },
]

const sampleTemplate: MessageTemplate = MessageTemplateSchema.parse({
  key: 'finance.payment_reminder',
  app: 'finance',
  owner: 'liwan_finance',
  channels: ['email', 'sms'],
  auto_channels: ['email'],
  title_ar: 'تذكير سداد فاتورة',
  title_en: 'Invoice payment reminder',
  description_ar: 'يُرسل قبل استحقاق الفاتورة.',
  description_en: 'Sent before an invoice is due.',
  is_customized: true,
  revision: 2,
  updated_at: '2026-12-25T10:00:00Z',
  variables: [...sampleVariables],
  values: {
    subject_ar: 'تذكير سداد {{invoice_ref}}',
    subject_en: 'Payment reminder {{invoice_ref}}',
    body_ar: 'مرحبًا {{customer_name}}، المبلغ {{amount}}.',
    body_en: 'Hello {{customer_name}}, amount {{amount}}.',
    sms_ar: 'تذكير: فاتورة {{invoice_ref}} بمبلغ {{amount}}.',
    sms_en: 'Reminder: invoice {{invoice_ref}} for {{amount}}.',
    whatsapp_template_sid: null,
  },
  defaults: {
    subject_ar: 'تذكير سداد {{invoice_ref}}',
    subject_en: 'Payment reminder {{invoice_ref}}',
    body_ar: 'مرحبًا {{customer_name}}',
    body_en: 'Hello {{customer_name}}',
    sms_ar: 'فاتورة {{invoice_ref}}',
    sms_en: 'Invoice {{invoice_ref}}',
    whatsapp_template_sid: null,
  },
  preview: {
    subject_ar: 'تذكير سداد INV-2026-001',
    subject_en: 'Payment reminder INV-2026-001',
    body_ar: 'مرحبًا شركة النخيل، المبلغ 1,250 ر.س.',
    body_en: 'Hello Al-Nakheel Co., amount SAR 1,250.',
    sms_ar: 'تذكير: فاتورة INV-2026-001 بمبلغ 1,250 ر.س.',
    sms_en: 'Reminder: invoice INV-2026-001 for SAR 1,250.',
  },
  sms_metrics: {
    ar: { encoding: 'ucs2', chars: 44, segments: 1, per_segment: 70 },
    en: { encoding: 'gsm7', chars: 48, segments: 1, per_segment: 160 },
  },
})

function stubApi() {
  vi.stubGlobal('useApi', () => ({ $api: mocks.api }))
}

function collectLeafKeys(value: unknown, prefix = ''): string[] {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return [prefix]
  return Object.entries(value as Record<string, unknown>)
    .sort(([a], [b]) => a.localeCompare(b))
    .flatMap(([key, child]) => collectLeafKeys(child, prefix ? `${prefix}.${key}` : key))
}

function readByPath(root: Record<string, unknown>, path: string): unknown {
  return path.split('.').reduce<unknown>((node, part) => (
    node && typeof node === 'object' ? (node as Record<string, unknown>)[part] : undefined
  ), root)
}

afterEach(() => {
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

describe('computeSmsMetrics', () => {
  it('returns zero segments for empty text', () => {
    expect(computeSmsMetrics('')).toEqual({ encoding: 'gsm7', chars: 0, segments: 0, per_segment: 160 })
  })

  it('measures GSM-7 basic text at exact single- and multi-segment boundaries', () => {
    expect(computeSmsMetrics('Hello')).toEqual({ encoding: 'gsm7', chars: 5, segments: 1, per_segment: 160 })
    expect(computeSmsMetrics('a'.repeat(160))).toEqual({ encoding: 'gsm7', chars: 160, segments: 1, per_segment: 160 })
    expect(computeSmsMetrics('a'.repeat(161))).toEqual({ encoding: 'gsm7', chars: 161, segments: 2, per_segment: 153 })
    expect(computeSmsMetrics('a'.repeat(306))).toEqual({ encoding: 'gsm7', chars: 306, segments: 2, per_segment: 153 })
    expect(computeSmsMetrics('a'.repeat(307))).toEqual({ encoding: 'gsm7', chars: 307, segments: 3, per_segment: 153 })
    // Greek and accented GSM-7 basic characters stay in gsm7 (1 septet each).
    const gsmBasicSample = '@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ¡ÄÖÑÜ§¿äöñüà'
    expect(computeSmsMetrics(gsmBasicSample)).toEqual({
      encoding: 'gsm7',
      chars: gsmBasicSample.length,
      segments: 1,
      per_segment: 160,
    })
  })

  it('counts GSM-7 extension characters as two septets each', () => {
    const ext = '^{}\\[~]|€\f'
    expect(computeSmsMetrics(ext)).toEqual({ encoding: 'gsm7', chars: ext.length * 2, segments: 1, per_segment: 160 })
    expect(computeSmsMetrics('€'.repeat(80))).toEqual({ encoding: 'gsm7', chars: 160, segments: 1, per_segment: 160 })
    expect(computeSmsMetrics('€'.repeat(81))).toEqual({ encoding: 'gsm7', chars: 162, segments: 2, per_segment: 153 })
  })

  it('switches to UCS-2 for Arabic or astral Unicode and counts UTF-16 code units', () => {
    expect(computeSmsMetrics('مرحبًا')).toEqual({ encoding: 'ucs2', chars: 6, segments: 1, per_segment: 70 })
    expect(computeSmsMetrics('أ'.repeat(70))).toEqual({ encoding: 'ucs2', chars: 70, segments: 1, per_segment: 70 })
    expect(computeSmsMetrics('أ'.repeat(71))).toEqual({ encoding: 'ucs2', chars: 71, segments: 2, per_segment: 67 })
    expect(computeSmsMetrics('أ'.repeat(134))).toEqual({ encoding: 'ucs2', chars: 134, segments: 2, per_segment: 67 })
    expect(computeSmsMetrics('أ'.repeat(135))).toEqual({ encoding: 'ucs2', chars: 135, segments: 3, per_segment: 67 })
    // Astral emoji takes 2 UTF-16 code units, matching Python utf-16-le length // 2.
    expect(computeSmsMetrics('😀')).toEqual({ encoding: 'ucs2', chars: 2, segments: 1, per_segment: 70 })
    expect(computeSmsMetrics('😀'.repeat(35))).toEqual({ encoding: 'ucs2', chars: 70, segments: 1, per_segment: 70 })
    expect(computeSmsMetrics('😀'.repeat(36))).toEqual({ encoding: 'ucs2', chars: 72, segments: 2, per_segment: 67 })
  })
})

describe('renderTemplatePreview', () => {
  it('substitutes Arabic and English sample values with optional inner whitespace', () => {
    expect(renderTemplatePreview('', sampleVariables, 'ar')).toBe('')
    expect(renderTemplatePreview('مرحبًا {{ customer_name }} — {{amount}}', sampleVariables, 'ar'))
      .toBe('مرحبًا شركة النخيل — 1,250 ر.س')
    expect(renderTemplatePreview('Hello {{customer_name}} — {{ amount }}', sampleVariables, 'en'))
      .toBe('Hello Al-Nakheel Co. — SAR 1,250')
  })

  it('performs single-pass replacement with no double interpolation and preserves dollar sequences', () => {
    const trickyVars: readonly MessageTemplateVariable[] = [
      { key: 'first', label_ar: 'أول', label_en: 'First', sample_ar: '{{second}} $& $$', sample_en: '{{second}} $1 $$' },
      { key: 'second', label_ar: 'ثانٍ', label_en: 'Second', sample_ar: 'تم التوسيع', sample_en: 'EXPANDED' },
    ]
    expect(renderTemplatePreview('A={{first}}, B={{second}}', trickyVars, 'ar')).toBe('A={{second}} $& $$, B=تم التوسيع')
    expect(renderTemplatePreview('A={{first}}, B={{second}}', trickyVars, 'en')).toBe('A={{second}} $1 $$, B=EXPANDED')
  })

  it('renders unknown and lowercase prototype-named placeholders as empty strings and leaves non-identifier tokens untouched', () => {
    expect(renderTemplatePreview('x={{unknown}} y={{toString}} z={{constructor}}', sampleVariables, 'en'))
      .toBe('x= y={{toString}} z=')
  })
})

describe('findInvalidPlaceholders', () => {
  const allowed = ['customer_name', 'amount']

  it('accepts empty text and valid placeholders with spaces', () => {
    expect(findInvalidPlaceholders('', allowed)).toEqual([])
    expect(findInvalidPlaceholders('Hello {{customer_name}}, total {{ amount }}', allowed)).toEqual([])
  })

  it('reports unique unknown placeholders and malformed tokens', () => {
    expect(findInvalidPlaceholders('{{foo}} and {{ foo }} and {{bar}}', allowed)).toEqual(['{{foo}}', '{{bar}}'])
    expect(findInvalidPlaceholders('{{ 123 }} {{Upper}} {{ }} {{a-b}} {{ 123 }}', allowed))
      .toEqual(['{{ 123 }}', '{{Upper}}', '{{ }}', '{{a-b}}'])
    expect(findInvalidPlaceholders('{{customer_name\n}} and {{amount\r}}', allowed))
      .toEqual(['{{customer_name\n}}', '{{amount\r}}'])
  })

  it('detects stray unclosed or unmatched brace markers', () => {
    expect(findInvalidPlaceholders('Hello {{customer_name}} {{unclosed', allowed)).toEqual(['{{'])
    expect(findInvalidPlaceholders('Hello {{customer_name}}}}', allowed)).toEqual(['}}'])
    expect(findInvalidPlaceholders('{{ stray }} }} and {{', allowed)).toEqual(['{{stray}}', '{{', '}}'])
    expect(findInvalidPlaceholders('{{{customer_name}}}', allowed)).toEqual(['{{{customer_name}}'])
  })
})

describe('hasLineBreak', () => {
  it('detects all RFC2822 and Unicode line break characters without regex state bugs', () => {
    expect(hasLineBreak('Single line subject')).toBe(false)
    for (const ch of ['\n', '\r', '\r\n', '\v', '\f', '\x85', '\u2028', '\u2029']) {
      expect(hasLineBreak(`a${ch}b`), JSON.stringify(ch)).toBe(true)
      expect(hasLineBreak(`a${ch}b`), `${JSON.stringify(ch)} repeat`).toBe(true)
    }
    expect(hasLineBreak('Clean again')).toBe(false)
  })
})

describe('messageTemplateErrorKey', () => {
  it('maps every backend refusal code to its localized settings.messageTemplates.errors key', () => {
    const expected: Record<string, string> = {
      conflict: 'settings.messageTemplates.errors.conflict',
      forbidden: 'settings.messageTemplates.errors.forbidden',
      not_found: 'settings.messageTemplates.errors.notFound',
      invalid: 'settings.messageTemplates.errors.invalid',
      no_sender: 'settings.messageTemplates.errors.noSender',
      mail_domain_unverified: 'settings.messageTemplates.errors.unverifiedDomain',
      mail_paused: 'settings.messageTemplates.errors.mailPaused',
      sms_unavailable: 'settings.messageTemplates.errors.smsUnavailable',
      no_default_sender: 'settings.messageTemplates.errors.noDefaultSender',
      sender_unavailable: 'settings.messageTemplates.errors.senderUnavailable',
      connection_disabled: 'settings.messageTemplates.errors.connectionDisabled',
      daily_limit_reached: 'settings.messageTemplates.errors.dailyLimit',
      tenant_read_only: 'settings.messageTemplates.errors.readOnly',
      demo_external_disabled: 'settings.messageTemplates.errors.demoDisabled',
    }
    for (const [code, localeKey] of Object.entries(expected)) {
      expect(messageTemplateErrorKey(new ApiError(422, code, 'x')), code).toBe(localeKey)
      expect(typeof readByPath(arSettings as Record<string, unknown>, localeKey), `ar ${localeKey}`).toBe('string')
      expect(typeof readByPath(enSettings as Record<string, unknown>, localeKey), `en ${localeKey}`).toBe('string')
    }
  })

  it('falls back by HTTP status class, then to errors.generic', () => {
    expect(messageTemplateErrorKey(new ApiError(409, 'other', 'x'))).toBe('settings.messageTemplates.errors.conflict')
    expect(messageTemplateErrorKey(new ApiError(403, 'other', 'x'))).toBe('settings.messageTemplates.errors.forbidden')
    expect(messageTemplateErrorKey(new ApiError(404, 'other', 'x'))).toBe('settings.messageTemplates.errors.notFound')
    expect(messageTemplateErrorKey(new ApiError(422, 'other', 'x'))).toBe('settings.messageTemplates.errors.invalid')
    expect(messageTemplateErrorKey(new ApiError(429, 'other', 'x'))).toBe('settings.messageTemplates.errors.dailyLimit')
    expect(messageTemplateErrorKey(new ApiError(500, 'toString', 'x'))).toBe('errors.generic')
    expect(messageTemplateErrorKey(new Error('boom'))).toBe('errors.generic')
    expect(messageTemplateErrorKey(null)).toBe('errors.generic')
  })
})

describe('messageTemplates locale parity', () => {
  it('keeps 100% key parity between ar and en settings.json and removes templatesPhase2Note', () => {
    expect(collectLeafKeys(arSettings.settings.messageTemplates)).toEqual(collectLeafKeys(enSettings.settings.messageTemplates))
    expect('templatesPhase2Note' in arSettings.settings.domains.messaging.sections).toBe(false)
    expect('templatesPhase2Note' in enSettings.settings.domains.messaging.sections).toBe(false)
  })
})

describe('message template query and mutation hooks', () => {
  it('lists templates with optional app filter and omits blank app query params', async () => {
    stubApi()
    const appRef = ref<string | undefined>('  ')
    const q = useMessageTemplates(appRef, true) as unknown as QueryOptions
    expect(q.queryKey.value).toEqual(messageTemplateKeys.list())
    expect(q.enabled.value).toBe(true)
    expect(q.retry).toBe(false)
    mocks.api.mockResolvedValue({ items: [sampleTemplate], total: 1 })
    await q.queryFn()
    expect(mocks.api).toHaveBeenLastCalledWith('/api/v1/settings/message-templates', {
      schema: MessageTemplateListSchema,
    })

    appRef.value = 'finance'
    expect(q.queryKey.value).toEqual(messageTemplateKeys.list('finance'))
    await q.queryFn()
    expect(mocks.api).toHaveBeenLastCalledWith('/api/v1/settings/message-templates', {
      query: { app: 'finance' },
      schema: MessageTemplateListSchema,
    })
  })

  it('fetches one template detail only when key is non-empty and enabled', async () => {
    stubApi()
    const keyRef = ref('')
    const q = useMessageTemplate(keyRef, true) as unknown as QueryOptions
    expect(q.enabled.value).toBe(false)
    expect(q.retry).toBe(false)

    keyRef.value = 'finance.payment_reminder'
    expect(q.enabled.value).toBe(true)
    expect(q.queryKey.value).toEqual(messageTemplateKeys.detail('finance.payment_reminder'))
    mocks.api.mockResolvedValue(sampleTemplate)
    await q.queryFn()
    expect(mocks.api).toHaveBeenCalledWith(
      '/api/v1/settings/message-templates/finance.payment_reminder',
      { schema: MessageTemplateSchema },
    )
  })

  it('updates a template via PATCH, updates detail cache, and invalidates list queries', async () => {
    stubApi()
    mocks.api.mockResolvedValue(sampleTemplate)
    const m = useUpdateMessageTemplate('finance.payment_reminder') as unknown as MutationOptions<Record<string, unknown>, MessageTemplate>
    const result = await m.mutationFn({ revision: 1, subject_en: 'Updated' })
    expect(result).toEqual(sampleTemplate)
    expect(mocks.api).toHaveBeenCalledWith('/api/v1/settings/message-templates/finance.payment_reminder', {
      method: 'PATCH',
      body: { revision: 1, subject_en: 'Updated' },
      schema: MessageTemplateSchema,
    })
    expect(mocks.client.cancelQueries).toHaveBeenCalledWith({
      queryKey: messageTemplateKeys.detail('finance.payment_reminder'),
      exact: true,
    })
    expect(mocks.client.setQueryData).toHaveBeenCalledWith(
      messageTemplateKeys.detail('finance.payment_reminder'),
      sampleTemplate,
    )
    expect(mocks.client.invalidateQueries).toHaveBeenCalledWith({
      queryKey: ['settings', 'message-templates', 'list'],
    })
  })

  it('resets a template via POST /reset, updates detail cache, and invalidates list queries', async () => {
    stubApi()
    const resetTemplate = { ...sampleTemplate, is_customized: false, revision: 0 }
    mocks.api.mockResolvedValue(resetTemplate)
    const m = useResetMessageTemplate(() => 'finance.payment_reminder') as unknown as MutationOptions<{ revision: number }, MessageTemplate>
    const result = await m.mutationFn({ revision: 2 })
    expect(result).toEqual(resetTemplate)
    expect(mocks.api).toHaveBeenCalledWith('/api/v1/settings/message-templates/finance.payment_reminder/reset', {
      method: 'POST',
      body: { revision: 2 },
      schema: MessageTemplateSchema,
    })
    expect(mocks.client.cancelQueries).toHaveBeenCalledWith({
      queryKey: messageTemplateKeys.detail('finance.payment_reminder'),
      exact: true,
    })
    expect(mocks.client.setQueryData).toHaveBeenCalledWith(
      messageTemplateKeys.detail('finance.payment_reminder'),
      resetTemplate,
    )
    expect(mocks.client.invalidateQueries).toHaveBeenCalledWith({
      queryKey: ['settings', 'message-templates', 'list'],
    })
  })

  it('sends email and SMS test messages via POST /test with strict result schema', async () => {
    stubApi()
    const m = useTestMessageTemplate('finance.payment_reminder') as unknown as MutationOptions<Record<string, unknown>, unknown>

    mocks.api.mockResolvedValue({ channel: 'email', mail_id: 42, state: 'outgoing' })
    await m.mutationFn({ channel: 'email', lang: 'ar' })
    expect(mocks.api).toHaveBeenLastCalledWith('/api/v1/settings/message-templates/finance.payment_reminder/test', {
      method: 'POST',
      body: { channel: 'email', lang: 'ar' },
      schema: MessageTemplateTestResultSchema,
    })

    mocks.api.mockResolvedValue({ channel: 'sms', message_id: 99, state: 'queued', segments: 1 })
    await m.mutationFn({ channel: 'sms', lang: 'en', to: '+966500000001' })
    expect(mocks.api).toHaveBeenLastCalledWith('/api/v1/settings/message-templates/finance.payment_reminder/test', {
      method: 'POST',
      body: { channel: 'sms', lang: 'en', to: '+966500000001' },
      schema: MessageTemplateTestResultSchema,
    })
  })
})
