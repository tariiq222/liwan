// Part of the isolated UI mock stack: the tenant message-template routes of liwan_notify
// (`/api/v1/settings/message-templates`). Stateful in-memory store with three realistic templates
// (`finance.payment_reminder`, `subscriptions.payment_overdue`, `sales.quotation`) that enforces
// `mail.templates.manage`, strict optimistic revision locking (409 `conflict`), placeholder and
// subject line-break validation (422 `invalid`), live preview/SMS metric recomputation, reset to
// defaults, and test delivery. POST `/api/v1/__mock/reset-message-templates` restores the seeds.
import { capabilitiesForRequest } from './mock-capabilities.mjs'

export const MAIL_TEMPLATES_MANAGE = 'mail.templates.manage'

const LIST_PATH = '/api/v1/settings/message-templates'
const RESET_MOCK_PATH = '/api/v1/__mock/reset-message-templates'
const DETAIL_PATH = /^\/api\/v1\/settings\/message-templates\/([^/]+)$/
const ACTION_PATH = /^\/api\/v1\/settings\/message-templates\/([^/]+)\/(reset|test)$/

const PLACEHOLDER_RE = /\{\{\s*([a-z][a-z0-9_]*)\s*\}\}/g
const RAW_BRACE_RE = /\{\{([^}]*)\}\}/g
const IDENTIFIER_RE = /^[a-z][a-z0-9_]*$/
const LINE_BREAK_RE = /[\r\n\v\f\x85\u2028\u2029]/
const WHATSAPP_SID_RE = /^HX[0-9a-fA-F]{32}$/

const GSM7_BASIC =
  '@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !"#¤%&\'()*+,-./0123456789:;<=>?'
  + '¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà'
const GSM7_EXTENSION = '^{}\\[~]|€\f'
const GSM7_BASIC_SET = new Set(GSM7_BASIC)
const GSM7_EXTENSION_SET = new Set(GSM7_EXTENSION)

const TEXT_FIELDS = ['subject_ar', 'subject_en', 'body_ar', 'body_en', 'sms_ar', 'sms_en']
const PATCH_FIELDS = new Set(['revision', ...TEXT_FIELDS, 'whatsapp_template_sid'])
const FIELD_LIMITS = {
  subject_ar: 200,
  subject_en: 200,
  body_ar: 4000,
  body_en: 4000,
  sms_ar: 1000,
  sms_en: 1000,
}

function computeSmsMetrics(text) {
  if (!text) return { encoding: 'gsm7', chars: 0, segments: 0, per_segment: 160 }
  let isGsm7 = true
  let septets = 0
  for (const char of text) {
    if (GSM7_BASIC_SET.has(char)) septets += 1
    else if (GSM7_EXTENSION_SET.has(char)) septets += 2
    else {
      isGsm7 = false
      break
    }
  }
  if (isGsm7) {
    return septets <= 160
      ? { encoding: 'gsm7', chars: septets, segments: 1, per_segment: 160 }
      : { encoding: 'gsm7', chars: septets, segments: Math.ceil(septets / 153), per_segment: 153 }
  }
  const chars = text.length
  return chars <= 70
    ? { encoding: 'ucs2', chars, segments: 1, per_segment: 70 }
    : { encoding: 'ucs2', chars, segments: Math.ceil(chars / 67), per_segment: 67 }
}

function renderTemplatePreview(template, variables, lang) {
  if (!template) return ''
  const samples = new Map(variables.map(v => [v.key, lang === 'ar' ? v.sample_ar : v.sample_en]))
  return template.replace(PLACEHOLDER_RE, (_m, key) => samples.get(key) ?? '')
}

