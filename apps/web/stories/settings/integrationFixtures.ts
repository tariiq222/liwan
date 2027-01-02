import {
  IntegrationAvailableNumberListSchema,
  IntegrationCallListSchema,
  IntegrationCallSchema,
  IntegrationCallStateViewSchema,
  IntegrationCommunicationSettingsSchema,
  IntegrationMessageListSchema,
  IntegrationMessageSchema,
  IntegrationMessageStateViewSchema,
  IntegrationConnectionListSchema,
  IntegrationConnectionSchema,
  IntegrationDeliveryListSchema,
  IntegrationDeliverySchema,
  IntegrationEndpointListSchema,
  IntegrationEndpointSchema,
  IntegrationEventTypeListSchema,
  IntegrationKeyBindingOptionListSchema,
  IntegrationKeyListSchema,
  IntegrationKeySchema,
  IntegrationKeyScopeListSchema,
  IntegrationProviderListSchema,
  IntegrationProviderSchema,
  IntegrationSenderListSchema,
  IntegrationSiteComponentDefinitionListSchema,
  IntegrationSiteListSchema,
  IntegrationSiteOptionListSchema,
  IntegrationSiteSchema,
} from '@liwan/contracts'

export const providers = IntegrationProviderListSchema.parse({
  items: [
    { code: 'meta', auth: 'keys', secrets: ['access_token', 'app_secret'], generated_secrets: ['verify_token'], attributes: ['app_id'], uses: [{ key: 'inbox.whatsapp', owner: 'liwan_inbox' }], settings_path: null, oauth_ready: null, capabilities: [], sender_kinds: {} },
    { code: 'tiktok', auth: 'oauth', secrets: [], generated_secrets: [], attributes: [], uses: [{ key: 'inbox.tiktok', owner: 'liwan_inbox' }], settings_path: null, oauth_ready: true, capabilities: [], sender_kinds: {} },
    { code: 'paymob', auth: 'external', secrets: [], generated_secrets: [], attributes: [], uses: [], settings_path: '/settings/apps/payments#providers', oauth_ready: null, capabilities: [], sender_kinds: {} },
    { code: 'twilio', auth: 'keys', secrets: ['auth_token'], generated_secrets: [], attributes: [], uses: [{ key: 'twilio.messaging', owner: 'liwan_integrations_sa' }, { key: 'twilio.voice', owner: 'liwan_integrations_sa' }, { key: 'twilio.lookup', owner: 'liwan_integrations_sa' }], settings_path: null, oauth_ready: null, capabilities: ['senders.list', 'messaging.send', 'messaging.templates', 'messaging.status', 'voice.call', 'voice.status', 'lookup'], sender_kinds: { sms: ['alphanumeric', 'number', 'service'], whatsapp: ['number', 'service'], voice: ['number'] } },
    { code: 'unifonic', auth: 'keys', secrets: ['app_sid'], generated_secrets: [], attributes: [], uses: [{ key: 'unifonic.messaging', owner: 'liwan_integrations_sa' }], settings_path: null, oauth_ready: null, capabilities: ['messaging.send'], sender_kinds: { sms: ['alphanumeric'] } },
  ],
  total: 5,
})

export const meta = IntegrationConnectionSchema.parse({
  ref: 'connection:1', id: 1, provider: 'meta', auth: 'keys', external_id: '1029384756', label: 'متجر الورد', app_id: '555',
  state: 'connected', status_message: '', last_checked: '2030-01-15T10:30:00Z', token_expires_at: null,
  secrets: [{ name: 'access_token', present: true }, { name: 'app_secret', present: true }, { name: 'verify_token', present: true }],
  used_by: ['inbox.whatsapp'],
  webhooks: [{ use: 'inbox.whatsapp', url: 'https://app.example.com/api/v1/inbox/hooks/whatsapp' }],
  settings_path: null,
})

export const tiktok = IntegrationConnectionSchema.parse({
  ref: 'connection:2', id: 2, provider: 'tiktok', auth: 'oauth', external_id: 'open-id-77', label: 'liwan.shop', app_id: null,
  state: 'error', status_message: 'انتهت صلاحية الربط. أعد الربط.', last_checked: '2030-01-15T09:00:00Z', token_expires_at: '2030-01-14T09:00:00Z',
  secrets: [], used_by: ['inbox.tiktok'], webhooks: [], settings_path: null,
})

