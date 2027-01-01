import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import IntegrationSiteForm from '../../app/components/settings/IntegrationSiteForm.vue'
import { storyContext } from '../support/context'
import { companySite, SITE_KEY_VALUE } from './integrationFixtures'
import { siteHandlers } from './siteHandlers'

const serve = (status: number, body: Record<string, unknown>) => ({
  msw: { handlers: { integrations: [http.post('/api/v1/integrations/sites', () => HttpResponse.json(body, { status })), ...siteHandlers] } },
})

const meta = {
  title: 'Settings/IntegrationSiteForm', component: IntegrationSiteForm,
  parameters: { layout: 'padded', a11y: { test: 'error' }, ...storyContext('apps/web/app/pages/settings/integrations/sites/new.vue:15', 'نموذج لوحة موقع جديد، ثم إظهار مفتاح الموقع مرة واحدة.') },
  args: { backTo: '/settings/integrations' },
  render: args => ({ components: { IntegrationSiteForm }, setup: () => ({ args }), template: '<div class="max-w-xl"><IntegrationSiteForm v-bind="args" /></div>' }),
} satisfies Meta<typeof IntegrationSiteForm>
export default meta
type Story = StoryObj<typeof meta>

export const Empty: Story = { name: 'فارغ', parameters: serve(201, { site: companySite, value: SITE_KEY_VALUE }) }
export const FieldRefused: Story = { name: 'رفض الخادم حقلًا', parameters: serve(422, { code: 'invalid', message: 'هذا الحساب لا يصلح للتحقق من الزوار.', field: 'human_check_connection_id' }) }
