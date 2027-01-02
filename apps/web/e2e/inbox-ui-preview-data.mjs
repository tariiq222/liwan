// Synthetic Customer Inbox API for the isolated UI mock (internal-ui-audit-mock.mjs). Never reads or writes Odoo data.
// Every response is shaped like packages/contracts/src/inbox; app/composables/inbox/__tests__/inboxMockContract.test.ts
// parses them with the contract schemas, so the mock cannot drift from the wire shape.

import { campaignsRoute, seedCampaignRecords, seedCampaigns } from './inbox-campaigns-preview-data.mjs'
import { channelHealthRoute, emptyHealth, reportsRoute, seedChannelExtras, seedHealth } from './inbox-reports-preview-data.mjs'
import { catalogPreviewRoute, commerceReply, decorateCarts, seedCatalog, seedCommerceThread } from './inbox-catalog-preview-data.mjs'
import { clearCrmLinkedConversations, crmPreviewLead, crmPreviewWrite, onCrmPreviewReset, removeOpportunityConversation, setOpportunityConversation } from './crm-ui-preview-data.mjs'

export const INBOX_CAPABILITIES = [
  'inbox.conversations.read', 'inbox.conversations.reply', 'inbox.conversations.assign', 'inbox.conversations.export',
  'inbox.channels.manage', 'inbox.settings.manage', 'inbox.templates.manage', 'inbox.automation.manage', 'inbox.flows.manage', 'inbox.reports.read',
  'inbox.catalog.manage', 'inbox.orders.manage', 'inbox.campaigns.manage',
]
export const INBOX_FEATURES = ['inbox.enabled', 'inbox.whatsapp', 'inbox.tiktok', 'inbox.team', 'inbox.automation', 'inbox.flows', 'inbox.reports', 'inbox.catalog', 'inbox.campaigns']

const ME = { id: 2, name: 'Admin' }
const AGENTS = [{ id: 5, name: 'نورة الحربي' }, { id: 6, name: 'سارة محمد' }]
const HOUR = 3_600_000
const iso = ms => new Date(Math.floor(ms / 1000) * 1000).toISOString().replace('.000Z', 'Z')
const ago = hours => iso(Date.now() - hours * HOUR)
// The wait after which a row is overdue (the mock's own threshold; the settings answer stays at its default).
const WAITING_OVERDUE_MS = 1.5 * HOUR

// Since when the customer waits: the first customer message after the last reply of an agent (a conversation nobody waits in has none).
function refreshWaiting(conv, thread) {
  const lastReply = thread.findLast(item => item.direction === 'out' && item.author)
  const waiting = thread.find(item => item.direction === 'in' && (!lastReply || Date.parse(item.created_at) > Date.parse(lastReply.created_at)))
  conv.waiting_since = waiting?.created_at ?? null
  conv.waiting_overdue = !!waiting && Date.now() - Date.parse(waiting.created_at) >= WAITING_OVERDUE_MS
}

// The provider accounts the channels run on, as the integrations mock serves them (apps/web/e2e/integrations-mock-routes.mjs;
// its state is private to that module, so the accounts are repeated here): 1 is the `meta` account (Meta app id 555),
// 2 the TikTok account in error, 3 a connected Twilio sender account for WhatsApp.
const ACCOUNTS = () => ({
  1: { id: 1, provider: 'meta', external_id: '1029384756', label: 'متجر الورد', app_id: '555', state: 'connected', status_message: '' },
  2: { id: 2, provider: 'tiktok', external_id: 'open-id-77', label: 'liwan.shop', app_id: null, state: 'error', status_message: 'انتهت صلاحية الربط. أعد الربط.' },
  3: { id: 3, provider: 'twilio', external_id: 'AC' + 'a'.repeat(32), label: 'Twilio المبيعات', app_id: null, state: 'connected', status_message: '' },
})
const PROVIDERS = { whatsapp: ['meta', 'twilio'], tiktok: ['tiktok'] }
const twilioRef = channel => channel.connection.provider === 'twilio' ? { provider: 'twilio', has_meta: !!channel.meta_connection } : {}
const metaLink = input => ({ meta_connection: state.accounts[input.meta_connection_id] ?? null, meta_phone_number_id: input.meta_phone_number_id ?? null })