export const zatca = IntegrationConnectionSchema.parse({
  ref: 'external:zatca', id: null, provider: 'zatca', auth: 'external', external_id: null, label: '', app_id: null,
  state: 'not_configured', status_message: '', last_checked: null, token_expires_at: null, secrets: [], used_by: [], webhooks: [],
  settings_path: '/settings/apps/finance#zatca',
})

export const connections = IntegrationConnectionListSchema.parse({ items: [meta, tiktok, zatca], total: 3 })

export const twilio = IntegrationConnectionSchema.parse({
  ref: 'connection:3', id: 3, provider: 'twilio', auth: 'keys', external_id: 'ACtwiliotestaccount', label: 'رسائل المتجر', app_id: null,
  state: 'connected', status_message: '', last_checked: '2030-01-15T10:30:00Z', token_expires_at: null,
  secrets: [{ name: 'auth_token', present: true }], used_by: [], webhooks: [], settings_path: null,
})
export const twilioProvider = providers.items[3]!

export const unifonic = IntegrationConnectionSchema.parse({
  ref: 'connection:4', id: 4, provider: 'unifonic', auth: 'keys', external_id: 'Liwan SMS', label: 'رسائل الفواتير', app_id: null,
  state: 'connected', status_message: '', last_checked: '2030-01-15T10:30:00Z', token_expires_at: null,
  secrets: [{ name: 'app_sid', present: true }], used_by: [], webhooks: [], settings_path: null,
})

export const senders = IntegrationSenderListSchema.parse({
  items: [
    { id: 11, connection_id: 3, provider: 'twilio', channel: 'sms', kind: 'number', value: '+966500000001', is_default: true, active: true, created_at: '2030-01-10T08:00:00Z' },
    { id: 12, connection_id: 3, provider: 'twilio', channel: 'sms', kind: 'alphanumeric', value: 'Liwan', is_default: false, active: true, created_at: '2030-01-11T08:00:00Z' },
    { id: 13, connection_id: 3, provider: 'twilio', channel: 'whatsapp', kind: 'number', value: '+14155238886', is_default: true, active: true, created_at: '2030-01-12T08:00:00Z' },
    { id: 15, connection_id: 3, provider: 'twilio', channel: 'voice', kind: 'number', value: '+966500000003', is_default: true, active: true, created_at: '2030-01-13T08:00:00Z' },
  ],
  total: 4,
})
export const archivedSenders = IntegrationSenderListSchema.parse({
  items: [{ id: 14, connection_id: 3, provider: 'twilio', channel: 'sms', kind: 'service', value: `MG${'a'.repeat(32)}`, is_default: false, active: false, created_at: '2030-01-05T08:00:00Z' }],
  total: 1,
})

export const availableNumbers = IntegrationAvailableNumberListSchema.parse({
  items: [
    { value: '+966500000001', label: 'خط المتجر', sms: true, voice: true },
    { value: '+966500000002', label: '', sms: true, voice: false },
    { value: '+966500000003', label: 'خط صوت فقط', sms: false, voice: true },
  ],
  total: 3,
})

export const settings = IntegrationCommunicationSettingsSchema.parse({ daily_message_limit: 1000, daily_call_limit: 200, record_calls: false })

const messageBase = { connection_id: 3, sender_id: 11, provider: 'twilio', sender_value: '+966500000001', channel: 'sms', body: 'رسالة تجربة من ليوان.', content_sid: null, origin: 'test', read_at: null, segments: 1, error_code: null, error_message: null, has_receipt: true, sent_at: '2030-01-15T10:30:05Z', created_at: '2030-01-15T10:30:00Z', account_ref: 'ACtwiliotestaccount', content_variables: null, requested_by: { id: 7, name: 'سارة' }, provider_message_id: 'SMtwiliotestmessage', attempts: 1 }
const message = (overrides: Record<string, unknown>) => IntegrationMessageSchema.parse({ ...messageBase, ...overrides })

export const messageQueued = message({ id: 1, to: '+966555000001', state: 'queued', sent_at: null })
export const messageSent = message({ id: 2, to: '+966555000002', state: 'sent' })
export const messageSentNoReceipt = message({ id: 3, to: '+966555000003', state: 'sent', has_receipt: false })
export const messageDelivered = message({ id: 4, to: '+966555000004', state: 'delivered' })
export const messageUndelivered = message({ id: 5, to: '+966555000005', state: 'undelivered', error_code: '30003', error_message: 'الجهاز غير متاح.' })
export const messageFailed = message({ id: 6, to: '+966555000006', state: 'failed', sent_at: null, error_code: '21211', error_message: 'رقم المستلم غير صحيح.' })
export const messageUnconfirmed = message({ id: 7, to: '+966555000007', state: 'unconfirmed', sent_at: null })
export const messageWhatsappTemplate = message({ id: 8, to: '+966555000008', channel: 'whatsapp', sender_id: 13, sender_value: '+14155238886', state: 'delivered', body: null, content_sid: `HX${'b'.repeat(32)}`, read_at: '2030-01-15T10:35:00Z' })

