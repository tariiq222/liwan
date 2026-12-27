import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import {
  MeSchema,
  MessageTemplateSchema,
  MessageTemplateTestResultSchema,
  type MessageTemplate,
  type MessageTemplatePatch,
  type MessageTemplateTest,
  type MessageTemplateValues,
  type MessageTemplateVariable,
} from '@liwan/contracts'
import SharedSettingsPage from '@liwan/ui/app/components/shared/layout/SettingsPage.vue'
import MessageTemplateEditor from '../../app/components/settings/MessageTemplateEditor.vue'
import { computeSmsMetrics, renderTemplatePreview } from '../../app/composables/settings/useMessageTemplates'
import { me } from '../fixtures/pmo'
import { storyContext } from '../support/context'

const VARIABLES: MessageTemplateVariable[] = [
  { key: 'customer_name', label_ar: 'اسم العميل', label_en: 'Customer name', sample_ar: 'شركة النخيل للتجارة', sample_en: 'Al-Nakheel Trading' },
  { key: 'invoice_ref', label_ar: 'رقم الفاتورة', label_en: 'Invoice number', sample_ar: 'INV-2026-0042', sample_en: 'INV-2026-0042' },
  { key: 'amount', label_ar: 'المبلغ المستحق', label_en: 'Amount due', sample_ar: '4,500 ر.س', sample_en: 'SAR 4,500' },
  { key: 'due_date', label_ar: 'تاريخ الاستحقاق', label_en: 'Due date', sample_ar: '2026-12-31', sample_en: '2026-12-31' },
]

const DEFAULT_VALUES: MessageTemplateValues = {
  subject_ar: 'تذكير سداد الفاتورة {{invoice_ref}}',
  subject_en: 'Payment reminder for invoice {{invoice_ref}}',
  body_ar: 'مرحبًا {{customer_name}}،\n\nنذكّركم باستحقاق الفاتورة {{invoice_ref}} بمبلغ {{amount}} في تاريخ {{due_date}}.',
  body_en: 'Hello {{customer_name}},\n\nThis is a reminder that invoice {{invoice_ref}} for {{amount}} is due on {{due_date}}.',
  sms_ar: 'تذكير: الفاتورة {{invoice_ref}} بمبلغ {{amount}} مستحقة في {{due_date}}.',
  sms_en: 'Reminder: invoice {{invoice_ref}} for {{amount}} is due on {{due_date}}.',
  whatsapp_template_sid: null,
}

const CUSTOMIZED_VALUES: MessageTemplateValues = {
  subject_ar: 'إشعار ودّي بسداد الفاتورة {{invoice_ref}}',
  subject_en: 'Friendly reminder: invoice {{invoice_ref}}',
  body_ar: 'السادة {{customer_name}}،\n\nنرجو التكرم بسداد الفاتورة رقم {{invoice_ref}} بقيمة {{amount}} قبل {{due_date}}.\n\nشكرًا لتعاونكم.',
  body_en: 'Dear {{customer_name}},\n\nPlease settle invoice {{invoice_ref}} for {{amount}} before {{due_date}}.\n\nThank you for your partnership.',
  sms_ar: 'السادة {{customer_name}}، نرجو سداد الفاتورة {{invoice_ref}} بمبلغ {{amount}} قبل {{due_date}} لتفادي التأخير.',
  sms_en: 'Dear {{customer_name}}, please settle invoice {{invoice_ref}} ({{amount}}) by {{due_date}}.',
  whatsapp_template_sid: null,
}

