import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import IntegrationEndpointForm from '../../app/components/settings/IntegrationEndpointForm.vue'
import { storyContext } from '../support/context'
import { ENDPOINT_SECRET, activeEndpoint, eventTypes } from './integrationFixtures'

const serve = (status: number, body: unknown) => ({
  msw: { handlers: { integrations: [http.post('/api/v1/integrations/endpoints', () => HttpResponse.json(body, { status }))] } },
})

const meta = {
  title: 'Settings/IntegrationEndpointForm', component: IntegrationEndpointForm,
  parameters: { layout: 'padded', a11y: { test: 'error' }, ...storyContext('apps/web/app/pages/settings/integrations/endpoints/new.vue:19', 'نموذج لوحة نقطة استقبال جديدة: الاسم وعنوان https والأحداث المجمّعة حسب التطبيق، ثم إظهار السر مرة واحدة، وخطأ العنوان من الخادم يظهر بجانب حقله.') },
  args: { eventTypes: eventTypes.items, backTo: '/settings/integrations' },
  render: args => ({ components: { IntegrationEndpointForm }, setup: () => ({ args }), template: '<div class="max-w-xl"><IntegrationEndpointForm v-bind="args" /></div>' }),
} satisfies Meta<typeof IntegrationEndpointForm>
export default meta
type Story = StoryObj<typeof meta>

export const Empty: Story = { name: 'فارغ', parameters: serve(201, { endpoint: activeEndpoint, secret: ENDPOINT_SECRET }) }
export const NoEventTypes: Story = { name: 'لا أحداث بعد', args: { eventTypes: [] }, parameters: serve(201, { endpoint: activeEndpoint, secret: ENDPOINT_SECRET }) }
export const AddressRefused: Story = { name: 'رفض الخادم العنوان', parameters: serve(422, { code: 'invalid', message: 'العنوان يشير إلى شبكة داخلية.', field: 'url' }) }