function seed() {
  const teams = [
    { id: 1, name: 'الاستقبال', members: [AGENTS[0]], assignment_policy: null },
    { id: 2, name: 'المبيعات', members: [AGENTS[1]], assignment_policy: null },
  ]
  const tags = [{ id: 1, name: 'شكوى' }, { id: 2, name: 'حجز' }, { id: 3, name: 'استفسار' }]
  const accounts = ACCOUNTS()
  const channels = [{
    id: 1, company_id: 1, name: 'واتساب الاستقبال', kind: 'whatsapp', state: 'connected', team: { id: 1, name: 'الاستقبال' },
    phone_number_id: '109876543210987', connection: { ...accounts[1] },
    last_error: null, last_event_at: ago(0.2), health: seedHealth(ago),
    needs_reconnect: false, tiktok_welcome_audit: null, tiktok_questions_enabled: false, tiktok_prompts_enabled: false,
  }, {
    // A TikTok account whose connection is in `error` (the integrations mock holds it the same way): no phone number and
    // no number health, and its page links to the account to reconnect it.
    id: 2, company_id: 1, name: 'تيك توك العيادة', kind: 'tiktok', state: 'error', team: { id: 2, name: 'المبيعات' },
    phone_number_id: null, connection: { ...accounts[2] },
    last_error: null, last_event_at: ago(1.1), health: seedHealth(ago),
    needs_reconnect: true,
    tiktok_welcome_audit: 'approved', tiktok_questions_enabled: true, tiktok_prompts_enabled: true,
  }]
  const contacts = [
    { id: 1, name: 'ليلى القحطاني', phone: '+966500000001', email: null, erased: false },
    { id: 2, name: 'فهد الدوسري', phone: '+966500000002', email: 'fahad@example.test', erased: false },
    { id: 3, name: 'منى العتيبي', phone: '+966500000003', email: null, erased: false },
    { id: 4, name: 'خالد الشمري', phone: '+966500000004', email: null, erased: false },
    { id: 5, name: 'ريم العنزي', phone: null, email: null, erased: false },
  ]
  const conversation = (id, contact, rest) => ({
    id, contact, channel: { id: 1, name: channels[0].name, kind: 'whatsapp' }, team: null, assignee: null, state: 'open', priority: 'normal', tags: [], revision: 1,
    last_message_at: null, waiting_since: null, waiting_overdue: false, last_message_preview: null, last_message_kind: null, unread: false, reply_window_ends_at: null, csat: null, referral_source: null, referral_ref: null, ...rest,
  })
  const conversations = [
    conversation(1, contacts[0], { assignee: ME, team: { id: 1, name: 'الاستقبال' }, tags: [tags[1]], unread: true, reply_window_ends_at: iso(Date.now() + 20 * HOUR) }),
    conversation(2, contacts[1], { state: 'pending', priority: 'high', team: { id: 2, name: 'المبيعات' }, reply_window_ends_at: ago(30) }),
    conversation(3, contacts[2], { csat: { score: 'good', at: ago(4.8) }, state: 'resolved', assignee: AGENTS[0], team: { id: 1, name: 'الاستقبال' }, tags: [tags[2]], reply_window_ends_at: iso(Date.now() + 2 * HOUR) }),
    conversation(4, contacts[3], { priority: 'urgent', tags: [tags[0]], reply_window_ends_at: iso(Date.now() + 6 * HOUR) }),
    // A TikTok conversation: its own brand icon in the list and the header, a 48-hour window and no phone number.
    conversation(5, contacts[4], { channel: { id: 2, name: channels[1].name, kind: 'tiktok' }, team: { id: 2, name: 'المبيعات' }, assignee: AGENTS[1], tags: [tags[2]], reply_window_ends_at: iso(Date.now() + 40 * HOUR), referral_source: 'short_link', referral_ref: 'campaign_1' }),
    // A TikTok conversation whose 48-hour window already closed: the composer explains it and offers no template.
    conversation(6, contacts[2], { channel: { id: 2, name: channels[1].name, kind: 'tiktok' }, state: 'pending', reply_window_ends_at: ago(12) }),
  ]
  const attachment = { id: 1, name: 'نتيجة-الفحص.pdf', mimetype: 'application/pdf', size: 20480 }
  const media = {
    image: { id: 2, name: 'مدخل-العيادة.jpg', mimetype: 'image/jpeg', size: 184320 },
    audio: { id: 3, name: 'رسالة-صوتية.ogg', mimetype: 'audio/ogg', size: 48000 },
    video: { id: 4, name: 'جولة-في-المكان.mp4', mimetype: 'video/mp4', size: 912000 },
    sticker: { id: 5, name: 'sticker.webp', mimetype: 'image/webp', size: 9000 },
    outgoingDocument: { id: 6, name: 'قائمة-الأسعار.pdf', mimetype: 'application/pdf', size: 335872 },
  }
  let nextMessageId = 100
  const message = (direction, body, hoursAgo, extra = {}) => ({
    id: nextMessageId++, direction, kind: 'text', body, author: direction === 'in' ? null : AGENTS[0], template: null, campaign: null,
    delivery_state: direction === 'in' ? 'received' : 'sent', error: null, error_code: null, media_failed: false, unconfirmed: false, attachments: [], reply_to: null,
    reactions: { customer: null, agent: null }, location: null, interactive: null, selected_option: null, flow_response: null, automated: false, commerce: null, created_at: ago(hoursAgo), ...extra,
  })
  const quote = target => ({ id: target.id, preview: target.body.slice(0, 80) })
  const first = message('in', 'السلام عليكم، أريد حجز موعد يوم الخميس.', 3)
  const answer = message('out', 'وعليكم السلام ورحمة الله، يسعدنا خدمتك. هل الفترة الصباحية مناسبة؟', 2.8, { delivery_state: 'read', author: ME, reply_to: quote(first), reactions: { customer: '👍', agent: null } })
  const confirmation = message('out', 'هل تؤكد حجز الخميس الساعة 10 صباحًا؟', 2.0, {
    kind: 'interactive', delivery_state: 'read', author: ME,
    interactive: { type: 'buttons', body: 'هل تؤكد حجز الخميس الساعة 10 صباحًا؟', header: 'تأكيد الموعد', footer: 'عيادة الأمل', buttons: [{ id: 'btn_1', title: 'نعم، أؤكد' }, { id: 'btn_2', title: 'تغيير الموعد' }] },
  })
  const chosen = message('in', 'نعم، أؤكد', 1.9, { kind: 'interactive', reply_to: quote(confirmation), selected_option: { id: 'btn_1', title: 'نعم، أؤكد' } })
  // Forms (WhatsApp Flows): a published one with two screens, a draft, and one made in WhatsApp Manager (unsupported).
  const channelRef = { id: channels[0].id, name: channels[0].name }
  let nextFieldId = 1
  const field = (shape) => ({ id: nextFieldId++, ...shape })
  const screens = (list) => list.map((screen, index) => ({ id: index + 1, key: `SCREEN_${String.fromCharCode(65 + index)}`, ...screen }))
  const flows = [
    {
      id: 1, channel: channelRef, name: 'طلب موعد', category: 'appointment_booking', language: 'ar', status: 'published', health: 'available', provider_flow_id: '4401234567890',
      json_version: '7.3', supported: true, editable: false, sendable: true, error_count: 0, submission_count: 1, version_warning: null, published_at: ago(72), updated_at: ago(72),
      completion_message: 'وصلنا طلبك وسنؤكد الموعد قريبًا.', replaces: null, validation_errors: [],
      screens: screens([
        { title: 'بياناتك', footer_label: 'التالي', fields: [
          field({ kind: 'heading', text: 'أخبرنا عن نفسك' }),
          field({ kind: 'text_input', key: 'full_name', label: 'الاسم الكامل', required: true, sensitive: false, input_type: 'text', helper_text: null, min_chars: null, max_chars: null }),
          field({ kind: 'text_input', key: 'phone', label: 'رقم الجوال', required: true, sensitive: false, input_type: 'phone', helper_text: 'يبدأ بـ 05', min_chars: null, max_chars: null }),
        ] },
        { title: 'تفاصيل الموعد', footer_label: 'إرسال', fields: [
          field({ kind: 'dropdown', key: 'service', label: 'نوع الخدمة', required: true, sensitive: false, options: [{ key: 'o1', title: 'كشف', description: null }, { key: 'o2', title: 'متابعة', description: 'لمراجعين سابقين' }, { key: 'o3', title: 'استشارة', description: null }] }),
          field({ kind: 'date', key: 'preferred_date', label: 'التاريخ المفضل', required: true, sensitive: false, helper_text: null, min_date: null, max_date: null }),
          field({ kind: 'radio', key: 'period', label: 'الفترة', required: true, sensitive: false, options: [{ key: 'o1', title: 'صباحًا', description: null }, { key: 'o2', title: 'مساءً', description: null }] }),
          field({ kind: 'opt_in', key: 'consent', label: 'أوافق على التواصل معي', required: false }),
        ] },
      ]),
    },
    {
      id: 2, channel: channelRef, name: 'استفسار عن طلب', category: 'customer_support', language: 'ar', status: 'draft', health: 'unknown', provider_flow_id: '4401234567891',
      json_version: null, supported: true, editable: true, sendable: false, error_count: 0, submission_count: 0, version_warning: null, published_at: null, updated_at: ago(5),
      completion_message: null, replaces: null, validation_errors: [],
      screens: screens([{ title: 'استفسارك', footer_label: 'إرسال', fields: [
        field({ kind: 'text_input', key: 'order_number', label: 'رقم الطلب', required: false, sensitive: false, input_type: 'number', helper_text: null, min_chars: null, max_chars: null }),
        field({ kind: 'text_area', key: 'details', label: 'التفاصيل', required: true, sensitive: false, helper_text: null, max_length: null }),
        field({ kind: 'checkbox', key: 'topics', label: 'الموضوع', required: false, sensitive: false, min_selected: null, max_selected: null, options: [{ key: 'o1', title: 'حالة الطلب', description: null }, { key: 'o2', title: 'استرجاع', description: null }] }),
      ] }]),
    },
    {
      id: 3, channel: channelRef, name: 'Customer feedback', category: 'survey', language: 'en', status: 'published', health: 'limited', provider_flow_id: '4401234567892',
      json_version: '6.2', supported: false, editable: false, sendable: true, error_count: 0, submission_count: 0, version_warning: 'Flow JSON 6.2 will be frozen in 60 days: copy the form to move it on.', published_at: ago(500), updated_at: ago(500),
      completion_message: null, replaces: null, validation_errors: [], screens: [],
    },
  ]
  const flowRequest = message('out', 'املأ النموذج لنحجز لك موعدًا', 1.88, {
    kind: 'interactive', author: ME, delivery_state: 'read',
    interactive: { type: 'flow', body: 'املأ النموذج لنحجز لك موعدًا', header: 'طلب موعد', footer: 'عيادة الأمل', flow_id: 1, cta: 'املأ النموذج' },
  })
  const flowAnswer = message('in', 'طلب موعد', 1.86, { kind: 'flow_response', reply_to: quote(flowRequest) })
  const submissions = [{
    id: 1, flow: { id: 1, name: 'طلب موعد' }, conversation_id: 1, contact: { id: contacts[0].id, name: contacts[0].name, erased: false }, request_message_id: flowRequest.id, message_id: flowAnswer.id, submitted_at: flowAnswer.created_at,
    answers: [
      { key: 'full_name', label: 'الاسم الكامل', kind: 'text_input', value: 'ليلى القحطاني' },
      { key: 'phone', label: 'رقم الجوال', kind: 'text_input', value: '0500000001' },
      { key: 'service', label: 'نوع الخدمة', kind: 'dropdown', choices: [{ key: 'o2', title: 'متابعة' }] },
      { key: 'preferred_date', label: 'التاريخ المفضل', kind: 'date', value: '2026-11-05' },
      { key: 'period', label: 'الفترة', kind: 'radio', choices: [{ key: 'o1', title: 'صباحًا' }] },
      { key: 'consent', label: 'أوافق على التواصل معي', kind: 'opt_in', value: true },
    ],
  }]
  flowAnswer.flow_response = submissions[0]
  const messages = {
    1: [
      first,
      message('note', 'رد آلي: القاعدة «حجز موعد»', 2.94, { author: null, delivery_state: 'sent' }),
      message('out', 'أهلًا بك في عيادة الأمل! سيرد عليك أحد موظفينا قريبًا.', 2.95, { author: null, delivery_state: 'delivered', automated: true }),
      answer,
      message('note', 'العميلة لديها ملف قديم، راجعوا الموعد السابق.', 2.7, { author: ME }),
      message('in', 'هذه صورة مدخل المبنى', 2.6, { kind: 'image', attachments: [media.image] }),
      message('in', '', 2.55, { kind: 'location', location: { latitude: 24.7136, longitude: 46.6753, name: 'موقع العميلة', address: 'الرياض، حي الملقا' } }),
      message('in', 'محمد العتيبي: +966500000009', 2.5, { kind: 'contacts' }),
      message('in', '', 2.4, { kind: 'audio', attachments: [media.audio] }),
      message('in', 'فيديو قصير للمكان', 2.3, { kind: 'video', attachments: [media.video] }),
      message('in', '', 2.2, { kind: 'sticker', attachments: [media.sticker] }),
      confirmation,
      chosen,
      flowRequest,
      flowAnswer,
      message('out', 'اختر الفرع الأنسب لك', 1.8, {
        kind: 'interactive', author: ME, delivery_state: 'delivered',
        interactive: {
          type: 'list', body: 'اختر الفرع الأنسب لك', header: null, footer: null, button: 'الفروع',
          sections: [{ title: 'الرياض', rows: [{ id: 'row_1', title: 'فرع الملقا', description: 'من 9 صباحًا حتى 5 مساءً' }, { id: 'row_2', title: 'فرع العليا', description: null }] }, { title: 'جدة', rows: [{ id: 'row_3', title: 'فرع الحمراء', description: null }] }],
        },
      }),
      message('out', 'للاطلاع على التعليمات قبل الموعد', 1.7, {
        kind: 'interactive', author: ME, delivery_state: 'sent',
        interactive: { type: 'cta_url', body: 'للاطلاع على التعليمات قبل الموعد', header: null, footer: null, display_text: 'التعليمات', url: 'https://example.test/instructions' },
      }),
      message('out', '', 1.6, { kind: 'location', author: ME, delivery_state: 'delivered', location: { latitude: 24.69, longitude: 46.72, name: 'عيادة الأمل', address: 'الرياض، طريق الملك فهد' } }),
      message('out', 'مرفق قائمة الأسعار', 1.4, { kind: 'document', author: ME, delivery_state: 'read', attachments: [media.outgoingDocument], reactions: { customer: '🙏', agent: '❤️' } }),
      message('in', 'نعم الصباح مناسب جدًا، وهذا تقرير الفحص السابق.', 0.5, { attachments: [attachment], kind: 'document' }),
    ],
    2: [
      message('in', 'هل المنتج متوفر بلون آخر؟', 40),
      message('out', 'سنتحقق ونعود إليك.', 39, { delivery_state: 'delivered' }),
      message('out', 'تأكيد توفر اللون الأزرق.', 38, { delivery_state: 'failed', error: 'انتهت نافذة الرد: يلزم إرسال قالب معتمد.' }),
      message('out', 'مرحبًا فهد، نذكّرك بموعدك يوم الخميس.', 37, {
        kind: 'template', delivery_state: 'read',
        template: { name: 'appointment_reminder', header_text: 'تذكير بموعدك', footer: 'عيادة الأمل', buttons: [{ type: 'quick_reply', text: 'تأكيد الحضور' }, { type: 'url', text: 'إدارة الموعد' }] },
      }),
    ],
    3: [message('in', 'شكرًا لكم على الخدمة.', 5), message('out', 'العفو، سعداء بخدمتك.', 4.9, { delivery_state: 'delivered' })],
    4: [message('in', 'أحتاج مساعدة عاجلة في طلبي رقم 4521.', 1)],
    6: [
      message('in', 'هل لديكم عروض هذا الشهر؟', 60),
      message('out', 'أهلًا منى، لدينا عرض على جلسات التنظيف هذا الشهر.', 59, { delivery_state: 'read', author: ME }),
    ],
    5: [
      message('in', 'مرحبًا، شاهدت إعلانكم وأريد الاستفسار عن الأسعار.', 1.6),
      message('out', 'أهلًا ريم، يسعدنا خدمتك. هل ترغبين بمعرفة أسعار الجلسات؟', 1.4, { delivery_state: 'read', author: ME }),
      message('out', 'اختاري ما يناسبك:', 1.2, {
        kind: 'interactive', delivery_state: 'read', author: ME,
        interactive: { type: 'buttons', body: 'اختاري ما يناسبك', header: null, footer: null, buttons: [{ id: 'btn_1', title: 'الأسعار' }, { id: 'btn_2', title: 'المواعيد' }] },
      }),
    ],
  }
  const catalog = seedCatalog()
  const built = { catalog, channels, conversations }
  messages[4].push(...seedCommerceThread(built, conversations[3], message))
  for (const c of conversations) {
    const last = messages[c.id].at(-1)
    c.last_message_at = last.created_at
    c.last_message_preview = last.body.slice(0, 140) || null
    c.last_message_kind = last.kind
    refreshWaiting(c, messages[c.id])
  }
  const sample = { id: 7, name: 'عينة-العيادة.jpg', mimetype: 'image/jpeg', size: 90000 }
  const template = (id, name, rest) => ({
    id, name, language: 'ar', category: 'utility', status: 'approved', status_reason: null, quality: 'green', header: null,
    body: 'نشكرك على تواصلك.', body_examples: [], footer: null, buttons: [], add_security_recommendation: false, code_expiration_minutes: null,
    param_count: 0, editable: true, otp_button_text: null, supported: true, ...rest,
  })
  const templates = [
    template(1, 'appointment_reminder', {
      header: { type: 'text', text: 'تذكير بموعدك', example: null }, body: 'مرحبًا {{1}}، نذكّرك بموعدك يوم {{2}}.', body_examples: ['فهد', 'الخميس'], param_count: 2, footer: 'عيادة الأمل',
      buttons: [{ type: 'quick_reply', text: 'تأكيد الحضور' }, { type: 'url', text: 'إدارة الموعد', url: 'https://example.test/appointments/{{1}}', example: 'https://example.test/appointments/4521' }],
    }),
    template(2, 'follow_up', {
      category: 'marketing', quality: 'yellow', header: { type: 'image', example_attachment: sample },
      body: 'نشكرك على تواصلك. هل يمكننا مساعدتك في شيء آخر؟', buttons: [{ type: 'phone_number', text: 'اتصل بنا', phone_number: '+966112345678' }],
    }),
    template(3, 'summer_offer', {
      category: 'marketing', status: 'rejected', quality: 'unknown', status_reason: 'Meta: the variable at the start of the text is not allowed.',
      body: 'خصم {{1}} على جميع الخدمات هذا الأسبوع.', body_examples: ['20%'], param_count: 1,
    }),
    template(4, 'login_code', {
      category: 'authentication', body: '{{1}} هو رمز التحقق الخاص بك. حفاظًا على أمانك، لا تشارك هذا الرمز مع أحد.', param_count: 1,
      add_security_recommendation: true, code_expiration_minutes: 10, otp_button_text: 'نسخ الرمز',
    }),
    template(5, 'weekly_digest', { status: 'pending', quality: 'unknown', editable: false, body: 'ملخص أسبوعك: {{1}} طلبات جديدة.', body_examples: ['12'], param_count: 1 }),
    template(6, 'named_greeting', { supported: false, body: 'مرحبًا {{customer_name}}، شكرًا لزيارتك.' }),
    template(7, 'booking_form', { body: 'يمكنك حجز موعدك الآن من خلال النموذج.', buttons: [{ type: 'flow', text: 'احجز موعدًا', flow: { id: 1, name: 'طلب موعد' }, provider_flow_id: '4401234567890' }] }),
    template(8, 'order_pay_link', {
      body: 'طلبك جاهز للدفع.', buttons: [{ type: 'url', text: 'ادفع الآن', url: 'https://app.example.test/pay/order/{{1}}', example: 'https://app.example.test/pay/order/4521' }],
    }),
  ]
  const canned = [
    { id: 1, shortcut: 'hello', body: 'أهلًا بك، كيف يمكنني مساعدتك؟' },
    { id: 2, shortcut: 'hours', body: 'ساعات العمل من 9 صباحًا حتى 5 مساءً، من الأحد إلى الخميس.' },
  ]
  return {
    settings: { visibility_policy: 'team', auto_close_hours: 72, retention_months: 24, assignment_policy: 'manual', first_response_alert_minutes: 0, report_retention_months: 36, agent_shifts_enabled: false, unavailable_release: 'keep' },
    // User id -> manual availability and weekly shift ranges; an agent without an entry is available with no shift.
    agentStatus: new Map(),
    // The agents whose working time HR owns, by user -> their latest change request (null before the first).
    hrShifts: new Map([[AGENTS[1].id, null]]),
    appliedPresets: new Set(),
    hours: { timezone: 'Asia/Riyadh', days: [0, 1, 2, 3, 6].map(weekday => ({ weekday, from: '09:00', to: '17:00' })), holidays: [{ name: 'اليوم الوطني', date_from: '2026-09-23', date_to: '2026-09-23' }] },
    // Team id -> its own hours; a team without an entry follows the company's.
    teamHours: new Map(),
    // Channel id -> its automatic messages (the seed channel has the welcome on, the others off).
    automation: new Map([[1, {
      welcome: { enabled: true, idle_days: 0, content: { body: 'أهلًا بك في عيادة الأمل! سيرد عليك أحد موظفينا قريبًا.' } },
      away: { enabled: false, repeat_hours: 12, content: null },
      csat: { enabled: false, question: 'كيف كانت تجربتك معنا؟', good: 'ممتاز', neutral: 'مقبول', bad: 'سيئ' },
    }]]),
    rules: [
      { id: 1, company_id: 1, sequence: 10, channel: null, flow: null, name: 'حجز موعد', active: true, match_kind: 'contains', keywords: ['حجز', 'موعد'], option_id: null, flow_field_key: null, flow_answer_value: null, hours: 'any', stop: true,
        reply: { body: 'يسعدنا حجز موعدك، ما اليوم الأنسب لك؟' }, resolve: false, team: { id: 1, name: 'الاستقبال' }, assignee: null, tags: [{ id: 2, name: 'حجز' }], priority: null },
      { id: 2, company_id: 1, sequence: 20, channel: null, flow: null, name: 'شكوى عاجلة', active: true, match_kind: 'starts_with', keywords: ['شكوى'], option_id: null, flow_field_key: null, flow_answer_value: null, hours: 'any', stop: false,
        reply: null, resolve: false, team: null, assignee: null, tags: [{ id: 1, name: 'شكوى' }], priority: 'urgent' },
    ],
    // Where the company placed the steps of the auto-reply board.
    boardNodes: [],
    teams, tags, channels, contacts, conversations, messages, templates, canned, flows, submissions, catalog,
    // One delivery the worker stopped after its attempts: the health page offers the operator a re-run.
    events: [{ id: 901, channel_id: 1, state: 'failed', attempts: 5, error: 'item 2: RuntimeError', created_at: ago(0.5) }],
    // Number-health timeline and business profile per channel (inbox-reports-preview-data.mjs).
    health: seedChannelExtras(channels.map(item => item.id), ago),
    accounts,
    ids: { team: 3, tag: 4, canned: 3, channel: 3, template: 9, rule: 3, flow: 4, submission: 2, field: nextFieldId, upload: 100, shortcut: 6, message: () => nextMessageId++ },
    // The TikTok channel's suggested questions and chat prompts, with the audit status TikTok reports.
    tiktokShortcuts: [
      { id: 1, kind: 'question', sequence: 0, question: 'ما مواعيد العمل؟', answer: 'من الأحد إلى الخميس، من 9 صباحًا حتى 5 مساءً.', title: null, content: null, provider_id: 'q_1', audit: 'approved', sync_error: null },
      { id: 2, kind: 'question', sequence: 1, question: 'هل تقدمون خدمة تقويم الأسنان؟', answer: 'نعم، التقويم متاح بموعد مسبق.', title: null, content: null, provider_id: 'q_2', audit: 'reviewing', sync_error: null },
      { id: 3, kind: 'question', sequence: 2, question: 'أين تقع العيادة؟', answer: 'الرياض، حي الملقا.', title: null, content: null, provider_id: null, audit: 'rejected', sync_error: 'TikTok rejected the question: the answer is longer than 200 characters.' },
      { id: 4, kind: 'prompt', sequence: 0, question: null, answer: null, title: 'الأسعار', content: 'أرسل قائمة الأسعار الحالية.', provider_id: 'p_1', audit: 'approved', sync_error: null },
      { id: 5, kind: 'prompt', sequence: 1, question: null, answer: null, title: 'المواعيد', content: 'اسأل عن اليوم المناسب ثم افتح الموعد.', provider_id: 'p_2', audit: 'draft', sync_error: null },
    ],
    // The latest history import of the TikTok channel.
    tiktokSync: { id: 1, state: 'done', phase: 'messages', conversations_count: 12, messages_count: 240, error: null, started_at: ago(30), finished_at: ago(29), created_at: ago(30) },
    statuses: new Map(),
    // Files uploaded to a conversation and not yet sent: attachment id -> { conversationId, attachment }.
    uploads: new Map(),
    // Sample files of template headers: attachment id -> attachment.
    samples: new Map(),
  }
}