function findInvalidPlaceholders(text, allowedKeys) {
  if (!text) return []
  const allowed = new Set(allowedKeys)
  const invalid = []
  const seen = new Set()
  const push = (token) => {
    if (!seen.has(token)) {
      seen.add(token)
      invalid.push(token)
    }
  }
  for (const match of text.matchAll(RAW_BRACE_RE)) {
    const rawInner = match[1] ?? ''
    const key = rawInner.trim()
    if (rawInner.includes('\r') || rawInner.includes('\n') || !IDENTIFIER_RE.test(key)) {
      push(`{{${rawInner}}}`)
    } else if (!allowed.has(key)) {
      push(`{{${key}}}`)
    }
  }
  const remainder = text.replace(RAW_BRACE_RE, '')
  if (remainder.includes('{{')) push('{{')
  if (remainder.includes('}}')) push('}}')
  return invalid
}

function serialize(record) {
  const preview = {
    subject_ar: renderTemplatePreview(record.values.subject_ar, record.variables, 'ar'),
    subject_en: renderTemplatePreview(record.values.subject_en, record.variables, 'en'),
    body_ar: renderTemplatePreview(record.values.body_ar, record.variables, 'ar'),
    body_en: renderTemplatePreview(record.values.body_en, record.variables, 'en'),
    sms_ar: renderTemplatePreview(record.values.sms_ar, record.variables, 'ar'),
    sms_en: renderTemplatePreview(record.values.sms_en, record.variables, 'en'),
  }
  return {
    key: record.key,
    app: record.app,
    owner: record.owner,
    channels: [...record.channels],
    auto_channels: [...record.auto_channels],
    title_ar: record.title_ar,
    title_en: record.title_en,
    description_ar: record.description_ar,
    description_en: record.description_en,
    is_customized: record.is_customized,
    revision: record.revision,
    updated_at: record.updated_at,
    variables: record.variables.map(variable => ({ ...variable })),
    values: { ...record.values },
    defaults: { ...record.defaults },
    preview,
    sms_metrics: {
      ar: computeSmsMetrics(preview.sms_ar),
      en: computeSmsMetrics(preview.sms_en),
    },
  }
}

function makeSeed(spec) {
  return {
    ...spec,
    is_customized: false,
    revision: 0,
    updated_at: null,
    values: { ...spec.defaults },
  }
}

