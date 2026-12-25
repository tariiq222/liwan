import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import {
  MessageTemplateListSchema,
  MessageTemplateSchema,
  type MessageTemplate,
  type MessageTemplateValues,
  type MessageTemplateVariable,
} from '@liwan/contracts'
import MessageTemplatesListCard from '../../app/components/settings/MessageTemplatesListCard.vue'
import { computeSmsMetrics, renderTemplatePreview } from '../../app/composables/settings/useMessageTemplates'
import { storyContext } from '../support/context'

function buildTemplate(input: {
  key: string
  app: string
  owner: string
  channels: MessageTemplate['channels']
  auto_channels: MessageTemplate['auto_channels']
  title_ar: string
  title_en: string
  description_ar: string
  description_en: string
  is_customized: boolean
  revision: number
  updated_at: string | null
  variables: MessageTemplateVariable[]
  values: MessageTemplateValues
  defaults: MessageTemplateValues
}): MessageTemplate {
  const preview = {
    subject_ar: renderTemplatePreview(input.values.subject_ar, input.variables, 'ar'),
    subject_en: renderTemplatePreview(input.values.subject_en, input.variables, 'en'),
    body_ar: renderTemplatePreview(input.values.body_ar, input.variables, 'ar'),
    body_en: renderTemplatePreview(input.values.body_en, input.variables, 'en'),
    sms_ar: renderTemplatePreview(input.values.sms_ar, input.variables, 'ar'),
    sms_en: renderTemplatePreview(input.values.sms_en, input.variables, 'en'),
  }
  return MessageTemplateSchema.parse({
    ...input,
    preview,
    sms_metrics: {
      ar: computeSmsMetrics(preview.sms_ar),
      en: computeSmsMetrics(preview.sms_en),
    },
  })
}

const FINANCE_REMINDER = buildTemplate({
  key: 'finance.payment_reminder',
  app: 'finance',
  owner: 'liwan_finance',
  channels: ['email', 'sms'],
  auto_channels: ['email'],
  title_ar: 'تذكير سداد فاتورة',
  title_en: 'Invoice payment reminder',
  description_ar: 'يُرسل للعميل قبل وبعد تاريخ استحقاق الفاتورة.',
  description_en: 'Sent to the customer before and after an invoice due date.',
  is_customized: true,
  revision: 2,
  updated_at: '2026-12-24T10:30:00Z',
  variables: [
    { key: 'customer_name', label_ar: 'اسم العميل', label_en: 'Customer name', sample_ar: 'شركة النخيل للتجارة', sample_en: 'Al-Nakheel Trading' },
    { key: 'invoice_ref', label_ar: 'رقم الفاتورة', label_en: 'Invoice number', sample_ar: 'INV-2026-0042', sample_en: 'INV-2026-0042' },
    { key: 'amount', label_ar: 'المبلغ المستحق', label_en: 'Amount due', sample_ar: '4,500 ر.س', sample_en: 'SAR 4,500' },
  ],
  values: {
    subject_ar: 'تذكير مخصّص بسداد الفاتورة {{invoice_ref}}',
    subject_en: 'Custom reminder for invoice {{invoice_ref}}',
    body_ar: 'مرحبًا {{customer_name}}،\n\nنود تذكيركم بسداد الفاتورة {{invoice_ref}} بمبلغ {{amount}}.',
    body_en: 'Hello {{customer_name}},\n\nPlease settle invoice {{invoice_ref}} for {{amount}}.',
    sms_ar: 'تذكير بسداد الفاتورة {{invoice_ref}} بمبلغ {{amount}}.',
    sms_en: 'Reminder: invoice {{invoice_ref}} for {{amount}} is due.',
    whatsapp_template_sid: null,
  },
  defaults: {
    subject_ar: 'تذكير سداد الفاتورة {{invoice_ref}}',
    subject_en: 'Invoice payment reminder {{invoice_ref}}',
    body_ar: 'مرحبًا {{customer_name}}، الفاتورة {{invoice_ref}} مستحقة بمبلغ {{amount}}.',
    body_en: 'Hello {{customer_name}}, invoice {{invoice_ref}} is due for {{amount}}.',
    sms_ar: 'فاتورة {{invoice_ref}} بمبلغ {{amount}}.',
    sms_en: 'Invoice {{invoice_ref}} for {{amount}}.',
    whatsapp_template_sid: null,
  },
})