function freshState() {
  const fresh = seed()
  fresh.campaignData = seedCampaigns(ago)
  seedCampaignRecords({ state: fresh }, ago)
  return fresh
}

let state = freshState()
onCrmPreviewReset(() => { state.opportunities = {} })

const MOCK_CAMPAIGNS = { stop_keywords: ['إيقاف العروض'], start_keywords: ['تفعيل العروض'], stop_reply: 'تم إيقاف رسائل العروض. لإعادة تفعيلها أرسل «تفعيل العروض».', start_reply: 'تم تفعيل رسائل العروض من جديد.' }
const PRESETS = {
  clinic: {
    teams: ['الاستقبال', 'المواعيد'], tags: ['حجز', 'إلغاء', 'استفسار'], canned: [['appointment', 'يسعدنا حجز موعدك، ما اليوم الأنسب لك؟'], ['hours', 'ساعات الدوام: من الأحد إلى الخميس، من 9:00 إلى 17:00.']], policy: 'team',
    welcome: { body: 'أهلًا بك في عيادتنا، كيف نخدمك؟', buttons: ['حجز موعد', 'ساعات الدوام', 'التحدث مع موظف'] }, away: { body: 'نحن خارج ساعات الدوام الآن وسنرد عليك مع بداية الدوام.' },
    rules: [{ name: 'قائمة: حجز موعد', button: 'حجز موعد', reply: 'يسعدنا حجز موعد لك، فضلًا أرسل لنا اسمك والوقت المناسب.', team: 'المواعيد', tags: ['حجز'] }, { name: 'قائمة: ساعات الدوام', button: 'ساعات الدوام', reply: 'ساعات الدوام: من الأحد إلى الخميس، من 9:00 إلى 17:00.', team: null, tags: [] }],
  },
  store: {
    teams: ['المبيعات', 'الدعم'], tags: ['طلب', 'شكوى', 'استرجاع'], canned: [['order', 'يرجى تزويدنا برقم الطلب لنتحقق منه.']], policy: 'team',
    welcome: { body: 'أهلًا بك في متجرنا، كيف نساعدك؟', buttons: ['طلب جديد', 'تتبع الشحنة', 'التحدث مع موظف'] }, away: { body: 'نحن خارج ساعات الدوام الآن وسنرد عليك مع بداية الدوام.' },
    rules: [{ name: 'قائمة: طلب جديد', button: 'طلب جديد', reply: 'يسعدنا خدمتك، فضلًا أخبرنا بالمنتج الذي تريده.', team: 'المبيعات', tags: ['طلب'] }],
  },
  public_service: {
    teams: ['الخدمات'], tags: ['معاملة', 'شكوى'], canned: [['status', 'يمكنك متابعة حالة معاملتك برقمها.']], policy: 'assigned_only', retention: 60,
    welcome: { body: 'مرحبًا بك، كيف يمكننا خدمتك؟', buttons: ['طلب خدمة', 'متابعة معاملة', 'تقديم شكوى'] }, away: { body: 'نحن خارج أوقات الدوام الرسمي الآن وسنوافيك بالرد في أقرب وقت.' },
    rules: [{ name: 'قائمة: طلب خدمة', button: 'طلب خدمة', reply: 'استلمنا طلبك، فضلًا اذكر الخدمة المطلوبة.', team: 'الخدمات', tags: ['معاملة'] }],
  },
}

const ok = body => ({ status: 200, body })
const fail = (status, code, message, field) => ({ status, body: { code, message, ...(field ? { field } : {}) } })
const page = (items, url) => {
  const offset = Math.max(0, Number(url.searchParams.get('offset') ?? 0) || 0)
  const limit = Math.max(1, Number(url.searchParams.get('limit') ?? 50) || 50)
  return { items: items.slice(offset, offset + limit), total: items.length }
}
const list = items => ({ items, total: items.length })
const segments = path => path.split('/').filter(Boolean)
const WINDOW_OPEN = conv => !!conv.reply_window_ends_at && Date.parse(conv.reply_window_ends_at) > Date.now()
const detail = conv => ({ ...conv, can_reply: true, can_assign: true, image_send_capable: true })
const renderTemplate = (body, params) => body.replace(/\{\{\s*(\d+)\s*\}\}/g, (_, index) => params[Number(index) - 1] ?? '')

function filterConversations(url, overrides = {}) {
  const param = key => (key in overrides ? overrides[key] : url.searchParams.get(key))
  const q = (param('q') ?? '').trim()
  const assignee = param('assignee')
  const wanted = {
    state: param('state'),
    priority: param('priority'),
    channelKind: param('channel_kind'),
    team: Number(param('team_id')) || null,
    csat: param('csat'),
    channelId: Number(param('channel_id')) || null,
    unread: param('unread'),
  }
  return state.conversations
    .filter(c => !wanted.channelId || c.channel.id === wanted.channelId)
    .filter(c => !wanted.unread || !!c.unread === (wanted.unread === 'true'))
    .filter(c => !wanted.state || c.state === wanted.state)
    .filter(c => !wanted.priority || c.priority === wanted.priority)
    .filter(c => !wanted.channelKind || c.channel.kind === wanted.channelKind)
    .filter(c => !wanted.team || c.team?.id === wanted.team)
    .filter(c => !wanted.csat || c.csat?.score === wanted.csat)
    .filter(c => !assignee || (assignee === 'me' ? c.assignee?.id === ME.id : assignee === 'unassigned' ? !c.assignee : c.assignee?.id === Number(assignee)))
    .filter(c => !q || [c.contact.name, c.contact.phone, c.last_message_preview].some(text => text?.includes(q)))
}

function conversationList(url) {
  const items = filterConversations(url)
    .sort((a, b) => Date.parse(b.last_message_at) - Date.parse(a.last_message_at))
  const waitingStart = c => (c.waiting_since ? Date.parse(c.waiting_since) : Number.MAX_SAFE_INTEGER)
  if (url.searchParams.get('sort') === 'waiting') items.sort((a, b) => waitingStart(a) - waitingStart(b))
  return page(items, url)
}

function conversationCounts(url) {
  for (const forbidden of ['state', 'assignee']) {
    if (url.searchParams.has(forbidden)) return fail(422, 'invalid', `${forbidden} is not allowed on counts`, forbidden)
  }
  return ok({
    open: filterConversations(url, { state: 'open' }).length,
    pending: filterConversations(url, { state: 'pending' }).length,
    unassigned: filterConversations(url, { state: 'open', assignee: 'unassigned' }).length,
    mine: filterConversations(url, { state: 'open', assignee: 'me' }).length,
  })
}

function patchConversation(conv, body) {
  if (body.revision !== conv.revision) return fail(409, 'stale_write', 'المحادثة تغيّرت، حدّث الصفحة قبل الحفظ', 'revision')
  if ('assignee_id' in body) {
    if (body.assignee_id === null) conv.assignee = null
    else {
      const person = [ME, ...AGENTS].find(item => item.id === body.assignee_id)
      if (!person) return fail(422, 'invalid', 'المسؤول يجب أن يكون موظفًا يملك صلاحية الرد', 'assignee_id')
      conv.assignee = person
    }
  }
  if ('team_id' in body) {
    const team = state.teams.find(item => item.id === body.team_id)
    conv.team = team ? { id: team.id, name: team.name } : null
  }
  if (body.state) conv.state = body.state
  if (body.priority) conv.priority = body.priority
  if (body.tag_ids) conv.tags = state.tags.filter(tag => body.tag_ids.includes(tag.id))
  conv.revision += 1
  return ok(detail(conv))
}

function appendMessage(conv, fields) {
  const created = {
    id: state.ids.message(), direction: 'out', kind: 'text', body: '', author: ME, template: null, campaign: null, delivery_state: 'queued', error: null, error_code: null, media_failed: false, unconfirmed: false, attachments: [],
    reply_to: null, reactions: { customer: null, agent: null }, location: null, interactive: null, selected_option: null, flow_response: null, automated: false, commerce: null, created_at: iso(Date.now()), ...fields,
  }
  state.messages[conv.id].push(created)
  if (created.direction === 'out') {
    conv.last_message_at = created.created_at
    conv.last_message_preview = created.body.slice(0, 140) || null
    conv.last_message_kind = created.kind
    state.statuses.set(created.id, Date.now())
  }
  refreshWaiting(conv, state.messages[conv.id])
  return created
}

// A customer's message arriving: the window reopens and the conversation is unread again.
function appendInbound(conv, fields) {
  const created = appendMessage(conv, { direction: 'in', author: null, delivery_state: 'received', ...fields })
  conv.last_message_at = created.created_at
  conv.last_message_preview = created.body.slice(0, 140) || null
  conv.last_message_kind = created.kind
  conv.unread = true
  conv.reply_window_ends_at = iso(Date.now() + 24 * HOUR)
  return created
}

const MIB = 1024 * 1024
const GENERIC_MEDIA = { image: ['image/jpeg', 'image/png'], video: ['video/mp4', 'video/3gpp'], audio: ['audio/aac', 'audio/amr', 'audio/mpeg', 'audio/mp4', 'audio/ogg'] }
const kindOfMimetype = mimetype => {
  const family = mimetype.split('/')[0]
  return family in GENERIC_MEDIA && GENERIC_MEDIA[family].includes(mimetype) ? family : 'document'
}

// Same refusals as the upload route: unsupported media type 422, over the cap 413 (images 5 MB, others 10 MiB), created 201.
function newUpload(body) {
  const { name, mimetype, data } = body
  if (!name || !mimetype || !data) return { refusal: fail(422, 'invalid', 'name, mimetype and data are required') }
  const family = mimetype.split('/')[0]
  if (family in GENERIC_MEDIA && !GENERIC_MEDIA[family].includes(mimetype)) return { refusal: fail(422, 'invalid', 'نوع الملف غير مدعوم', 'mimetype') }
  const size = Math.floor(data.length * 3 / 4) - (data.endsWith('==') ? 2 : data.endsWith('=') ? 1 : 0)
  if (size > (family === 'image' ? 5 : 10) * MIB) return { refusal: fail(413, 'payload_too_large', 'الملف أكبر من الحد المسموح') }
  return { attachment: { id: state.ids.upload++, name, mimetype, size } }
}