function makeTemplate(
  values: MessageTemplateValues,
  overrides: Partial<Pick<MessageTemplate, 'channels' | 'auto_channels' | 'is_customized' | 'revision' | 'updated_at'>> = {},
): MessageTemplate {
  const preview = {
    subject_ar: renderTemplatePreview(values.subject_ar, VARIABLES, 'ar'),
    subject_en: renderTemplatePreview(values.subject_en, VARIABLES, 'en'),
    body_ar: renderTemplatePreview(values.body_ar, VARIABLES, 'ar'),
    body_en: renderTemplatePreview(values.body_en, VARIABLES, 'en'),
    sms_ar: renderTemplatePreview(values.sms_ar, VARIABLES, 'ar'),
    sms_en: renderTemplatePreview(values.sms_en, VARIABLES, 'en'),
  }
  return MessageTemplateSchema.parse({
    key: 'finance.payment_reminder',
    app: 'finance',
    owner: 'liwan_finance',
    channels: overrides.channels ?? ['email', 'sms'],
    auto_channels: overrides.auto_channels ?? ['email'],
    title_ar: 'تذكير سداد فاتورة',
    title_en: 'Invoice payment reminder',
    description_ar: 'يُرسل للعميل قبل وبعد تاريخ استحقاق الفاتورة.',
    description_en: 'Sent to the customer before and after an invoice due date.',
    is_customized: overrides.is_customized ?? false,
    revision: overrides.revision ?? 0,
    updated_at: overrides.updated_at ?? null,
    variables: VARIABLES,
    values,
    defaults: DEFAULT_VALUES,
    preview,
    sms_metrics: {
      ar: computeSmsMetrics(preview.sms_ar),
      en: computeSmsMetrics(preview.sms_en),
    },
  })
}

const DEFAULT_TEMPLATE = makeTemplate(DEFAULT_VALUES)
const CUSTOMIZED_TEMPLATE = makeTemplate(CUSTOMIZED_VALUES, {
  is_customized: true,
  revision: 3,
  updated_at: '2026-12-25T10:00:00Z',
})
const SMS_FIRST_TEMPLATE = makeTemplate(CUSTOMIZED_VALUES, {
  channels: ['sms', 'email'],
  auto_channels: ['email'],
  is_customized: true,
  revision: 2,
  updated_at: '2026-12-25T09:15:00Z',
})
const REFRESHED_TEMPLATE = makeTemplate(
  {
    ...CUSTOMIZED_VALUES,
    subject_ar: 'تذكير محدّث من جلسة أخرى {{invoice_ref}}',
  },
  {
    is_customized: true,
    revision: 4,
    updated_at: '2026-12-25T11:00:00Z',
  },
)

const TEMPLATE_ENDPOINT = '/api/v1/settings/message-templates/finance.payment_reminder'
const editorMe = MeSchema.parse({
  ...me,
  capabilities: ['mail.templates.manage'],
  home_capabilities: ['mail.templates.manage'],
})

function transport(initial: MessageTemplate, mode: 'ok' | 'conflict' | 'error' = 'ok') {
  let current = initial
  return {
    msw: {
      handlers: {
        messageTemplates: [
          http.get('/api/v1/me', () => HttpResponse.json(editorMe)),
          http.patch(TEMPLATE_ENDPOINT, async ({ request }) => {
            if (mode === 'conflict') {
              return HttpResponse.json(
                { code: 'conflict', message: 'تغيّر هذا القالب في جلسة أخرى. حدّث الصفحة قبل الحفظ.' },
                { status: 409 },
              )
            }
            if (mode === 'error') {
              return HttpResponse.json(
                { code: 'server_error', message: 'تعذّر حفظ القالب حاليًا.' },
                { status: 500 },
              )
            }
            const body = await request.json() as MessageTemplatePatch
            const nextValues: MessageTemplateValues = {
              ...current.values,
              ...(body.subject_ar !== undefined ? { subject_ar: body.subject_ar } : {}),
              ...(body.subject_en !== undefined ? { subject_en: body.subject_en } : {}),
              ...(body.body_ar !== undefined ? { body_ar: body.body_ar } : {}),
              ...(body.body_en !== undefined ? { body_en: body.body_en } : {}),
              ...(body.sms_ar !== undefined ? { sms_ar: body.sms_ar } : {}),
              ...(body.sms_en !== undefined ? { sms_en: body.sms_en } : {}),
            }
            const isCustomized = JSON.stringify(nextValues) !== JSON.stringify(DEFAULT_VALUES)
            current = makeTemplate(nextValues, {
              channels: current.channels,
              auto_channels: current.auto_channels,
              is_customized: isCustomized,
              revision: current.revision + 1,
              updated_at: '2026-12-25T12:00:00Z',
            })
            return HttpResponse.json(current)
          }),
          http.post(`${TEMPLATE_ENDPOINT}/reset`, () => {
            if (mode === 'conflict') {
              return HttpResponse.json(
                { code: 'conflict', message: 'تغيّر هذا القالب في جلسة أخرى.' },
                { status: 409 },
              )
            }
            if (mode === 'error') {
              return HttpResponse.json(
                { code: 'server_error', message: 'تعذّر استعادة القالب.' },
                { status: 500 },
              )
            }
            current = makeTemplate(DEFAULT_VALUES, {
              channels: current.channels,
              auto_channels: current.auto_channels,
              is_customized: false,
              revision: 0,
              updated_at: null,
            })
            return HttpResponse.json(current)
          }),
          http.post(`${TEMPLATE_ENDPOINT}/test`, async ({ request }) => {
            const body = await request.json() as MessageTemplateTest
            if (body.channel === 'email') {
              return HttpResponse.json(MessageTemplateTestResultSchema.parse({
                channel: 'email',
                mail_id: 901,
                state: 'outgoing',
              }))
            }
            const lang = body.lang ?? 'ar'
            const rawSms = (lang === 'en' ? body.draft?.sms_en : body.draft?.sms_ar)
              ?? (lang === 'en' ? current.values.sms_en : current.values.sms_ar)
            const rendered = renderTemplatePreview(rawSms, VARIABLES, lang)
            return HttpResponse.json(MessageTemplateTestResultSchema.parse({
              channel: 'sms',
              message_id: 902,
              state: 'queued',
              segments: computeSmsMetrics(rendered).segments,
            }))
          }),
        ],
      },
    },
  }
}

