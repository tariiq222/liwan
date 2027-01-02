import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import IntegrationKeyDetails from '../../app/components/settings/IntegrationKeyDetails.vue'
import { storyContext } from '../support/context'
import { KEY_VALUE, secretKey } from './integrationFixtures'

const base = '/api/v1/integrations/keys/1'
const handlers = () => ({
  msw: { handlers: { integrations: [
    http.patch(base, () => HttpResponse.json(secretKey)),
    http.post(`${base}/rotate`, () => HttpResponse.json({ key: secretKey, value: KEY_VALUE })),
    http.delete(base, () => new HttpResponse(null, { status: 204 })),
  ] } },
})

const meta = {
  title: 'Settings/IntegrationKeyDetails', component: IntegrationKeyDetails,
  parameters: { layout: 'padded', a11y: { test: 'error' }, ...storyContext('apps/web/app/pages/settings/integrations/keys/[id].vue:38', 'صفحة المفتاح: الحالة وإجراءاتها (إيقاف، تدوير، حذف)، ما يستطيع فعله، وتعديل الاسم وحد الطلبات.') },
  args: { keyRecord: secretKey, canManage: true },
  render: args => ({ components: { IntegrationKeyDetails }, setup: () => ({ args }), template: '<div class="max-w-2xl"><IntegrationKeyDetails v-bind="args" /></div>' }),
} satisfies Meta<typeof IntegrationKeyDetails>
export default meta
type Story = StoryObj<typeof meta>

export const Secret: Story = { name: 'مفتاح سري', parameters: handlers() }
export const SwitchedOff: Story = { name: 'موقوف', args: { keyRecord: { ...secretKey, active: false } }, parameters: handlers() }
export const ReadOnly: Story = { name: 'عرض فقط', args: { canManage: false }, parameters: handlers() }