function upload(conv, body) {
  const { attachment, refusal } = newUpload(body)
  if (refusal) return refusal
  state.uploads.set(attachment.id, { conversationId: conv.id, attachment })
  return { status: 201, body: attachment }
}

// The sample file of a template header, kept for the template that references it.
function templateSample(body) {
  const { attachment, refusal } = newUpload(body)
  if (refusal) return refusal
  state.samples.set(attachment.id, attachment)
  return { status: 201, body: attachment }
}

function interactiveProblem(interactive, conv) {
  if (interactive.type === 'flow') {
    const flow = state.flows.find(item => item.id === interactive.flow_id)
    if (!flow || flow.channel.id !== conv.channel.id || !flow.sendable) return 'flow'
    return null
  }
  const rows = interactive.type === 'list' ? interactive.sections.reduce((total, section) => total + section.rows.length, 0) : 0
  if (interactive.type === 'buttons' && interactive.buttons.length > 3) return 'buttons'
  if (rows > 10) return 'sections'
  return null
}

function reply(conv, body) {
  const free = ['body', 'attachment_id', 'location', 'interactive', 'commerce'].some(key => key in body)
  if (free && !WINDOW_OPEN(conv)) return fail(422, 'invalid', 'انتهت نافذة الرد الحر، أرسل قالبًا معتمدًا')
  let quoted = null
  if (body.reply_to_id !== undefined) {
    const target = state.messages[conv.id].find(item => item.id === body.reply_to_id)
    if (!target) return fail(422, 'invalid', 'الرسالة المردود عليها ليست من هذه المحادثة', 'reply_to_id')
    quoted = { id: target.id, preview: target.body.slice(0, 80) }
  }
  if (typeof body.body === 'string') {
    if (!body.body.trim()) return fail(422, 'invalid', 'الرسالة فارغة', 'body')
    return ok(appendMessage(conv, { body: body.body.trim(), reply_to: quoted }))
  }
  if ('attachment_id' in body) {
    const held = state.uploads.get(body.attachment_id)
    if (!held || held.conversationId !== conv.id) return fail(422, 'invalid', 'المرفق غير موجود في هذه المحادثة', 'attachment_id')
    if (body.caption && held.attachment.mimetype.startsWith('audio/')) return fail(422, 'invalid', 'لا يسمح بتعليق على ملف صوتي', 'caption')
    state.uploads.delete(body.attachment_id)
    return ok(appendMessage(conv, { kind: kindOfMimetype(held.attachment.mimetype), body: body.caption ?? '', attachments: [held.attachment], reply_to: quoted }))
  }
  if (body.commerce) {
    const { fields, refusal } = commerceReply(state, body.commerce)
    return refusal ?? ok(appendMessage(conv, { ...fields, reply_to: quoted }))
  }
  if (body.location) return ok(appendMessage(conv, { kind: 'location', location: body.location, reply_to: quoted }))
  if (body.interactive) {
    if (interactiveProblem(body.interactive, conv)) return fail(422, 'invalid', 'حدود الرسالة التفاعلية', 'interactive')
    return ok(appendMessage(conv, { kind: 'interactive', body: body.interactive.body, interactive: body.interactive, reply_to: quoted }))
  }
  return sendTemplate(conv, body)
}

// The buttons that take a value per message, by position: a url ending in a variable and a copy-code button.
const dynamicButtonIndexes = template => template.buttons.flatMap((button, index) => button.type === 'copy_code' || (button.type === 'url' && button.url.endsWith('{{1}}')) ? [index] : [])

// Same refusals as the reply route for a template: it must be approved and every parameter present and counted.
function sendTemplate(conv, body) {
  if ('reply_to_id' in body) return fail(422, 'invalid', 'القوالب لا تدعم الرد على رسالة', 'reply_to_id')
  const template = state.templates.find(item => item.id === body.template_id)
  if (!template) return fail(422, 'invalid', 'القالب غير موجود لهذه القناة', 'template_id')
  if (template.status !== 'approved') return fail(422, 'invalid', 'القالب غير معتمد بعد', 'template_id')
  if (!template.supported) return fail(422, 'invalid', 'القالب غير مدعوم في ليوان', 'template_id')
  if ((body.params ?? []).length !== template.param_count) return fail(422, 'invalid', 'عدد المتغيرات غير صحيح', 'params')
  const header = template.header
  let headerText = null
  let attachments = []
  let location = null
  if (header?.type === 'text') {
    headerText = header.text
    if (header.example !== null) {
      if (!body.header_param) return fail(422, 'invalid', 'قيمة الرأس مطلوبة', 'header_param')
      headerText = renderTemplate(header.text, [body.header_param])
    }
  } else if (header?.type === 'location') {
    if (!body.header_location) return fail(422, 'invalid', 'موقع الرأس مطلوب', 'header_location')
    location = body.header_location
  } else if (header) {
    const held = state.uploads.get(body.header_attachment_id)
    if (!held || held.conversationId !== conv.id) return fail(422, 'invalid', 'ملف الرأس غير موجود في هذه المحادثة', 'header_attachment_id')
    if (!held.attachment.mimetype.startsWith(`${header.type === 'document' ? 'application' : header.type}/`)) return fail(422, 'invalid', 'نوع ملف الرأس لا يطابق القالب', 'header_attachment_id')
    state.uploads.delete(body.header_attachment_id)
    attachments = [held.attachment]
  }
  const expected = dynamicButtonIndexes(template)
  const given = (body.button_params ?? []).map(item => item.index)
  if (expected.join() !== given.join()) return fail(422, 'invalid', 'عدد متغيرات الأزرار غير صحيح', 'button_params')
  return ok(appendMessage(conv, {
    kind: 'template', body: renderTemplate(template.body, body.params), attachments, location,
    template: { name: template.name, header_text: headerText, footer: template.footer, buttons: template.buttons.map(button => ({ type: button.type, text: button.text ?? 'نسخ الرمز' })) },
  }))
}

function react(item, body) {
  const conv = state.conversations.find(candidate => state.messages[candidate.id].includes(item))
  if (item.direction === 'note') return fail(422, 'invalid', 'لا يمكن التفاعل مع ملاحظة', 'emoji')
  if (!WINDOW_OPEN(conv)) return fail(422, 'invalid', 'انتهت نافذة الرد الحر')
  item.reactions = { ...item.reactions, agent: body.emoji || null }
  return ok(item)
}

// A queued message becomes "sent" a moment after it is created, as the outbox cron would do.
function settleStatuses(conv) {
  for (const item of state.messages[conv.id]) {
    if (item.delivery_state === 'queued' && Date.now() - (state.statuses.get(item.id) ?? 0) > 1500) item.delivery_state = 'sent'
  }
}

function presetPreview(key) {
  const preset = PRESETS[key]
  return {
    key,
    applied: state.appliedPresets.has(key),
    teams: preset.teams.map(name => ({ name, exists: state.teams.some(item => item.name === name) })),
    tags: preset.tags.map(name => ({ name, exists: state.tags.some(item => item.name === name) })),
    canned_replies: preset.canned.map(([shortcut, body]) => ({ shortcut, body, exists: state.canned.some(item => item.shortcut === shortcut) })),
    welcome: preset.welcome,
    away: preset.away,
    rules: preset.rules.map(rule => ({ ...rule, exists: false })),
    campaigns: MOCK_CAMPAIGNS,
    settings: preset.policy === 'assigned_only' ? { visibility_policy: preset.policy, retention_months: preset.retention } : null,
  }
}

function applyPreset(key) {
  state.appliedPresets.add(key)
  const preset = PRESETS[key]
  for (const name of preset.teams) if (!state.teams.some(item => item.name === name)) state.teams.push({ id: state.ids.team++, name, members: [], assignment_policy: null })
  for (const name of preset.tags) if (!state.tags.some(item => item.name === name)) state.tags.push({ id: state.ids.tag++, name })
  for (const [shortcut, body] of preset.canned) if (!state.canned.some(item => item.shortcut === shortcut)) state.canned.push({ id: state.ids.canned++, shortcut, body })
  state.settings.visibility_policy = preset.policy
  if (preset.retention) state.settings.retention_months = preset.retention
}

const nameOf = id => [ME, ...AGENTS].find(item => item.id === id)?.name ?? `#${id}`

function crud(collection, method, id, body, make) {
  if (method === 'GET' && id === undefined) return ok(list(state[collection]))
  if (method === 'POST' && id === undefined) {
    const created = make(body)
    state[collection].push(created)
    return ok(created)
  }
  const index = state[collection].findIndex(item => item.id === id)
  if (index < 0) return fail(404, 'not_found', 'not found')
  if (method === 'GET') return ok(state[collection][index])
  if (method === 'DELETE') {
    state[collection].splice(index, 1)
    return { status: 204, body: undefined }
  }
  if (method === 'PATCH') {
    state[collection][index] = make(body, state[collection][index])
    return ok(state[collection][index])
  }
  return fail(404, 'not_found', 'not found')
}

function channelRoute(method, parts, body, url) {
  if (method === 'GET' && parts[4] === 'accounts') return channelAccounts(url)
  const id = parts[4] ? Number(parts[4]) : undefined
  const action = parts[5] === 'templates' && parts[6] ? parts[6] : parts[5]
  const channel = state.channels.find(item => item.id === id)
  if (id !== undefined && !channel) return fail(404, 'not_found', 'not found')
  if (action === 'tiktok' && parts[6] === 'shortcuts') return tiktokShortcutsRoute(method, channel, parts[7], body)
  if (action === 'tiktok' && parts[6] === 'sync') return tiktokSyncRoute(method)
  if (action === 'sending') return campaignsRoute(mockContext(), method, parts, url, body)
  if (method === 'GET' && action === 'ref') return ok({ id: channel.id, name: channel.name, ...twilioRef(channel) })
  if (action === 'flows' || (parts[5] === 'flows' && parts[6] === 'sync')) return channelFlows(channel, method, parts[6], body, url)
  if (action === 'templates') return method === 'GET' ? templateList(url) : createTemplate(channel, body)
  if (action === 'automation' && (method === 'GET' || method === 'PATCH')) return automationRoute(method, channel, body)
  if (method === 'POST' && action === 'uploads') return templateSample(body)
  if (method === 'POST' && action === 'test') {
    channel.state = 'connected'
    channel.last_error = null
    channel.health = { ...(channel.health.checked_at ? channel.health : seedHealth(ago)), checked_at: iso(Date.now()) }
    return ok(channel)
  }
  if (channel) {
    const answer = channelHealthRoute(mockContext(), method, action, parts, url, body, channel)
    if (answer) return answer
  }
  if (method === 'POST' && action === 'sync') return ok(list(state.templates))
  const team = value => value ? { id: value, name: state.teams.find(item => item.id === value)?.name ?? '' } : null
  if (method === 'POST' && id === undefined) return createChannel(body, team)
  return crud('channels', method, id, body, (input, current) => ({
    ...current,
    ...(current.connection.provider === 'twilio' && 'meta_connection_id' in input ? metaLink(input) : {}),
    name: input.name ?? current.name, state: input.state ?? current.state,
    team: 'team_id' in input ? team(input.team_id) : current.team,
  }))
}

// A channel runs on a connected account of its kind's provider; it holds no credential. WhatsApp names its number.
function createChannel(input, team) {
  const kind = input.kind
  if (!PROVIDERS[kind]) return fail(422, 'invalid', 'kind must be whatsapp or tiktok', 'kind')
  if (typeof input.name !== 'string' || !input.name.trim()) return fail(422, 'invalid', 'اسم القناة مطلوب', 'name')
  const account = state.accounts[input.connection_id]
  if (!Number.isInteger(input.connection_id) || input.connection_id < 1) return fail(422, 'invalid', 'اختر حسابًا مربوطًا', 'connection_id')
  if (account && !PROVIDERS[kind].includes(account.provider)) return fail(422, 'invalid', 'الحساب ليس من مزوّد هذه القناة', 'connection_id')
  const twilio = account?.provider === 'twilio'
  const phonePattern = twilio ? /^\+[1-9]\d{6,14}$/ : /^\d{5,32}$/
  if (kind === 'whatsapp' && !phonePattern.test(input.phone_number_id ?? '')) return fail(422, 'invalid', 'معرّف رقم الهاتف غير صحيح', 'phone_number_id')
  if (kind === 'tiktok' && 'phone_number_id' in input) return fail(422, 'invalid', 'قناة TikTok بلا رقم هاتف', 'phone_number_id')
  const connection = account ?? {
    id: input.connection_id, provider: PROVIDERS[kind][0], external_id: `mock-${input.connection_id}`, label: `حساب ${input.connection_id}`,
    app_id: null, state: 'connected', status_message: '',
  }
  const channel = {
    id: state.ids.channel++, company_id: 1, name: input.name.trim(), kind, state: twilio ? 'draft' : 'connected',
    ...(twilio ? { ...metaLink(input), twilio_webhook_url: 'https://liwan.test/api/v1/inbox/hooks/whatsapp' } : {}), team: team(input.team_id ?? null),
    phone_number_id: kind === 'whatsapp' ? input.phone_number_id : null,
    connection: { ...connection, state: 'connected', status_message: '' },
    last_error: null, last_event_at: null, health: emptyHealth(),
    needs_reconnect: false, tiktok_welcome_audit: null, tiktok_questions_enabled: false, tiktok_prompts_enabled: false,
  }
  state.channels.push(channel)
  return ok(channel)
}

