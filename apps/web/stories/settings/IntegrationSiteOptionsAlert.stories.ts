import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import IntegrationSiteOptionsAlert from '../../app/components/settings/IntegrationSiteOptionsAlert.vue'
import { storyContext } from '../support/context'
import { siteHandlers } from './siteHandlers'

const refused = http.get('/api/v1/integrations/site-components/:key/options/:path', () => HttpResponse.json({ code: 'server_error', message: 'تعذر التحميل' }, { status: 500 }))

const meta = {
  title: 'Settings/IntegrationSiteOptionsAlert', component: IntegrationSiteOptionsAlert,
  parameters: { layout: 'padded', a11y: { test: 'error' }, ...storyContext('apps/web/app/components/settings/IntegrationSiteComponentFields.vue:49', 'تنبيه واحد لكل حقل لم تُحمّل خياراته، مع إعادة المحاولة. لا يظهر شيء ما دامت الخيارات محمّلة.') },
  args: { componentKey: 'crm.lead_form', path: 'crm_form_ids.intake_id', name: 'قناة الاستقبال' },
  render: args => ({ components: { IntegrationSiteOptionsAlert }, setup: () => ({ args }), template: '<div class="max-w-xl"><IntegrationSiteOptionsAlert v-bind="args" /></div>' }),
} satisfies Meta<typeof IntegrationSiteOptionsAlert>
export default meta
type Story = StoryObj<typeof meta>

export const Failed: Story = { name: 'تعذر التحميل', parameters: { msw: { handlers: { integrations: [refused, ...siteHandlers] } } } }
export const Loaded: Story = { name: 'محمّلة: لا تنبيه', parameters: { msw: { handlers: { integrations: siteHandlers } } } }