export const messages = IntegrationMessageListSchema.parse({
  items: [messageWhatsappTemplate, messageUnconfirmed, messageFailed, messageUndelivered, messageDelivered, messageSentNoReceipt, messageSent, messageQueued],
  total: 8,
})

/** The state view a test route answers with: the message without the log-only fields. */
export const stateOf = (row: (typeof messages)['items'][number]) => IntegrationMessageStateViewSchema.parse(Object.fromEntries(Object.keys(IntegrationMessageStateViewSchema.shape).map(key => [key, row[key as keyof typeof row]])))

const callBase = { connection_id: 3, sender_id: 15, provider: 'twilio', from_value: '+966500000003', mode: 'speak', bridge_to: null, origin: 'test', recorded: false, recording_ref: null, recording_duration_seconds: null, error_code: null, error_message: null, created_at: '2030-01-15T11:00:00Z', started_at: null, ended_at: null, account_ref: 'ACtwiliotestaccount', speak_text: null, requested_by: { id: 7, name: 'سارة' }, provider_call_id: 'CAtwiliotestcall', duration_seconds: null }
const call = (overrides: Record<string, unknown>) => IntegrationCallSchema.parse({ ...callBase, ...overrides })
const SPEAK_TEXT = 'مرحبًا، هذه مكالمة تجريبية من ليوان.'

export const callInitiated = call({ id: 101, to: '+966555000011', state: 'initiated', speak_text: SPEAK_TEXT })
export const callRinging = call({ id: 102, to: '+966555000012', state: 'ringing', speak_text: SPEAK_TEXT, started_at: '2030-01-15T11:00:05Z' })
export const callInProgress = call({ id: 103, to: '+966555000013', state: 'in_progress', speak_text: SPEAK_TEXT, started_at: '2030-01-15T11:00:08Z' })
export const callCompleted = call({ id: 104, to: '+966555000014', state: 'completed', speak_text: SPEAK_TEXT, started_at: '2030-01-15T11:00:08Z', ended_at: '2030-01-15T11:00:59Z', duration_seconds: 51 })
export const callBusy = call({ id: 105, to: '+966555000015', state: 'busy', started_at: '2030-01-15T11:05:00Z', ended_at: '2030-01-15T11:05:04Z', duration_seconds: 4 })
export const callNoAnswer = call({ id: 106, to: '+966555000016', state: 'no_answer', started_at: '2030-01-15T11:10:00Z', ended_at: '2030-01-15T11:10:30Z' })
export const callFailed = call({ id: 107, to: '+966555000017', state: 'failed', error_code: '21215', error_message: 'رقم المستلم لا يقبل المكالمات.' })
export const callCanceled = call({ id: 108, to: '+966555000018', state: 'canceled', started_at: '2030-01-15T11:15:00Z', ended_at: '2030-01-15T11:15:02Z' })
export const callUnconfirmed = call({ id: 109, to: '+966555000019', state: 'unconfirmed' })
export const callBridgeRecorded = call({
  id: 110, to: '+966555000020', mode: 'bridge', bridge_to: '+966500000004', state: 'completed', recorded: true,
  recording_ref: `RE${'c'.repeat(32)}`, recording_duration_seconds: 122, started_at: '2030-01-15T11:20:10Z', ended_at: '2030-01-15T11:22:30Z', duration_seconds: 140,
})

export const calls = IntegrationCallListSchema.parse({
  items: [callBridgeRecorded, callUnconfirmed, callCanceled, callFailed, callNoAnswer, callBusy, callCompleted, callInProgress, callRinging, callInitiated],
  total: 10,
})

/** The state view the voice test route answers with: the call without the log-only fields. */
export const callStateOf = (row: (typeof calls)['items'][number]) => IntegrationCallStateViewSchema.parse(Object.fromEntries(Object.keys(IntegrationCallStateViewSchema.shape).map(key => [key, row[key as keyof typeof row]])))