// The accounts a channel of the kind may run on: the provider's, not disabled. Readable with the channels capability alone.
function channelAccounts(url) {
  const kind = url.searchParams.get('kind')
  if (!PROVIDERS[kind]) return fail(422, 'invalid', 'kind must be whatsapp or tiktok', 'kind')
  return ok(list(Object.values(state.accounts).filter(account => PROVIDERS[kind].includes(account.provider) && account.state !== 'disabled')))
}

/** Test hook: set or clear the Meta app id of an account (the integrations page edits it on the real server). */
export function setInboxConnectionAppId(connectionId, value) {
  if (state.accounts[connectionId]) state.accounts[connectionId].app_id = value
  for (const channel of state.channels) if (channel.connection.id === connectionId) channel.connection.app_id = value
}

// ---------------------------------------------------------------- TikTok (suggested questions, chat prompts, import)

const refuse = reason => ({ status: 422, body: { code: 'invalid', message: reason, details: { reason } } })

function tiktokShortcutsRoute(method, channel, tail, body) {
  if (tail === 'enable' && method === 'POST') {
    if (body.kind === 'question') channel.tiktok_questions_enabled = body.enabled
    else channel.tiktok_prompts_enabled = body.enabled
    const items = state.tiktokShortcuts.filter(item => item.kind === body.kind)
    return ok({ kind: body.kind, enabled: body.enabled, items, total: items.length })
  }
  if (tail === undefined && method === 'GET') return ok(list(state.tiktokShortcuts))
  if (tail === undefined && method === 'POST') {
    if (body.kind !== 'question' && body.kind !== 'prompt') return fail(422, 'invalid', 'kind must be question or prompt', 'kind')
    const ofKind = state.tiktokShortcuts.filter(item => item.kind === body.kind)
    if (ofKind.length >= (body.kind === 'question' ? 3 : 6)) return refuse('inbox_tiktok_auto_message_limit')
    const id = state.ids.shortcut++
    const created = {
      id, kind: body.kind, sequence: body.sequence ?? ofKind.length,
      question: body.kind === 'question' ? body.question : null, answer: body.kind === 'question' ? body.answer : null,
      title: body.kind === 'prompt' ? body.title : null, content: body.kind === 'prompt' ? body.content : null,
      provider_id: `mock_${id}`, audit: 'reviewing', sync_error: null,
    }
    state.tiktokShortcuts.push(created)
    return ok(created)
  }
  const id = Number(tail)
  const current = state.tiktokShortcuts.find(item => item.id === id)
  if (!current) return fail(404, 'not_found', 'not found')
  if (method === 'PATCH') {
    if (current.audit === 'reviewing') return refuse('inbox_tiktok_auto_message_reviewing')
    Object.assign(current, body, { audit: 'reviewing', provider_id: `mock_${id}`, sync_error: null })
    return ok(current)
  }
  if (method === 'DELETE') {
    state.tiktokShortcuts = state.tiktokShortcuts.filter(item => item.id !== id)
    return { status: 204, body: undefined }
  }
  return fail(404, 'not_found', 'not found')
}

function tiktokSyncRoute(method) {
  if (method === 'GET') return ok({ job: state.tiktokSync })
  if (state.tiktokSync && (state.tiktokSync.state === 'queued' || state.tiktokSync.state === 'running')) return refuse('inbox_tiktok_sync_running')
  state.tiktokSync = {
    id: (state.tiktokSync?.id ?? 0) + 1, state: 'queued', phase: 'single', conversations_count: 0, messages_count: 0,
    error: null, started_at: null, finished_at: null, created_at: iso(Date.now()),
  }
  return { status: 201, body: state.tiktokSync }
}

// ---------------------------------------------------------------- automation (working hours, automatic messages, rules)

const WEEKDAYS_BY_NAME = { Mon: 0, Tue: 1, Wed: 2, Thu: 3, Fri: 4, Sat: 5, Sun: 6 }
const CLOCK = /^([01]\d|2[0-3]):[0-5]\d$|^24:00$/
const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/

function hoursProblem(input) {
  if (!input || typeof input.timezone !== 'string' || !input.timezone) return ['timezone', 'المنطقة الزمنية مطلوبة']
  if (!Array.isArray(input.days) || !Array.isArray(input.holidays)) return ['days', 'صيغة الساعات غير صحيحة']
  for (const range of input.days) {
    if (!Number.isInteger(range.weekday) || range.weekday < 0 || range.weekday > 6 || !CLOCK.test(range.from) || !CLOCK.test(range.to)) return ['days', 'فترة غير صحيحة']
    if (range.from >= range.to) return ['days', 'تنتهي الفترة بعد أن تبدأ']
  }
  for (const holiday of input.holidays) {
    if (!holiday.name || !ISO_DATE.test(holiday.date_from) || !ISO_DATE.test(holiday.date_to) || holiday.date_from > holiday.date_to) return ['holidays', 'عطلة غير صحيحة']
  }
  return null
}

const cleanHours = input => ({
  timezone: input.timezone,
  days: input.days.map(({ weekday, from, to }) => ({ weekday, from, to })),
  holidays: input.holidays.map(({ name, date_from, date_to }) => ({ name, date_from, date_to })),
})

function saveHours(input, store) {
  const problem = hoursProblem(input)
  if (problem) return fail(422, 'invalid', problem[1], problem[0])
  store(cleanHours(input))
  return null
}

/** Whether `at` falls inside the hours: no ranges at all means always open, a holiday means closed. */
function insideHours(hours, at) {
  if (!hours.days.length) return true
  const parts = Object.fromEntries(new Intl.DateTimeFormat('en-US', {
    timeZone: hours.timezone, weekday: 'short', hour: '2-digit', minute: '2-digit', hourCycle: 'h23', year: 'numeric', month: '2-digit', day: '2-digit',
  }).formatToParts(at).map(part => [part.type, part.value]))
  const date = `${parts.year}-${parts.month}-${parts.day}`
  if (hours.holidays.some(holiday => holiday.date_from <= date && date <= holiday.date_to)) return false
  const clock = `${parts.hour}:${parts.minute}`
  return hours.days.some(range => range.weekday === WEEKDAYS_BY_NAME[parts.weekday] && range.from <= clock && clock < range.to)
}

function teamHoursRoute(method, id, body) {
  if (!state.teams.some(item => item.id === id)) return fail(404, 'not_found', 'not found')
  if (method === 'PUT') {
    if (body.working_hours === null) state.teamHours.delete(id)
    else {
      const refusal = saveHours(body.working_hours, value => state.teamHours.set(id, value))
      if (refusal) return refusal
    }
  }
  return ok({ working_hours: state.teamHours.get(id) ?? null })
}

const AUTO_PURPOSES = ['welcome', 'away']

function automationProblem(automation) {
  for (const purpose of AUTO_PURPOSES) {
    const block = automation[purpose]
    if (block?.enabled && !block.content) return [`${purpose}.content`, 'الرسالة المفعّلة تحتاج محتوى']
  }
  const csat = automation.csat
  if (!csat?.question || !csat.good || !csat.neutral || !csat.bad || [csat.good, csat.neutral, csat.bad].some(label => label.length > 20)) return ['csat', 'نص الاستبيان غير صحيح']
  return null
}

function automationRoute(method, channel, body) {
  const current = state.automation.get(channel.id) ?? {
    welcome: { enabled: false, idle_days: 0, content: null },
    away: { enabled: false, repeat_hours: 12, content: null },
    csat: { enabled: false, question: 'كيف كانت تجربتك معنا؟', good: 'ممتاز', neutral: 'مقبول', bad: 'سيئ' },
  }
  if (method === 'PATCH') {
    const next = { ...current, ...body }
    const problem = automationProblem(next)
    if (problem) return fail(422, 'invalid', problem[1], problem[0])
    state.automation.set(channel.id, next)
    return ok(next)
  }
  return ok(current)
}

// Case, Arabic diacritics, tatweel and alef / yaa / hamza variants do not matter when words are compared.
const normalizeText = text => String(text ?? '').toLowerCase().replace(/[ً-ٰٟـ]/g, '').replace(/[أإآٱ]/g, 'ا').replace(/ى/g, 'ي').replace(/ؤ/g, 'و').replace(/ئ/g, 'ي').trim()

const ASSIGNMENT_POLICIES = ['manual', 'round_robin', 'least_open']

function flowInputField(flow, key) {
  return flow?.screens.flatMap(screen => screen.fields).find(field => 'key' in field && field.key === key) ?? null
}

function validIsoDate(value) {
  if (typeof value !== 'string' || !ISO_DATE.test(value)) return false
  const [year, month, day] = value.split('-').map(Number)
  const date = new Date(Date.UTC(year, month - 1, day))
  return date.getUTCFullYear() === year && date.getUTCMonth() + 1 === month && date.getUTCDate() === day
}

function flowConditionProblem(flow, fieldKey, answerValue) {
  if (fieldKey === null && answerValue === null) return null
  if (fieldKey !== null && (typeof fieldKey !== 'string' || !fieldKey || fieldKey.length > 40)) return ['flow_field_key', 'مفتاح الحقل غير صالح']
  if (answerValue !== null && (typeof answerValue !== 'string' || !answerValue || answerValue.length > 200)) return ['flow_answer_value', 'قيمة الإجابة غير صالحة']
  if (fieldKey !== null && answerValue === null) return ['flow_answer_value', 'الإجابة المطابقة مطلوبة']
  if (fieldKey === null && answerValue !== null) return ['flow_field_key', 'حقل النموذج مطلوب']
  if (!flow || !flow.supported) return ['flow_field_key', 'الحقل غير موجود في هذا النموذج']
  const field = flowInputField(flow, fieldKey)
  if (!field) return ['flow_field_key', 'الحقل غير موجود في هذا النموذج']
  if ('options' in field && !field.options.some(option => option.key === answerValue)) return ['flow_answer_value', 'الخيار غير موجود في هذا الحقل']
  if (field.kind === 'opt_in' && answerValue !== 'true' && answerValue !== 'false') return ['flow_answer_value', 'قيمة الموافقة يجب أن تكون true أو false']
  if (field.kind === 'date' && !validIsoDate(answerValue)) return ['flow_answer_value', 'صيغة التاريخ غير صحيحة']
  if ((field.kind === 'text_input' || field.kind === 'text_area') && !normalizeText(answerValue)) return ['flow_answer_value', 'الإجابة يجب أن تحتوي على حرف أو رقم']
  return null
}

function flowAnswerMatches(rule, flow, flowAnswers) {
  if (!rule.flow_field_key || !rule.flow_answer_value) return true
  if (!flowAnswers || !(rule.flow_field_key in flowAnswers)) return false
  const raw = flowAnswers[rule.flow_field_key]
  if (raw === null || raw === undefined) return false
  const expected = rule.flow_answer_value
  const field = flowInputField(flow, rule.flow_field_key)
  if (!field) return false
  if ('options' in field) {
    if (Array.isArray(raw)) return raw.includes(expected)
    return typeof raw === 'string' && raw === expected
  }
  if (field.kind === 'opt_in') {
    if (typeof raw === 'boolean') return String(raw) === expected
    return (raw === 'true' || raw === 'false') && raw === expected
  }
  if (field.kind === 'date') return typeof raw === 'string' && raw === expected
  if (field.kind === 'text_input' || field.kind === 'text_area') return typeof raw === 'string' && normalizeText(raw) === normalizeText(expected)
  return false
}

function ruleMatches(rule, { channelId, text, optionId, flowId = null, flowAnswers = null, inside }) {
  if (rule.channel && rule.channel.id !== channelId) return false
  if (rule.hours === 'inside' && !inside) return false
  if (rule.hours === 'outside' && inside) return false
  const words = rule.keywords.map(normalizeText)
  const said = normalizeText(text)
  if (rule.match_kind === 'any') return true
  if (rule.match_kind === 'option') return !!optionId && optionId === rule.option_id
  if (rule.match_kind === 'flow') {
    if (flowId === null || flowId !== rule.flow?.id) return false
    if (!rule.flow_field_key) return true
    return flowAnswerMatches(rule, state.flows.find(item => item.id === flowId), flowAnswers)
  }
  if (!said) return false
  if (rule.match_kind === 'exact') return words.includes(said)
  if (rule.match_kind === 'starts_with') return words.some(word => said.startsWith(word))
  return words.some(word => said.includes(word))
}

function ruleTest(body) {
  if (!state.channels.some(item => item.id === body.channel_id)) return fail(422, 'invalid', 'القناة غير موجودة', 'channel_id')
  if ('flow_answers' in body && body.flow_answers !== null && body.flow_answers !== undefined) {
    if (typeof body.flow_answers !== 'object' || Array.isArray(body.flow_answers)) return fail(422, 'invalid', 'إجابات النموذج غير صالحة', 'flow_answers')
  }
  const inside = insideHours(state.hours, body.at ? new Date(body.at) : new Date())
  const automation = state.automation.get(body.channel_id)
  const autoMessage = !inside && automation?.away.enabled ? 'away' : inside && automation?.welcome.enabled ? 'welcome' : null
  const matched = []
  for (const rule of [...state.rules].sort((a, b) => a.sequence - b.sequence)) {
    if (!rule.active || !ruleMatches(rule, { channelId: body.channel_id, text: body.text, optionId: body.option_id, flowId: body.flow_id ?? null, flowAnswers: body.flow_answers ?? null, inside })) continue
    matched.push({ id: rule.id, name: rule.name })
    if (rule.stop) break
  }
  return ok({ inside_hours: inside, auto_message: autoMessage, rules: matched })
}