function freshStore() {
  const seeds = [
    makeSeed({
      key: 'finance.payment_reminder',
      app: 'finance',
      owner: 'liwan_finance',
      channels: ['email', 'sms'],
      auto_channels: ['email'],
      title_ar: 'تذكير سداد فاتورة',
      title_en: 'Invoice payment reminder',
      description_ar: 'يُرسل للعميل قبل وبعد تاريخ استحقاق الفاتورة.',
      description_en: 'Sent to the customer before and after an invoice due date.',
      variables: [
        { key: 'customer_name', label_ar: 'اسم العميل', label_en: 'Customer name', sample_ar: 'شركة النخيل للتجارة', sample_en: 'Al-Nakheel Trading' },
        { key: 'invoice_ref', label_ar: 'رقم الفاتورة', label_en: 'Invoice number', sample_ar: 'INV-2026-0042', sample_en: 'INV-2026-0042' },
        { key: 'amount', label_ar: 'المبلغ المستحق', label_en: 'Amount due', sample_ar: '4,500 ر.س', sample_en: 'SAR 4,500' },
        { key: 'due_date', label_ar: 'تاريخ الاستحقاق', label_en: 'Due date', sample_ar: '2026-12-31', sample_en: '2026-12-31' },
      ],
      defaults: {
        subject_ar: 'تذكير سداد الفاتورة {{invoice_ref}}',
        subject_en: 'Payment reminder for invoice {{invoice_ref}}',
        body_ar: 'مرحبًا {{customer_name}}،\n\nنذكّركم باستحقاق الفاتورة {{invoice_ref}} بمبلغ {{amount}} في تاريخ {{due_date}}.',
        body_en: 'Hello {{customer_name}},\n\nInvoice {{invoice_ref}} for {{amount}} is due on {{due_date}}.',
        sms_ar: 'تذكير: الفاتورة {{invoice_ref}} بمبلغ {{amount}}.',
        sms_en: 'Reminder: invoice {{invoice_ref}} for {{amount}}.',
        whatsapp_template_sid: null,
      },
    }),
    makeSeed({
      key: 'subscriptions.payment_overdue',
      app: 'subscriptions',
      owner: 'liwan_subscriptions',
      channels: ['email', 'sms'],
      auto_channels: ['email', 'sms'],
      title_ar: 'تنبيه تأخر سداد الاشتراك',
      title_en: 'Subscription payment overdue',
      description_ar: 'يُرسل عند تجاوز تاريخ استحقاق دفعة الاشتراك.',
      description_en: 'Sent when a subscription renewal payment becomes overdue.',
      variables: [
        { key: 'customer_name', label_ar: 'اسم العميل', label_en: 'Customer name', sample_ar: 'مؤسسة الواحة', sample_en: 'Al-Waha Est.' },
        { key: 'plan_name', label_ar: 'اسم الباقة', label_en: 'Plan name', sample_ar: 'الباقة الاحترافية', sample_en: 'Pro Plan' },
        { key: 'grace_days', label_ar: 'أيام المهلة', label_en: 'Grace days', sample_ar: '7', sample_en: '7' },
      ],
      defaults: {
        subject_ar: 'تأخر سداد اشتراك {{plan_name}}',
        subject_en: 'Overdue payment for {{plan_name}}',
        body_ar: 'مرحبًا {{customer_name}}، نأمل سداد اشتراك {{plan_name}} خلال {{grace_days}} أيام.',
        body_en: 'Hello {{customer_name}}, please settle your {{plan_name}} subscription within {{grace_days}} days.',
        sms_ar: 'تنبيه: تأخر سداد اشتراك {{plan_name}} (مهلة {{grace_days}} أيام).',
        sms_en: 'Notice: {{plan_name}} payment is overdue ({{grace_days}} days grace).',
        whatsapp_template_sid: null,
      },
    }),
    makeSeed({
      key: 'sales.quotation',
      app: 'sales',
      owner: 'liwan_sales',
      channels: ['email', 'sms'],
      auto_channels: ['email'],
      title_ar: 'إرسال عرض السعر',
      title_en: 'Send quotation',
      description_ar: 'يُرسل للعميل عند مشاركة عرض سعر جديد.',
      description_en: 'Sent to the customer when sharing a new quotation.',
      variables: [
        { key: 'customer_name', label_ar: 'اسم العميل', label_en: 'Customer name', sample_ar: 'شركة المدار', sample_en: 'Al-Madar Co.' },
        { key: 'quote_ref', label_ar: 'رقم عرض السعر', label_en: 'Quotation number', sample_ar: 'S00048', sample_en: 'S00048' },
        { key: 'amount', label_ar: 'الإجمالي', label_en: 'Total', sample_ar: '12,000 ر.س', sample_en: 'SAR 12,000' },
      ],
      defaults: {
        subject_ar: 'عرض السعر {{quote_ref}}',
        subject_en: 'Quotation {{quote_ref}}',
        body_ar: 'مرحبًا {{customer_name}}، مرفق لكم عرض السعر {{quote_ref}} بإجمالي {{amount}}.',
        body_en: 'Hello {{customer_name}}, please review quotation {{quote_ref}} totaling {{amount}}.',
        sms_ar: 'عرض السعر {{quote_ref}} جاهز للمراجعة بإجمالي {{amount}}.',
        sms_en: 'Quotation {{quote_ref}} ({{amount}}) is ready for review.',
        whatsapp_template_sid: null,
      },
    }),
  ]
  return new Map(seeds.map(seed => [seed.key, seed]))
}

let store = freshStore()

const refusal = (status, code, message, field) => ({
  status,
  body: { code, message, ...(field ? { field } : {}) },
})

function hasCapability(req) {
  return capabilitiesForRequest(req.headers.cookie, [MAIL_TEMPLATES_MANAGE]).includes(MAIL_TEMPLATES_MANAGE)
}