export const secretKey = IntegrationKeySchema.parse({
  id: 1, company_id: 1, name: 'مزامنة الاشتراكات', scopes: ['subscriptions.read', 'subscriptions.usage.write'], bound_record: null, customer: null,
  rate_limit_per_minute: 60, prefix: 'aB3dEf6hIj9k', active: true,
  created_at: '2030-01-10T09:00:00Z', last_used_at: '2030-01-15T10:00:00Z', rotated_at: null,
})

export const ticketKey = IntegrationKeySchema.parse({
  ...secretKey, id: 4, name: 'تذاكر المنتج', scopes: ['helpdesk.tickets.create'], bound_record: { model: 'liwan.helpdesk.intake', id: 4 }, customer: { id: 52, name: 'شركة الأفق' },
})

export const switchedOffKey = IntegrationKeySchema.parse({ ...secretKey, id: 3, name: 'مفتاح قديم', scopes: ['subscriptions.read'], active: false })

export const keys = IntegrationKeyListSchema.parse({ items: [secretKey, ticketKey, switchedOffKey], total: 3 })

export const keyScopes = IntegrationKeyScopeListSchema.parse({
  items: [
    { key: 'crm.leads.create', binding_model: 'crm.lead.intake', needs_customer: false },
    { key: 'helpdesk.tickets.create', binding_model: 'helpdesk.intake', needs_customer: true },
    { key: 'subscriptions.read', binding_model: null, needs_customer: false },
    { key: 'subscriptions.usage.write', binding_model: null, needs_customer: false },
  ],
  total: 4,
})

export const keyBindingOptions = IntegrationKeyBindingOptionListSchema.parse({ items: [{ id: 4, name: 'نموذج الموقع الرئيسي' }, { id: 5, name: 'نموذج صفحة الهبوط' }], total: 2 })

export const keyCustomerOptions = IntegrationKeyBindingOptionListSchema.parse({ items: [{ id: 52, name: 'شركة الأفق' }, { id: 53, name: 'مؤسسة النخيل' }], total: 2 })

export const KEY_VALUE = `liwan_sk_${'AbCdEfGh'.repeat(5)}iJk`

export const ENDPOINT_SECRET = `whsec_${'AbCdEfGh'.repeat(5)}iJk`

export const activeEndpoint = IntegrationEndpointSchema.parse({
  id: 1, company_id: 1, name: 'نظام المحاسبة', url: 'https://accounting.example.com/liwan/events', event_types: ['finance.invoice.paid', 'subscription.created'],
  active: true, state: 'active', consecutive_failures: 0, last_success_at: '2030-01-15T10:00:00Z', disabled_at: null,
})

export const failingEndpoint = IntegrationEndpointSchema.parse({
  id: 2, company_id: 1, name: 'لوحة المبيعات', url: 'https://sales.example.com/hooks/liwan', event_types: ['subscription.created'],
  active: false, state: 'disabled_failing', consecutive_failures: 14, last_success_at: '2030-01-12T08:00:00Z', disabled_at: '2030-01-14T08:05:00Z',
})

export const disabledEndpoint = IntegrationEndpointSchema.parse({
  id: 3, company_id: 1, name: 'بيئة التجربة', url: 'https://staging.example.com/liwan', event_types: ['subscription.updated', 'subscription.ended'],
  active: false, state: 'disabled', consecutive_failures: 0, last_success_at: null, disabled_at: '2030-01-13T09:00:00Z',
})

export const endpoints = IntegrationEndpointListSchema.parse({ items: [activeEndpoint, failingEndpoint, disabledEndpoint], total: 3 })

export const eventTypes = IntegrationEventTypeListSchema.parse({
  items: [
    { type: 'subscription.created', owner: 'liwan_subscriptions' },
    { type: 'subscription.updated', owner: 'liwan_subscriptions' },
    { type: 'subscription.ended', owner: 'liwan_subscriptions' },
    { type: 'finance.invoice.paid', owner: 'liwan_finance' },
  ],
  total: 4,
})

const delivery = (fields: Record<string, unknown>) => IntegrationDeliverySchema.parse({
  event_id: '3f2b8c4e-1d5a-4e7b-9c3a-2b6d8e0f1a47', endpoint_id: 1, event_type: 'finance.invoice.paid', attempt: 1, manual: false,
  attempted_at: '2030-01-15T10:00:00Z', status: 'delivered', http_status: 200, duration_ms: 142, error: null, next_attempt_at: null, ...fields,
})