const TEXT_KINDS = ['contains', 'exact', 'starts_with']

function ruleProblem(rule, input) {
  if (!rule.name?.trim()) return ['name', 'اسم القاعدة مطلوب']
  if (TEXT_KINDS.includes(rule.match_kind) && !(rule.keywords.length > 0 && rule.option_id === null)) return ['keywords', 'الكلمات مطلوبة لهذا النوع']
  if (rule.match_kind === 'option' && !(rule.option_id && rule.keywords.length === 0)) return ['option_id', 'معرّف الخيار مطلوب']
  if (rule.match_kind === 'any' && (rule.keywords.length || rule.option_id)) return ['match_kind', 'لا كلمات مع هذا النوع']
  if (rule.match_kind === 'flow' && !(rule.flow && rule.keywords.length === 0 && rule.option_id === null)) return ['flow_id', 'النموذج مطلوب لهذا النوع']
  if (rule.match_kind !== 'flow' && input.flow_id) return ['flow_id', 'النموذج يخص نوع «إرسال نموذج» فقط']
  if (rule.flow && rule.channel && state.flows.find(item => item.id === rule.flow.id)?.channel.id !== rule.channel.id) return ['flow_id', 'النموذج من قناة أخرى']
  if (rule.match_kind !== 'flow') {
    if (rule.flow_field_key !== null) return ['flow_field_key', 'شرط الحقل يخص نوع «إرسال نموذج» فقط']
    if (rule.flow_answer_value !== null) return ['flow_answer_value', 'شرط الإجابة يخص نوع «إرسال نموذج» فقط']
  } else if (rule.flow_field_key !== null || rule.flow_answer_value !== null) {
    const flow = rule.flow ? state.flows.find(item => item.id === rule.flow.id) : null
    const problem = flowConditionProblem(flow, rule.flow_field_key, rule.flow_answer_value)
    if (problem) return problem
  }
  if (input.channel_id && !state.channels.some(item => item.id === input.channel_id)) return ['channel_id', 'القناة غير موجودة']
  const acts = rule.reply || rule.team || rule.assignee || rule.tags.length || rule.priority || rule.resolve
  return acts ? null : ['reply', 'تحتاج القاعدة إجراءً واحدًا على الأقل']
}

const flowRef = id => { const flow = state.flows.find(item => item.id === id); return flow ? { id: flow.id, name: flow.name } : null }

function ruleFromWrite(input, current) {
  const refId = (value, list) => value ? list.find(item => item.id === value) ?? null : null
  const pick = (key, fallback) => (key in input ? input[key] : fallback)
  const cleanOptionalText = value => (typeof value === 'string' ? value.trim() : value)
  const team = 'team_id' in input ? refId(input.team_id, state.teams) : current?.team ?? null
  const assignee = 'assignee_id' in input ? ([ME, ...AGENTS].find(item => item.id === input.assignee_id) ?? null) : current?.assignee ?? null
  const channel = 'channel_id' in input ? refId(input.channel_id, state.channels) : current?.channel ?? null
  return {
    id: current?.id ?? state.ids.rule++,
    company_id: 1,
    sequence: current?.sequence ?? Math.max(0, ...state.rules.map(item => item.sequence)) + 10,
    channel: channel ? { id: channel.id, name: channel.name } : null,
    flow: 'flow_id' in input ? flowRef(input.flow_id) : current?.flow ?? null,
    name: pick('name', current?.name), active: pick('active', current?.active ?? true), match_kind: pick('match_kind', current?.match_kind),
    keywords: pick('keywords', current?.keywords ?? []), option_id: pick('option_id', current?.option_id ?? null),
    flow_field_key: 'flow_field_key' in input ? cleanOptionalText(input.flow_field_key) : (current?.flow_field_key ?? null),
    flow_answer_value: 'flow_answer_value' in input ? cleanOptionalText(input.flow_answer_value) : (current?.flow_answer_value ?? null),
    hours: pick('hours', current?.hours ?? 'any'),
    stop: pick('stop', current?.stop ?? true), reply: pick('reply', current?.reply ?? null), resolve: pick('resolve', current?.resolve ?? false),
    team: team ? { id: team.id, name: team.name } : null,
    assignee: assignee ? { id: assignee.id, name: assignee.name } : null,
    tags: 'tag_ids' in input ? state.tags.filter(tag => input.tag_ids.includes(tag.id)) : current?.tags ?? [],
    priority: pick('priority', current?.priority ?? null),
  }
}

function ruleRoute(method, parts, body) {
  const id = parts[4] && /^\d+$/.test(parts[4]) ? Number(parts[4]) : undefined
  if (parts[4] === 'reorder' && method === 'POST') {
    const ids = body.ids ?? []
    if (ids.length !== state.rules.length || !state.rules.every(rule => ids.includes(rule.id))) return fail(422, 'invalid', 'ترتيب غير مكتمل', 'ids')
    ids.forEach((ruleId, index) => { state.rules.find(rule => rule.id === ruleId).sequence = (index + 1) * 10 })
    return ok(list([...state.rules].sort((a, b) => a.sequence - b.sequence)))
  }
  if (parts[4] === 'test' && method === 'POST') {
    if (!['channel_id', 'text', 'option_id', 'flow_id', 'at'].every(key => key in body)) return fail(422, 'invalid', 'كل المفاتيح الأربعة مطلوبة')
    return ruleTest(body)
  }
  if (id === undefined) {
    if (method === 'GET') return ok(list([...state.rules].sort((a, b) => a.sequence - b.sequence)))
    if (method !== 'POST') return undefined
    const created = ruleFromWrite(body)
    const problem = ruleProblem(created, body)
    if (problem) return fail(422, 'invalid', problem[1], problem[0])
    state.rules.push(created)
    return { status: 201, body: created }
  }
  const current = state.rules.find(rule => rule.id === id)
  if (!current) return fail(404, 'not_found', 'not found')
  if (method === 'GET') return ok(current)
  if (method === 'DELETE') {
    state.rules.splice(state.rules.indexOf(current), 1)
    state.boardNodes = state.boardNodes.filter(node => node.rule_id !== id)
    return { status: 204, body: undefined }
  }
  if (method === 'PATCH') {
    const next = ruleFromWrite(body, current)
    const problem = ruleProblem(next, body)
    if (problem) return fail(422, 'invalid', problem[1], problem[0])
    state.rules[state.rules.indexOf(current)] = next
    return ok(next)
  }
  return undefined
}

function boardLayoutRoute(method, body) {
  if (method === 'DELETE') {
    state.boardNodes = []
    return { status: 204, body: undefined }
  }
  if (method === 'PATCH') {
    const nodes = body.nodes ?? []
    if (!nodes.length || nodes.some(node => (node.key === null) === (node.rule_id === null))) return fail(422, 'invalid', 'خطوة غير صحيحة', 'nodes')
    if (nodes.some(node => node.rule_id !== null && !state.rules.some(rule => rule.id === node.rule_id))) return fail(422, 'invalid', 'القاعدة غير موجودة', 'rule_id')
    for (const node of nodes) {
      const place = state.boardNodes.findIndex(item => item.key === node.key && item.rule_id === node.rule_id)
      if (place < 0) state.boardNodes.push(node)
      else state.boardNodes[place] = node
    }
  } else if (method !== 'GET') return undefined
  return ok(list(state.boardNodes))
}

// A flow button is written with the form's id and read back with the form (a ref) and Meta's id.
const readButton = button => {
  if (button.type !== 'flow') return button
  const flow = state.flows.find(item => item.id === button.flow_id)
  return { type: 'flow', text: button.text, flow: flow ? { id: flow.id, name: flow.name } : null, provider_flow_id: flow?.provider_flow_id ?? '' }
}
const placeholderCount = text => Math.max(0, ...[...text.matchAll(/\{\{(\d+)\}\}/g)].map(match => Number(match[1])))
const AUTH_BODY = '{{1}} هو رمز التحقق الخاص بك.'
const AUTH_SECURITY = ' حفاظًا على أمانك، لا تشارك هذا الرمز مع أحد.'

// The stored template for a write: Meta's fixed text for authentication, the sample file for a media header, and the
// review status "pending" a template always gets when it is submitted. Returns { refusal } the way Meta or the server would.
function templateFromWrite(channel, input, current) {
  const duplicate = state.templates.some(item => item.id !== current?.id && item.name === input.name && item.language === input.language)
  if (duplicate) return { refusal: fail(422, 'invalid', 'Meta: a template with this name and language already exists.', 'name') }
  if (current && (input.name !== current.name || input.language !== current.language)) return { refusal: fail(422, 'invalid', 'الاسم واللغة لا يتغيران', 'name') }
  const base = { id: current?.id ?? state.ids.template++, name: input.name, language: input.language, category: input.category, status: 'pending', status_reason: null, quality: 'unknown', editable: false, otp_button_text: null, supported: true }
  if (input.category === 'authentication') {
    return {
      template: {
        ...base, header: null, body: AUTH_BODY + (input.add_security_recommendation ? AUTH_SECURITY : ''), body_examples: [],
        footer: input.code_expiration_minutes ? `تنتهي صلاحية هذا الرمز خلال ${input.code_expiration_minutes} دقيقة.` : null,
        buttons: [], otp_button_text: input.otp_button_text, add_security_recommendation: input.add_security_recommendation,
        code_expiration_minutes: input.code_expiration_minutes, param_count: 1,
      },
    }
  }
  if (/forbidden/i.test(input.body)) return { refusal: fail(422, 'invalid', 'Meta: the body contains text that is not allowed.', 'body') }
  let header = null
  if (input.header && ['image', 'video', 'document'].includes(input.header.type)) {
    if (!channel.connection.app_id) return { refusal: fail(422, 'invalid', 'معرّف تطبيق Meta مطلوب لرفع عينة الرأس', 'app_id') }
    const example = state.samples.get(input.header.example_attachment_id)
    if (!example) return { refusal: fail(422, 'invalid', 'ملف العينة غير موجود', 'header') }
    header = { type: input.header.type, example_attachment: example }
  } else header = input.header
  return {
    template: {
      ...base, header, body: input.body, body_examples: input.body_examples, footer: input.footer, buttons: input.buttons.map(readButton),
      add_security_recommendation: false, code_expiration_minutes: null, param_count: placeholderCount(input.body),
    },
  }
}

function templateList(url) {
  const wanted = { status: url.searchParams.get('status'), category: url.searchParams.get('category'), q: (url.searchParams.get('q') ?? '').trim().toLowerCase() }
  const items = state.templates
    .filter(item => !wanted.status || item.status === wanted.status)
    .filter(item => !wanted.category || item.category === wanted.category)
    .filter(item => !wanted.q || item.name.includes(wanted.q))
  return ok(page(items, url))
}

function createTemplate(channel, body) {
  const { template, refusal } = templateFromWrite(channel, body)
  if (refusal) return refusal
  state.templates.push(template)
  return { status: 201, body: template }
}

function templateRoute(method, id, body) {
  const index = state.templates.findIndex(item => item.id === id)
  if (index < 0) return fail(404, 'not_found', 'not found')
  const current = state.templates[index]
  if (method === 'GET') return ok(current)
  if (method === 'DELETE') {
    state.templates.splice(index, 1)
    return { status: 204, body: undefined }
  }
  if (method !== 'PATCH') return fail(404, 'not_found', 'not found')
  if (!current.supported) return fail(422, 'invalid', 'القالب غير مدعوم في ليوان')
  if (!current.editable) return fail(422, 'invalid', 'Meta: this template cannot be edited in its current status.')
  const { template, refusal } = templateFromWrite(state.channels[0], body, current)
  if (refusal) return refusal
  state.templates[index] = template
  return ok(template)
}

// ---------------------------------------------------------------- forms (WhatsApp Flows)

const FLOW_KEY = /^[a-z][a-z0-9_]{0,39}$/
const flowSummary = ({ completion_message, replaces, screens, validation_errors, ...summary }) => summary
const flowCounts = flow => { flow.error_count = flow.validation_errors.length; flow.submission_count = state.submissions.filter(item => item.flow?.id === flow.id).length }

function flowList(channel, url) {
  const wanted = { status: url.searchParams.get('status'), q: (url.searchParams.get('q') ?? '').trim().toLowerCase(), sendable: url.searchParams.get('sendable') }
  const items = state.flows
    .filter(flow => flow.channel.id === channel.id)
    .filter(flow => !wanted.status || flow.status === wanted.status)
    .filter(flow => !wanted.q || flow.name.toLowerCase().includes(wanted.q))
    .filter(flow => !wanted.sendable || flow.sendable === (wanted.sendable === 'true'))
    .map(flow => (flowCounts(flow), flowSummary(flow)))
  return ok(page(items, url))
}

// Every field is given its id and, for a choice, the option keys o1, o2, ... the server generates.
function storedScreens(input) {
  return input.screens.map((screen, index) => ({
    id: index + 1, key: `SCREEN_${String.fromCharCode(65 + index)}`, title: screen.title, footer_label: screen.footer_label,
    fields: screen.fields.map(field => ({ id: state.ids.field++, ...field, ...('options' in field ? { options: field.options.map((option, position) => ({ key: `o${position + 1}`, ...option })) } : {}) })),
  }))
}