function validateTextValues(values, record, fieldsToCheck) {
  const allowedKeys = record.variables.map(v => v.key)
  for (const field of fieldsToCheck) {
    const val = values[field]
    if (typeof val !== 'string') return refusal(422, 'invalid', `${field} must be a string`, field)
    if (val.length > FIELD_LIMITS[field]) return refusal(422, 'invalid', `${field} exceeds maximum length`, field)
    if ((field === 'subject_ar' || field === 'subject_en') && LINE_BREAK_RE.test(val)) {
      return refusal(422, 'invalid', 'subject must not contain line breaks', field)
    }
    const invalid = findInvalidPlaceholders(val, allowedKeys)
    if (invalid.length) {
      return refusal(422, 'invalid', `unknown placeholder: ${invalid.join(', ')}`, field)
    }
  }
  return null
}

function patchTemplate(record, body) {
  if (!body || typeof body !== 'object' || Array.isArray(body)) {
    return refusal(422, 'invalid', 'body must be an object')
  }
  const unknown = Object.keys(body).find(field => !PATCH_FIELDS.has(field))
  if (unknown) return refusal(422, 'invalid', `unknown field ${unknown}`, unknown)
  if (!Number.isInteger(body.revision) || body.revision < 0) {
    return refusal(422, 'invalid', 'revision is required', 'revision')
  }
  if (body.revision !== record.revision) {
    return refusal(409, 'conflict', 'the template changed in another session; reload and try again')
  }

  const nextValues = { ...record.values }
  const touchedText = []
  for (const field of TEXT_FIELDS) {
    if (Object.hasOwn(body, field)) {
      if (typeof body[field] !== 'string') return refusal(422, 'invalid', `${field} must be a string`, field)
      nextValues[field] = body[field]
      touchedText.push(field)
    }
  }
  if (Object.hasOwn(body, 'whatsapp_template_sid')) {
    const sid = body.whatsapp_template_sid
    if (sid !== null && (typeof sid !== 'string' || !WHATSAPP_SID_RE.test(sid))) {
      return refusal(422, 'invalid', 'invalid whatsapp_template_sid', 'whatsapp_template_sid')
    }
    nextValues.whatsapp_template_sid = sid
  }

  const textError = validateTextValues(nextValues, record, touchedText)
  if (textError) return textError

  if (record.channels.includes('email')) {
    if (!nextValues.subject_ar.trim() && !nextValues.subject_en.trim()) {
      return refusal(422, 'invalid', 'email subject is required', 'subject_ar')
    }
    if (!nextValues.body_ar.trim() && !nextValues.body_en.trim()) {
      return refusal(422, 'invalid', 'email body is required', 'body_ar')
    }
  }

  const isCustomized = Object.keys(record.defaults).some(field => nextValues[field] !== record.defaults[field])
  record.values = nextValues
  record.is_customized = isCustomized
  record.revision += 1
  record.updated_at = new Date().toISOString().replace(/\.\d{3}Z$/, 'Z')
  return { status: 200, body: serialize(record) }
}

function resetTemplate(record, body) {
  if (!body || typeof body !== 'object' || Array.isArray(body)) {
    return refusal(422, 'invalid', 'body must be an object')
  }
  if (!Number.isInteger(body.revision) || body.revision < 0) {
    return refusal(422, 'invalid', 'revision is required', 'revision')
  }
  if (body.revision !== record.revision) {
    return refusal(409, 'conflict', 'the template changed in another session; reload and try again')
  }
  record.values = { ...record.defaults }
  record.is_customized = false
  record.revision = 0
  record.updated_at = null
  return { status: 200, body: serialize(record) }
}