export const deliveryDelivered = delivery({ id: 1 })
export const deliveryRetrying = delivery({ id: 2, event_id: '7a1c9d2e-5b3f-4a8d-8e6c-0f4b2a9d7c15', event_type: 'subscription.created', status: 'failed', http_status: 503, duration_ms: 310, error: 'http_503', next_attempt_at: '2030-01-15T10:05:00Z' })
export const deliveryTimeout = delivery({ id: 3, event_id: '7a1c9d2e-5b3f-4a8d-8e6c-0f4b2a9d7c15', event_type: 'subscription.created', attempt: 2, status: 'failed', http_status: null, duration_ms: 10000, error: 'timeout', next_attempt_at: '2030-01-15T10:35:00Z', attempted_at: '2030-01-15T10:05:00Z' })
export const deliveryBlocked = delivery({ id: 4, endpoint_id: 2, event_id: 'c8e5a1b7-6d2f-4c90-a3b1-9e7f5d3c1b28', event_type: 'subscription.created', status: 'failed', http_status: null, duration_ms: 3, error: 'blocked_address', attempted_at: '2030-01-14T08:00:00Z' })
export const deliveryManual = delivery({ id: 5, endpoint_id: 2, event_id: 'c8e5a1b7-6d2f-4c90-a3b1-9e7f5d3c1b28', event_type: 'subscription.created', attempt: 2, manual: true, attempted_at: '2030-01-14T09:00:00Z' })

export const deliveries = IntegrationDeliveryListSchema.parse({ items: [deliveryManual, deliveryBlocked, deliveryTimeout, deliveryRetrying, deliveryDelivered], total: 5 })

export const turnstileProvider = IntegrationProviderSchema.parse({
  code: 'turnstile', auth: 'keys', secrets: ['secret_key'], generated_secrets: [], attributes: [], uses: [{ key: 'turnstile.human_check', owner: 'liwan_integrations_sa' }],
  settings_path: null, oauth_ready: null, capabilities: ['human_check'], sender_kinds: {},
})
export const turnstile = IntegrationConnectionSchema.parse({
  ref: 'connection:5', id: 5, provider: 'turnstile', auth: 'keys', external_id: '0x4AAAAAAAexample', label: 'تحقق الموقع', app_id: null,
  state: 'connected', status_message: '', last_checked: '2030-01-15T10:30:00Z', token_expires_at: null,
  secrets: [{ name: 'secret_key', present: true }], used_by: ['turnstile.human_check'], webhooks: [], settings_path: null,
})

export const siteComponents = IntegrationSiteComponentDefinitionListSchema.parse({
  items: [{
    key: 'crm.lead_form', owner: 'liwan_crm', scopes: ['crm.leads.create'], manage_capability: 'crm.settings.manage', label: 'integrations.sites.component.crm.lead_form.label', can_manage: true,
    fields: [{ name: 'crm_form_ids', type: 'rows', label: 'integrations.sites.component.crm.lead_form.forms', required: true, columns: [
      { name: 'name', type: 'text', label: 'integrations.sites.component.crm.lead_form.formName', required: true },
      { name: 'intake_id', type: 'relation', label: 'integrations.sites.component.crm.lead_form.intake', required: true },
    ] }],
  }],
  total: 1,
})

export const siteOptions = IntegrationSiteOptionListSchema.parse({ items: [{ id: 4, name: 'نموذج الموقع الرئيسي' }, { id: 5, name: 'نموذج صفحة الهبوط' }], total: 2 })

export const companySite = IntegrationSiteSchema.parse({
  id: 7, company_id: 1, name: 'موقع الشركة', active: true, revision: 3, created_at: '2030-01-10T09:00:00Z',
  human_check_connection: { id: 5, label: 'تحقق الموقع', site_key: '0x4AAAAAAAexample' }, visitor_limit_per_minute: 5,
  key: { prefix: 'Zx8yW7vU6tSr', allowed_origins: ['https://www.example.com', 'https://shop.example.com'], rate_limit_per_minute: 60, last_used_at: '2030-01-15T10:00:00Z', rotated_at: null },
  components: [{ key: 'crm.lead_form', enabled: true, values: { crm_form_ids: [{ id: 1, name: 'default', intake_id: { id: 4, name: 'نموذج الموقع الرئيسي' } }] } }],
})

export const pausedSite = IntegrationSiteSchema.parse({ ...companySite, id: 8, name: 'صفحة الحملة', active: false, human_check_connection: null, components: [] })

export const sites = IntegrationSiteListSchema.parse({ items: [companySite, pausedSite], total: 2 })

export const SITE_KEY_VALUE = `liwan_pk_${'AbCdEfGh'.repeat(5)}iJk`