// The contract's own cross-field rules, as the server re-checks them.
function flowProblem(input) {
  if (!input.name?.trim() || input.name.length > 128) return ['name', 'اسم النموذج مطلوب']
  if (!Array.isArray(input.screens) || input.screens.length < 1 || input.screens.length > 10) return ['screens', 'من شاشة إلى 10 شاشات']
  const inputs = input.screens.flatMap(screen => screen.fields).filter(field => 'key' in field)
  if (!inputs.length) return ['screens', 'يحتاج النموذج حقلًا واحدًا على الأقل يجمع إجابة']
  const keys = inputs.map(field => field.key)
  if (keys.some(key => !FLOW_KEY.test(key) || key === 'flow_token')) return ['screens', 'مفتاح إجابة غير صالح']
  if (new Set(keys).size !== keys.length) return ['screens', 'مفتاح الإجابة مكرر']
  return null
}

// Meta's side: text containing "forbidden" is rejected with a validation error at the field (children[i] of the screen).
function metaErrors(screens) {
  return screens.flatMap((screen, s) => screen.fields.flatMap((field, f) => {
    const text = field.text ?? field.label ?? ''
    return /forbidden/i.test(text) ? [{ message: 'Meta: the text contains words that are not allowed.', path: `$.screens[${s}].layout.children[${f}]`, line: null, column: null }] : []
  }))
}

function flowSave(channel, input, current) {
  const problem = flowProblem(input)
  if (problem) return { refusal: fail(422, 'invalid', problem[1], problem[0]) }
  if (state.flows.some(flow => flow.id !== current?.id && flow.channel.id === channel.id && flow.name === input.name)) return { refusal: fail(422, 'invalid', 'يوجد نموذج بهذا الاسم في القناة', 'name') }
  const screens = storedScreens(input)
  const stored = {
    ...(current ?? { id: state.ids.flow++, channel: { id: channel.id, name: channel.name }, status: 'draft', health: 'unknown', provider_flow_id: `44${String(Date.now()).slice(-10)}`, json_version: null, supported: true, sendable: false, published_at: null, replaces: null }),
    name: input.name, category: input.category, language: input.language, completion_message: input.completion_message, screens,
    editable: true, version_warning: null, updated_at: iso(Date.now()), validation_errors: metaErrors(screens),
  }
  flowCounts(stored)
  return { flow: stored }
}

function flowRoute(method, id, action, body, url) {
  const flow = state.flows.find(item => item.id === id)
  if (!flow) return fail(404, 'not_found', 'not found')
  flowCounts(flow)
  if (!action) {
    if (method === 'GET') return ok(flow)
    if (method === 'PATCH') {
      if (!flow.editable) return fail(422, 'invalid', 'لا يُعدَّل النموذج بعد نشره، انسخه لتعدّله')
      const { flow: next, refusal } = flowSave(state.channels.find(item => item.id === flow.channel.id), body, flow)
      if (refusal) return refusal
      const broken = state.rules.filter(rule => rule.flow?.id === flow.id && rule.flow_field_key && flowConditionProblem(next, rule.flow_field_key, rule.flow_answer_value))
      if (broken.length) return fail(422, 'invalid', `قواعد الأتمتة تعتمد على حقول أو خيارات محذوفة: ${broken.map(rule => rule.name).join('، ')}`, 'screens')
      state.flows[state.flows.indexOf(flow)] = next
      return ok(next)
    }
    if (method === 'DELETE') {
      if (flow.status !== 'draft') return fail(422, 'invalid', 'تُحذف المسودات فقط')
      state.flows.splice(state.flows.indexOf(flow), 1)
      return { status: 204, body: undefined }
    }
    return undefined
  }
  if (action === 'preview' && method === 'GET') {
    if (!flow.provider_flow_id) return fail(422, 'invalid', 'النموذج غير موجود في Meta')
    return ok({ url: `https://business.facebook.com/wa/manage/flows/preview/mock-${flow.id}`, expires_at: iso(Date.now() + 30 * 24 * HOUR) })
  }
  if (action === 'submissions' && method === 'GET') {
    const from = url.searchParams.get('date_from')
    const to = url.searchParams.get('date_to')
    const items = state.submissions
      .filter(item => item.flow?.id === id)
      .filter(item => !from || item.submitted_at.slice(0, 10) >= from)
      .filter(item => !to || item.submitted_at.slice(0, 10) <= to)
      .sort((a, b) => Date.parse(b.submitted_at) - Date.parse(a.submitted_at))
    return ok(page(items, url))
  }
  if (method !== 'POST') return undefined
  if (action === 'publish') {
    if (flow.status !== 'draft') return fail(422, 'invalid', 'تُنشر المسودات فقط')
    if (flow.validation_errors.length) return fail(422, 'invalid', 'أصلح مشكلات Meta قبل النشر')
    const original = flow.replaces && state.flows.find(item => item.id === flow.replaces.id)
    if (original) {
      const broken = state.rules.filter(rule => rule.flow?.id === original.id && rule.flow_field_key && flowConditionProblem(flow, rule.flow_field_key, rule.flow_answer_value))
      if (broken.length) return fail(422, 'invalid', `قواعد الأتمتة تعتمد على حقول أو خيارات محذوفة في هذه النسخة: ${broken.map(rule => rule.name).join('، ')}`, 'replace')
    }
    Object.assign(flow, { status: 'published', health: 'available', sendable: true, editable: false, json_version: '7.3', published_at: iso(Date.now()), updated_at: iso(Date.now()) })
    if (original) {
      Object.assign(original, { status: 'deprecated', sendable: false })
      for (const rule of state.rules) if (rule.flow?.id === original.id) rule.flow = { id: flow.id, name: flow.name }
      flow.replaces = null
    }
    return ok(flow)
  }
  if (action === 'deprecate') {
    if (flow.status !== 'published') return fail(422, 'invalid', 'يُوقف المنشور فقط')
    Object.assign(flow, { status: 'deprecated', sendable: false, updated_at: iso(Date.now()) })
    return ok(flow)
  }
  if (action === 'copy') {
    if (!flow.supported) return fail(422, 'invalid', 'لا يُنسخ نموذج من WhatsApp Manager')
    if (!body.name?.trim()) return fail(422, 'invalid', 'اسم النسخة مطلوب', 'name')
    const channel = state.channels.find(item => item.id === flow.channel.id)
    const { flow: copy, refusal } = flowSave(channel, {
      name: body.name.trim(), category: flow.category, language: flow.language, completion_message: flow.completion_message,
      screens: flow.screens.map(({ title, footer_label, fields }) => ({ title, footer_label, fields: fields.map(({ id: _id, ...field }) => ({ ...field, ...('options' in field ? { options: field.options.map(({ key: _key, ...option }) => option) } : {}) })) })),
    })
    if (refusal) return refusal
    copy.replaces = body.replace ? { id: flow.id, name: flow.name } : null
    state.flows.push(copy)
    return { status: 201, body: copy }
  }
  return undefined
}

function channelFlows(channel, method, action, body, url) {
  if (action === 'sync' && method === 'POST') return ok(list(state.flows.filter(flow => flow.channel.id === channel.id).map(flowSummary)))
  if (method === 'GET') return flowList(channel, url)
  const { flow, refusal } = flowSave(channel, body)
  if (refusal) return refusal
  state.flows.push(flow)
  return { status: 201, body: flow }
}

// Test hook: the customer answers a form sent in a conversation (what the signed webhook does on the server).
function answerFlow(body) {
  const conv = state.conversations.find(item => item.id === body.conversation_id)
  const flow = state.flows.find(item => item.id === body.flow_id)
  if (!conv || !flow) return fail(404, 'not_found', 'not found')
  const request = state.messages[conv.id].find(item => item.interactive?.flow_id === flow.id && item.direction === 'out')
  const sample = field => {
    const text = body.values?.[field.key]
    if ('options' in field) return { key: field.key, label: field.label, kind: field.kind, choices: (field.kind === 'checkbox' ? field.options.slice(0, 1) : field.options.slice(0, 1)).map(({ key, title }) => ({ key, title })) }
    if (field.kind === 'date') return { key: field.key, label: field.label, kind: 'date', value: text ?? '2026-11-10' }
    if (field.kind === 'opt_in') return { key: field.key, label: field.label, kind: 'opt_in', value: true }
    return { key: field.key, label: field.label, kind: field.kind, value: text ?? 'قيمة تجريبية' }
  }
  const answers = flow.screens.flatMap(screen => screen.fields).filter(field => 'key' in field).map(sample)
  const created = appendMessage(conv, { direction: 'in', kind: 'flow_response', body: flow.name, author: null, delivery_state: 'received', reply_to: request ? { id: request.id, preview: request.body.slice(0, 80) } : null })
  const submission = {
    id: state.ids.submission++, flow: { id: flow.id, name: flow.name }, conversation_id: conv.id, contact: { id: conv.contact.id, name: conv.contact.name, erased: conv.contact.erased },
    request_message_id: request?.id ?? null, message_id: created.id, submitted_at: created.created_at, answers,
  }
  created.flow_response = submission
  state.submissions.push(submission)
  conv.last_message_at = created.created_at
  conv.last_message_preview = flow.name
  conv.last_message_kind = created.kind
  return { status: 201, body: created }
}

const PICTURE = '<svg xmlns="http://www.w3.org/2000/svg" width="480" height="320"><rect width="480" height="320" fill="#d7e6f5"/><circle cx="130" cy="110" r="38" fill="#f2c94c"/><path d="M0 320 150 170l90 90 80-70 160 130z" fill="#5b8db8"/></svg>'

// The file of an attachment: a drawn picture for images, a tiny PDF otherwise.
function downloadOf(messageId, attachmentId) {
  const item = Object.values(state.messages).flat().find(candidate => candidate.id === messageId)
  const attachment = item?.attachments.find(candidate => candidate.id === attachmentId)
  if (attachment?.mimetype.startsWith('image/')) return { filename: 'file.svg', mime: 'image/svg+xml', body: PICTURE }
  return { filename: 'file.pdf', mime: 'application/pdf', body: '%PDF-1.4\n%%EOF\n' }
}

/** Answers an inbox route, or returns undefined for a path this module does not own. `{ status, body }` or `{ file }`. */
// Availability: the manual switch, plus a shift that is checked against the clock only while the setting is on.
function agentItem(person) {
  const status = state.agentStatus.get(person.id) ?? { available: true, ranges: [] }
  const inShift = !state.settings.agent_shifts_enabled || !status.ranges.length || status.ranges.some(range => inRange(range))
  return { id: person.id, name: person.name, available: status.available, in_shift: inShift, effective_available: status.available && inShift }
}
function inRange(range) {
  const now = new Date()
  const weekday = (now.getDay() + 6) % 7
  const clock = now.toTimeString().slice(0, 5)
  return range.weekday === weekday && range.from <= clock && clock < range.to
}
// HR's week from today: Sunday to Thursday, nine to five.
function hrWeek() {
  return Array.from({ length: 7 }, (_, offset) => {
    const day = new Date(Date.now() + offset * 24 * HOUR)
    return { date: day.toISOString().slice(0, 10), shifts: [5, 6].includes(day.getUTCDay()) ? [] : [{ from: '09:00', to: '17:00' }] }
  })
}
// The shift routes of the inbox bridge to HR for one agent.
function hrShiftRoute(method, id, [tail, requestId, action], body) {
  const request = state.hrShifts.get(id) ?? null
  if (tail === 'shift-source' && method === 'GET') {
    return ok(state.hrShifts.has(id) ? { managed_by: 'hr', week: hrWeek(), request, can_request: true } : { managed_by: 'inbox', week: [], request: null, can_request: false })
  }
  if (method !== 'POST') return fail(404, 'not_found', 'not found')
  if (action === 'withdraw') {
    if (!request || request.id !== Number(requestId)) return fail(404, 'not_found', 'not found')
    if (request.state !== 'pending') return fail(409, 'shift_request_decided', 'decided')
    const withdrawn = { ...request, state: 'withdrawn', can_withdraw: false }
    state.hrShifts.set(id, withdrawn)
    return ok(withdrawn)
  }
  if (!state.hrShifts.has(id)) return fail(422, 'agent_not_employee', 'not an employee')
  if (request?.state === 'pending') return fail(409, 'shift_request_pending', 'pending')
  const raised = { id: (request?.id ?? 0) + 1, date_start: body.date_start, date_end: body.date_end ?? null, note: body.note, state: 'pending', rejection_reason: null, can_withdraw: true, created_at: iso(Date.now()) }
  state.hrShifts.set(id, raised)
  return { status: 201, body: raised }
}
function agentsRoute(method, id, rest, url, body) {
  const [tail] = rest
  const people = [ME, ...AGENTS]
  if (id === undefined && method === 'GET') {
    const q = (url.searchParams.get('q') ?? '').trim()
    return ok(page(people.filter(agent => !q || agent.name.includes(q)).map(agentItem), url))
  }
  const person = people.find(item => item.id === id)
  if (!person) return fail(404, 'not_found', 'not found')
  if (method === 'GET' && tail === undefined) return ok(agentItem(person))
  if (tail === 'shift-source' || tail === 'shift-requests') return hrShiftRoute(method, id, rest, body)
  const status = state.agentStatus.get(id) ?? { available: true, ranges: [] }
  if (tail === 'shifts' && (method === 'GET' || method === 'PUT')) {
    if (method === 'PUT' && state.hrShifts.has(id)) return fail(409, 'shifts_managed_by_hr', 'HR owns these hours')
    if (method === 'PUT') state.agentStatus.set(id, { ...status, ranges: body.ranges })
    return ok({ ranges: (state.agentStatus.get(id) ?? status).ranges })
  }
  if (method !== 'PATCH' || typeof body.available !== 'boolean') return fail(422, 'invalid', 'invalid', 'available')
  state.agentStatus.set(id, { ...status, available: body.available })
  if (!body.available && state.settings.unavailable_release === 'release') {
    for (const conv of state.conversations) if (conv.assignee?.id === id && ['open', 'pending'].includes(conv.state)) conv.assignee = null
  }
  return ok(agentItem(person))
}