const meta = {
  title: 'Settings/MessageTemplateEditor',
  component: MessageTemplateEditor,
  parameters: {
    layout: 'fullscreen',
    a11y: { test: 'error' },
    ...storyContext('apps/web/app/pages/settings/messaging/templates/[key].vue:53', 'محرّر قالب الرسالة الحيّ في إعدادات الرسائل والتواصل: تبديل القناة واللغة ورقائق المتغيّرات والعدّاد الحيّ لرسائل SMS والمعاينة النصية الآمنة وحفظ/تراجع/تعارض 409 والإرسال التجريبي والاستعادة المضمّنة للافتراضي.'),
    ...transport(DEFAULT_TEMPLATE, 'ok'),
  },
  args: {
    template: DEFAULT_TEMPLATE,
    canEdit: true,
    reloadTemplate: async () => DEFAULT_TEMPLATE,
  },
  render: args => ({
    components: { MessageTemplateEditor, SharedSettingsPage },
    setup: () => ({ args }),
    template: '<div class="p-4 md:p-6"><main class="liwan-shell-main"><SharedSettingsPage><MessageTemplateEditor v-bind="args" /></SharedSettingsPage></main></div>',
  }),
} satisfies Meta<typeof MessageTemplateEditor>

export default meta
type Story = StoryObj<typeof meta>

export const DefaultEmail: Story = {
  name: 'بريد إلكتروني افتراضي',
}

export const Customized: Story = {
  name: 'قالب مخصّص',
  args: {
    template: CUSTOMIZED_TEMPLATE,
    reloadTemplate: async () => CUSTOMIZED_TEMPLATE,
  },
  parameters: transport(CUSTOMIZED_TEMPLATE, 'ok'),
}

export const SmsView: Story = {
  name: 'عرض الرسالة النصية (SMS)',
  args: {
    template: SMS_FIRST_TEMPLATE,
    reloadTemplate: async () => SMS_FIRST_TEMPLATE,
  },
  parameters: transport(SMS_FIRST_TEMPLATE, 'ok'),
}

export const ReadOnly: Story = {
  name: 'للقراءة فقط',
  args: {
    template: CUSTOMIZED_TEMPLATE,
    canEdit: false,
    reloadTemplate: async () => CUSTOMIZED_TEMPLATE,
  },
  parameters: transport(CUSTOMIZED_TEMPLATE, 'ok'),
}

export const Conflict409: Story = {
  name: 'تعارض 409 عند الحفظ',
  args: {
    template: CUSTOMIZED_TEMPLATE,
    reloadTemplate: async () => REFRESHED_TEMPLATE,
  },
  parameters: transport(CUSTOMIZED_TEMPLATE, 'conflict'),
}

export const SaveError: Story = {
  name: 'خطأ عند الحفظ',
  args: {
    template: CUSTOMIZED_TEMPLATE,
    reloadTemplate: async () => CUSTOMIZED_TEMPLATE,
  },
  parameters: transport(CUSTOMIZED_TEMPLATE, 'error'),
}