function testTemplate(record, body) {
  if (!body || typeof body !== 'object' || Array.isArray(body)) {
    return refusal(422, 'invalid', 'body must be an object')
  }
  const channel = body.channel
  if (channel !== 'email' && channel !== 'sms') {
    return refusal(422, 'invalid', 'channel must be email or sms', 'channel')
  }
  if (!record.channels.includes(channel)) {
    return refusal(422, 'invalid', `channel ${channel} is not supported for this template`, 'channel')
  }
  const lang = body.lang === 'en' ? 'en' : 'ar'
  const candidate = { ...record.values }
  const draftFields = []
  if (body.draft && typeof body.draft === 'object' && !Array.isArray(body.draft)) {
    for (const field of TEXT_FIELDS) {
      if (Object.hasOwn(body.draft, field) && body.draft[field] !== undefined) {
        if (typeof body.draft[field] !== 'string') return refusal(422, 'invalid', `${field} must be a string`, field)
        candidate[field] = body.draft[field]
        draftFields.push(field)
      }
    }
  }
  const textError = validateTextValues(candidate, record, draftFields)
  if (textError) return textError

  if (channel === 'email') {
    if (!candidate.subject_ar.trim() && !candidate.subject_en.trim()) {
      return refusal(422, 'invalid', 'email subject is required', 'subject_ar')
    }
    if (!candidate.body_ar.trim() && !candidate.body_en.trim()) {
      return refusal(422, 'invalid', 'email body is required', 'body_ar')
    }
    return { status: 200, body: { channel: 'email', mail_id: 901, state: 'outgoing' } }
  }

  const to = typeof body.to === 'string' ? body.to.trim() : ''
  if (!to || to.length > 32) {
    return refusal(422, 'invalid', 'to phone number is required', 'to')
  }
  const rawSms = (lang === 'en' ? candidate.sms_en : candidate.sms_ar) || candidate.sms_ar || candidate.sms_en
  if (!rawSms.trim()) {
    return refusal(422, 'invalid', 'sms body is required', lang === 'en' ? 'sms_en' : 'sms_ar')
  }
  const renderedSms = renderTemplatePreview(rawSms, record.variables, lang)
  const segments = computeSmsMetrics(renderedSms).segments
  return { status: 200, body: { channel: 'sms', message_id: 902, state: 'queued', segments } }
}

/** Answers message-template mock routes and returns true; any other path returns false. */
export async function handleMessageTemplates(req, res, path, url, { json, readBody }) {
  if (path === RESET_MOCK_PATH && req.method === 'POST') {
    store = freshStore()
    json(res, 200, { ok: true })
    return true
  }

  const isList = path === LIST_PATH
  const actionMatch = !isList ? ACTION_PATH.exec(path) : null
  const detailMatch = !isList && !actionMatch ? DETAIL_PATH.exec(path) : null
  if (!isList && !actionMatch && !detailMatch) return false

  if (!hasCapability(req)) {
    json(res, 403, { code: 'forbidden', message: 'forbidden' })
    return true
  }

  if (isList) {
    if (req.method !== 'GET') {
      json(res, 405, { code: 'invalid', message: 'method not allowed' })
      return true
    }
    const appFilter = (url.searchParams.get('app') ?? '').trim()
    const items = [...store.values()]
      .filter(record => !appFilter || record.app === appFilter)
      .map(serialize)
    json(res, 200, { items, total: items.length })
    return true
  }

  let body = {}
  if (req.method !== 'GET') {
    try { body = JSON.parse(await readBody(req) || '{}') } catch { body = {} }
  }

  if (detailMatch) {
    const key = decodeURIComponent(detailMatch[1])
    const record = store.get(key)
    if (!record) {
      json(res, 404, { code: 'not_found', message: 'template not found' })
      return true
    }
    if (req.method === 'GET') {
      json(res, 200, serialize(record))
      return true
    }
    if (req.method === 'PATCH') {
      const answer = patchTemplate(record, body)
      json(res, answer.status, answer.body)
      return true
    }
    json(res, 405, { code: 'invalid', message: 'method not allowed' })
    return true
  }

  if (actionMatch) {
    const key = decodeURIComponent(actionMatch[1])
    const action = actionMatch[2]
    const record = store.get(key)
    if (!record) {
      json(res, 404, { code: 'not_found', message: 'template not found' })
      return true
    }
    if (req.method !== 'POST') {
      json(res, 405, { code: 'invalid', message: 'method not allowed' })
      return true
    }
    const answer = action === 'reset' ? resetTemplate(record, body) : testTemplate(record, body)
    json(res, answer.status, answer.body)
    return true
  }

  return false
}