export function inboxPreviewData(method, path, url, body = {}) {
  const parts = segments(path)
  if (parts[2] === 'settings' && parts[3] === 'inbox') {
    if (parts[4] === 'campaigns') return campaignsRoute(mockContext(), method, parts, url, body)
    if (parts[4] === 'presets' && (method === 'POST' || method === 'GET')) {
      if (!PRESETS[parts[5]]) return fail(404, 'not_found', 'unknown preset')
      if (method === 'GET') return ok(presetPreview(parts[5]))
      applyPreset(parts[5])
      return ok(state.settings)
    }
    if (method === 'PATCH') {
      if ('assignment_policy' in body && !['manual', 'round_robin', 'least_open'].includes(body.assignment_policy)) return fail(422, 'invalid', 'سياسة التوزيع غير معروفة', 'assignment_policy')
      Object.assign(state.settings, body)
    }
    return ok(state.settings)
  }
  if (parts[2] !== 'inbox') return undefined
  const resource = parts[3]
  const id = parts[4] && /^\d+$/.test(parts[4]) ? Number(parts[4]) : undefined

  if (resource === 'audiences' || resource === 'campaigns' || (resource === 'contacts' && (parts[4] === 'import' || parts[5] === 'marketing'))) return campaignsRoute(mockContext(), method, parts, url, body)
  if (resource === 'contacts' && id !== undefined && method === 'GET' && parts.length === 5) {
    const contact = state.contacts.find(item => item.id === id)
    return contact ? ok({ ...contact, customer: null }) : fail(404, 'not_found', 'not found')
  }
  // Catalog, product-message and order routes first: the conversation and channel branches below answer any sub-path.
  const catalogAnswer = catalogPreviewRoute(state, method, parts, url, body, { me: ME, appendMessage, appendInbound })
  if (catalogAnswer) return catalogAnswer

  if (resource === 'conversations') {
    if (parts[4] === 'export.csv') return { file: { filename: 'conversations.csv', body: 'id,contact,state\n' + state.conversations.map(c => `${c.id},${c.contact.name},${c.state}`).join('\n') + '\n' } }
    if (parts[4] === 'counts' && parts.length === 5) return method === 'GET' ? conversationCounts(url) : undefined
    if (id === undefined) return method === 'GET' ? ok(conversationList(url)) : undefined
    const conv = state.conversations.find(item => item.id === id)
    if (!conv) return fail(404, 'not_found', 'not found')
    if (parts[5] === 'messages') {
      if (method === 'POST') return reply(conv, body)
      settleStatuses(conv)
      const all = state.messages[conv.id]
      decorateCarts(state, all)
      const offset = Math.max(0, Number(url.searchParams.get('offset') ?? 0) || 0)
      const limit = Math.max(1, Number(url.searchParams.get('limit') ?? 50) || 50)
      return ok({ items: all.slice(Math.max(0, all.length - offset - limit), all.length - offset), total: all.length })
    }
    if (parts[5] === 'flow-submissions' && method === 'GET') return ok(list(state.submissions.filter(item => item.conversation_id === conv.id)))
    if (parts[5] === 'uploads' && method === 'POST') return upload(conv, body)
    if (parts[5] === 'opportunity') {
      state.opportunities ??= {}
      const toRef = record => ({
        id: record.id,
        contact_name: record.contact_name,
        stage: record.stage ? { id: record.stage.id, name: record.stage.name } : null,
        status: record.status,
        active: record.active,
      })
      if (method === 'GET') {
        const saved = state.opportunities[conv.id]
        if (!saved) return ok({ opportunity: null, hidden: false })
        const live = crmPreviewLead(saved.id)
        if (!live) {
          delete state.opportunities[conv.id]
          return ok({ opportunity: null, hidden: false })
        }
        return ok({ opportunity: toRef(live), hidden: false })
      }
      if (method === 'POST') {
        const existing = state.opportunities[conv.id]
        if (existing) {
          const live = crmPreviewLead(existing.id)
          if (live) return ok(toRef(live))
          delete state.opportunities[conv.id]
        }
        const sourceId = conv.channel?.kind === 'whatsapp' ? 3 : conv.channel?.kind === 'tiktok' ? 4 : undefined
        const res = crmPreviewWrite('POST', '/api/v1/crm/opportunities', {
          contact_name: conv.contact.name || conv.contact.phone || '',
          phone: conv.contact.phone || '',
          email: conv.contact.email || '',
          ...(sourceId ? { source_id: sourceId } : {}),
        })
        if (res.status !== 200) return { status: res.status, body: res.body }
        const ref = toRef(res.body)
        state.opportunities[conv.id] = ref
        setOpportunityConversation(ref.id, conv)
        return ok(ref)
      }
      if (method === 'PUT') {
        const oppId = Number(body.opportunity_id)
        if (!Number.isInteger(oppId) || oppId <= 0) return fail(422, 'invalid', 'الفرصة غير صالحة', 'opportunity_id')
        const found = crmPreviewLead(oppId)
        if (!found) return fail(404, 'not_found', 'not found')
        const prevId = state.opportunities[conv.id]?.id
        if (prevId && prevId !== oppId) removeOpportunityConversation(prevId, conv.id)
        const linked = toRef(found)
        state.opportunities[conv.id] = linked
        setOpportunityConversation(linked.id, conv)
        return ok(linked)
      }
      if (method === 'DELETE') {
        const prevId = state.opportunities[conv.id]?.id
        if (prevId) removeOpportunityConversation(prevId, conv.id)
        delete state.opportunities[conv.id]
        return { status: 204, body: undefined }
      }
    }
    if (parts[5] === 'tickets' && method === 'GET') return ok({ items: [], total: 0 })
    if (parts[5] === 'typing' && method === 'POST') return { status: 204, body: undefined }
    if (parts[5] === 'notes' && method === 'POST') {
      if (!String(body.body ?? '').trim()) return fail(422, 'invalid', 'الملاحظة فارغة', 'body')
      return ok(appendMessage(conv, { direction: 'note', body: body.body.trim(), delivery_state: 'sent' }))
    }
    if (parts[5] === 'read' && method === 'POST') {
      conv.unread = false
      return { status: 204, body: undefined }
    }
    if (method === 'PATCH') return patchConversation(conv, body)
    return ok(detail(conv))
  }
  if (resource === 'messages' && id !== undefined) {
    if (parts[5] === 'retry' && method === 'POST') {
      const item = Object.values(state.messages).flat().find(candidate => candidate.id === id)
      if (!item || item.delivery_state !== 'failed') return fail(422, 'invalid', 'only a failed message can be retried')
      Object.assign(item, { delivery_state: 'queued', error: null, error_code: null, unconfirmed: false })
      state.statuses.set(item.id, Date.now())
      return ok(item)
    }
    if (parts[5] === 'attachments' && parts[7] === 'download') return { file: downloadOf(id, Number(parts[6])) }
    if (parts[5] === 'reaction' && method === 'POST') {
      const item = Object.values(state.messages).flat().find(candidate => candidate.id === id)
      return item ? react(item, body) : fail(404, 'not_found', 'not found')
    }
    return undefined
  }
  if (resource === 'contacts' && id !== undefined && method === 'PATCH') {
    const contact = state.contacts.find(item => item.id === id)
    if (!contact) return fail(404, 'not_found', 'not found')
    Object.assign(contact, body)
    for (const conv of state.conversations) if (conv.contact.id === id) conv.contact = { ...contact }
    return ok(contact)
  }
  if (resource === 'agents') return agentsRoute(method, id, parts.slice(5), url, body)
  if (resource === 'hr' && parts[4] === 'shift-ownership' && method === 'GET') return ok({ agents: AGENTS.length + 1, managed_by_hr: state.hrShifts.size })
  if (resource === 'canned-replies') return crud('canned', method, id, body, (input, current) => ({ id: current?.id ?? state.ids.canned++, shortcut: input.shortcut ?? current.shortcut, body: input.body ?? current.body }))
  if (resource === 'tags') return crud('tags', method, id, body, (input, current) => ({ id: current?.id ?? state.ids.tag++, name: input.name ?? current.name }))
  if (resource === 'working-hours' && (method === 'GET' || method === 'PUT')) {
    if (method === 'PUT') {
      const refusal = saveHours(body, value => { state.hours = value })
      if (refusal) return refusal
    }
    return ok(state.hours)
  }
  if (resource === 'automation' && parts[4] === 'channels' && method === 'GET') return ok(list(state.channels.map(({ id, company_id, name, kind, state: channelState, connection }) => ({ id, company_id, name, kind, state: channelState, ...(connection.provider === 'twilio' ? { provider: 'twilio', has_meta: false } : {}) }))))
  if (resource === 'rules') return ruleRoute(method, parts, body)
  if (resource === 'board' && parts[4] === 'layout') return boardLayoutRoute(method, body)
  if (resource === 'teams' && id !== undefined && parts[5] === 'working-hours' && (method === 'GET' || method === 'PUT')) return teamHoursRoute(method, id, body)
  if (resource === 'teams') {
    if (method === 'POST' && id === undefined && (!Object.prototype.hasOwnProperty.call(body, 'assignment_policy') || body.assignment_policy === undefined)) {
      return fail(422, 'invalid', 'سياسة التوزيع مطلوبة', 'assignment_policy')
    }
    if ((method === 'POST' || method === 'PATCH') && 'assignment_policy' in body) {
      if (body.assignment_policy !== null && !ASSIGNMENT_POLICIES.includes(body.assignment_policy)) {
        return fail(422, 'invalid', 'سياسة التوزيع غير معروفة', 'assignment_policy')
      }
    }
    return crud('teams', method, id, body, (input, current) => ({
      id: current?.id ?? state.ids.team++, name: input.name ?? current.name,
      members: (input.member_ids ?? current?.members.map(member => member.id) ?? []).map(member => ({ id: member, name: nameOf(member) })),
      assignment_policy: 'assignment_policy' in input ? input.assignment_policy : (current?.assignment_policy ?? null),
    }))
  }
  if (resource === '__mock' && parts[4] === 'flow-answer' && method === 'POST') return answerFlow(body)
  if (resource === 'flows' && id !== undefined) return flowRoute(method, id, parts[5], body, url)
  if (resource === 'templates' && id !== undefined) return templateRoute(method, id, body)
  if (resource === 'channels' && id !== undefined && parts[5] === 'crm-settings') {
    if (!state.channels.some(item => item.id === id)) return fail(404, 'not_found', 'not found')
    state.opportunityModes ??= {}
    if (method === 'PATCH') {
      if (!['manual', 'auto_first_message'].includes(body.opportunity_mode)) return fail(422, 'invalid', 'الوضع غير صالح', 'opportunity_mode')
      state.opportunityModes[id] = body.opportunity_mode
    }
    return ok({ channel_id: id, opportunity_mode: state.opportunityModes[id] ?? 'manual' })
  }
  if (resource === 'channels' && id !== undefined && parts[5] === 'events' && method === 'GET') {
    const wanted = url.searchParams.get('state') ?? 'failed'
    const items = state.events
      .filter(event => event.channel_id === id && event.state === wanted)
      .map(({ id: eventId, state: eventState, attempts, error, created_at }) => ({ id: eventId, state: eventState, attempts, error, created_at }))
    return ok(list(items))
  }
  if (resource === 'events' && id !== undefined && parts[5] === 'retry' && method === 'POST') {
    const event = state.events.find(candidate => candidate.id === id)
    if (!event) return fail(404, 'not_found', 'not found')
    if (event.state !== 'failed') return fail(422, 'invalid', 'only a failed delivery can be retried')
    Object.assign(event, { state: 'pending', attempts: 0, error: null })
    return ok({ id: event.id, state: event.state, attempts: event.attempts, error: event.error, created_at: event.created_at })
  }
  if (resource === 'reports') return reportsRoute(mockContext(), method, parts, url)
  // The minimal channel reference a templates, forms or automation manager may work on (no admin-only fields).
  if (resource === 'channels' && parts[4] === 'work' && method === 'GET') {
    return ok(list(state.channels.map(c => ({ id: c.id, company_id: c.company_id, name: c.name, kind: c.kind, team: c.team, ...twilioRef(c) }))))
  }
  if (resource === 'channels') return channelRoute(method, parts, body, url)
  return undefined
}

/** What the sibling mock modules need from this one. */
function mockContext() {
  return { state, ok, fail, iso, ME, AGENTS, page }
}

/** Test hook: back to the seed data, so specs start from a known inbox. */
export function resetInboxPreview() {
  state = freshState()
  clearCrmLinkedConversations()
}
