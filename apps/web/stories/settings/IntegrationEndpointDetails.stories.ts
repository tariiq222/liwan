import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import IntegrationEndpointDetails from '../../app/components/settings/IntegrationEndpointDetails.vue'
import { storyContext } from '../support/context'
import { ENDPOINT_SECRET, activeEndpoint, disabledEndpoint, eventTypes, failingEndpoint } from './integrationFixtures'

const base = '/api/v1/integrations/endpoints/1'
const handlers = () => ({
  msw: { handlers: { integrations: [
    http.patch(base, () => HttpResponse.json(activeEndpoint)),
    http.post(`${base}/rotate`, () => HttpResponse.json({ endpoint: activeEndpoint, secret: ENDPOINT_SECRET })),
    http.delete(base, () => new HttpResponse(null, { status: 204 })),
  ] } },
})

const meta = {
  title: 'Settings/IntegrationEndpointDetails', component: IntegrationEndpointDetails,
  parameters: { layout: 'padded', a11y: { test: 'error' }, ...storyContext('apps/web/app/pages/settings/integrations/endpoints/[id].vue:43', 'صفحة نقطة الاستقبال: الحالة وسبب الإيقاف التلقائي وإجراءاتها (إيقاف، تشغيل، تدوير السر، حذف)، وتعديل الاسم والعنوان والأحداث.') },
  args: { endpoint: activeEndpoint, eventTypes: eventTypes.items, canManage: true },
  render: args => ({ components: { IntegrationEndpointDetails }, setup: () => ({ args }), template: '<div class="max-w-2xl"><IntegrationEndpointDetails v-bind="args" /></div>' }),
} satisfies Meta<typeof IntegrationEndpointDetails>
export default meta
type Story = StoryObj<typeof meta>

export const Active: Story = { name: 'تعمل', parameters: handlers() }
export const FailingSwitchedOff: Story = { name: 'أُوقفت لفشل التسليم', args: { endpoint: failingEndpoint }, parameters: handlers() }
export const SwitchedOff: Story = { name: 'موقوفة', args: { endpoint: disabledEndpoint }, parameters: handlers() }
export const ReadOnly: Story = { name: 'عرض فقط', args: { canManage: false }, parameters: handlers() }
