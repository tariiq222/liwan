import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { delay, http, HttpResponse } from 'msw'
import { ref } from 'vue'
import IntegrationSiteValueField from '../../app/components/settings/IntegrationSiteValueField.vue'
import { storyContext } from '../support/context'
import { siteHandlers } from './siteHandlers'

const options = (answer: () => Promise<Response> | Response) => ({ msw: { handlers: { integrations: [http.get('/api/v1/integrations/site-components/:key/options/:path', answer), ...siteHandlers] } } })

const meta = {
  title: 'Settings/IntegrationSiteValueField', component: IntegrationSiteValueField,
  parameters: { layout: 'padded', a11y: { test: 'error' }, ...storyContext('apps/web/app/components/settings/IntegrationSiteComponentFields.vue:41', 'حقل واحد من حقول خدمة الموقع حسب نوعه.'), msw: { handlers: { integrations: siteHandlers } } },
  args: { componentKey: 'crm.lead_form', path: 'crm_form_ids.intake_id', field: { name: 'intake_id', type: 'relation', label: 'نموذج الاستقبال', required: true }, modelValue: 4 },
  render: args => ({ components: { IntegrationSiteValueField }, setup: () => ({ args, value: ref(args.modelValue) }), template: '<div class="max-w-sm"><IntegrationSiteValueField v-bind="args" v-model="value" /></div>' }),
} satisfies Meta<typeof IntegrationSiteValueField>
export default meta
type Story = StoryObj<typeof meta>

export const Relation: Story = { name: 'اختيار سجل' }
export const Relations: Story = { name: 'عدة سجلات', args: { field: { name: 'intake_ids', type: 'relations', label: 'النماذج', required: false }, modelValue: [4] } }
export const Toggle: Story = { name: 'تشغيل', args: { field: { name: 'published', type: 'boolean', label: 'منشور', required: false }, modelValue: true } }
export const TextInput: Story = { name: 'نص', args: { field: { name: 'name', type: 'text', label: 'اسم النموذج', required: true }, modelValue: 'default' } }
export const WithRule: Story = { name: 'نص له قاعدة', args: { path: 'crm_form_ids.name', field: { name: 'name', type: 'text', label: 'اسم النموذج', required: true }, modelValue: 'contact' } }
export const Loading: Story = { name: 'تحميل الخيارات', args: { modelValue: null }, parameters: options(async () => { await delay('infinite'); return HttpResponse.json({}) }) }
export const OptionsFailed: Story = { name: 'تعذر تحميل الخيارات', args: { known: [{ id: 4, name: 'نموذج الموقع الرئيسي' }] }, parameters: options(() => HttpResponse.json({ code: 'server_error', message: 'تعذر التحميل' }, { status: 500 })) }