const SUBSCRIPTION_OVERDUE = buildTemplate({
  key: 'subscriptions.payment_overdue',
  app: 'subscriptions',
  owner: 'liwan_subscriptions',
  channels: ['email', 'sms'],
  auto_channels: ['email', 'sms'],
  title_ar: 'تنبيه تأخر سداد الاشتراك',
  title_en: 'Subscription payment overdue',
  description_ar: 'يُرسل عند تجاوز تاريخ استحقاق دفعة الاشتراك.',
  description_en: 'Sent when a subscription renewal payment becomes overdue.',
  is_customized: false,
  revision: 0,
  updated_at: null,
  variables: [
    { key: 'customer_name', label_ar: 'اسم العميل', label_en: 'Customer name', sample_ar: 'مؤسسة الواحة', sample_en: 'Al-Waha Est.' },
    { key: 'plan_name', label_ar: 'اسم الباقة', label_en: 'Plan name', sample_ar: 'الباقة الاحترافية', sample_en: 'Pro Plan' },
  ],
  values: {
    subject_ar: 'تأخر سداد اشتراك {{plan_name}}',
    subject_en: 'Overdue payment for {{plan_name}}',
    body_ar: 'مرحبًا {{customer_name}}، نأمل سداد دفعة {{plan_name}} لتفادي تعليق الخدمة.',
    body_en: 'Hello {{customer_name}}, please settle your {{plan_name}} invoice to avoid suspension.',
    sms_ar: 'تأخر سداد اشتراك {{plan_name}} للعميل {{customer_name}}.',
    sms_en: 'Overdue payment for {{plan_name}} ({{customer_name}}).',
    whatsapp_template_sid: null,
  },
  defaults: {
    subject_ar: 'تأخر سداد اشتراك {{plan_name}}',
    subject_en: 'Overdue payment for {{plan_name}}',
    body_ar: 'مرحبًا {{customer_name}}، نأمل سداد دفعة {{plan_name}} لتفادي تعليق الخدمة.',
    body_en: 'Hello {{customer_name}}, please settle your {{plan_name}} invoice to avoid suspension.',
    sms_ar: 'تأخر سداد اشتراك {{plan_name}} للعميل {{customer_name}}.',
    sms_en: 'Overdue payment for {{plan_name}} ({{customer_name}}).',
    whatsapp_template_sid: null,
  },
})

const SALES_QUOTATION = buildTemplate({
  key: 'sales.quotation',
  app: 'sales',
  owner: 'liwan_sales',
  channels: ['email', 'sms'],
  auto_channels: ['email'],
  title_ar: 'إرسال عرض السعر',
  title_en: 'Send quotation',
  description_ar: 'يُرسل للعميل عند مشاركة عرض سعر جديد.',
  description_en: 'Sent to the customer when sharing a new quotation.',
  is_customized: false,
  revision: 0,
  updated_at: null,
  variables: [
    { key: 'customer_name', label_ar: 'اسم العميل', label_en: 'Customer name', sample_ar: 'شركة المدار', sample_en: 'Al-Madar Co.' },
    { key: 'quote_ref', label_ar: 'رقم عرض السعر', label_en: 'Quotation number', sample_ar: 'S00048', sample_en: 'S00048' },
  ],
  values: {
    subject_ar: 'عرض السعر {{quote_ref}}',
    subject_en: 'Quotation {{quote_ref}}',
    body_ar: 'مرحبًا {{customer_name}}، مرفق لكم عرض السعر رقم {{quote_ref}}.',
    body_en: 'Hello {{customer_name}}, please review quotation {{quote_ref}}.',
    sms_ar: 'عرض السعر {{quote_ref}} جاهز للمراجعة.',
    sms_en: 'Quotation {{quote_ref}} is ready for review.',
    whatsapp_template_sid: null,
  },
  defaults: {
    subject_ar: 'عرض السعر {{quote_ref}}',
    subject_en: 'Quotation {{quote_ref}}',
    body_ar: 'مرحبًا {{customer_name}}، مرفق لكم عرض السعر رقم {{quote_ref}}.',
    body_en: 'Hello {{customer_name}}, please review quotation {{quote_ref}}.',
    sms_ar: 'عرض السعر {{quote_ref}} جاهز للمراجعة.',
    sms_en: 'Quotation {{quote_ref}} is ready for review.',
    whatsapp_template_sid: null,
  },
})

const serveList = (items: MessageTemplate[]) => {
  const payload = MessageTemplateListSchema.parse({ items, total: items.length })
  return {
    parameters: {
      msw: {
        handlers: {
          messageTemplates: [
            http.get('/api/v1/settings/message-templates', () => HttpResponse.json(payload)),
          ],
        },
      },
    },
  }
}

const meta = {
  title: 'Settings/MessageTemplatesListCard',
  component: MessageTemplatesListCard,
  parameters: {
    layout: 'padded',
    a11y: { test: 'error' },
    ...storyContext('apps/web/app/pages/settings/messaging/index.vue:197', 'بطاقة قائمة قوالب الرسائل في إعدادات الرسائل والتواصل: تصفية القوالب حسب التطبيق، وشارة التخصيص أو الافتراضي لكل قالب، وحالات التطبيق الواحد والفراغ وتعذّر التحميل.'),
  },
} satisfies Meta<typeof MessageTemplatesListCard>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {
  name: 'قوالب متعددة التطبيقات',
  ...serveList([FINANCE_REMINDER, SUBSCRIPTION_OVERDUE, SALES_QUOTATION]),
}

export const FilteredSingleApp: Story = {
  name: 'تطبيق واحد',
  ...serveList([FINANCE_REMINDER]),
}

export const Empty: Story = {
  name: 'فارغة',
  ...serveList([]),
}

export const ErrorState: Story = {
  name: 'تعذّر التحميل',
  parameters: {
    msw: {
      handlers: {
        messageTemplates: [
          http.get('/api/v1/settings/message-templates', () =>
            HttpResponse.json({ code: 'server_error', message: 'تعذّر تحميل قوالب الرسائل.' }, { status: 500 })),
        ],
      },
    },
  },
}
