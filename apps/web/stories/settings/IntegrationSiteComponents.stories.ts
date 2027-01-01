import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import IntegrationSiteComponents from '../../app/components/settings/IntegrationSiteComponents.vue'
import { storyContext } from '../support/context'
import { companySite, pausedSite, siteComponents } from './integrationFixtures'
import { siteHandlers } from './siteHandlers'

const serve = (...first: ReturnType<typeof http.get>[]) => ({ msw: { handlers: { integrations: [...first, ...siteHandlers] } } })
const definitions = (body: Record<string, unknown>, status = 200) => http.get('/api/v1/integrations/site-components', () => HttpResponse.json(body, { status }))

const meta = {
  title: 'Settings/IntegrationSiteComponents', component: IntegrationSiteComponents,
  parameters: { layout: 'padded', a11y: { test: 'error' }, ...storyContext('apps/web/app/components/settings/IntegrationSiteDetails.vue:214', 'خدمات الموقع: مفتاح تشغيل وحقول كل خدمة وحفظها.') },
  args: { site: companySite, canManage: true },
  render: args => ({ components: { IntegrationSiteComponents }, setup: () => ({ args }), template: '<div class="max-w-2xl"><IntegrationSiteComponents v-bind="args" /></div>' }),
} satisfies Meta<typeof IntegrationSiteComponents>
export default meta
type Story = StoryObj<typeof meta>

export const Enabled: Story = { name: 'خدمة مشغّلة', parameters: serve() }
export const Off: Story = { name: 'متوقفة', args: { site: pausedSite }, parameters: serve() }
export const Locked: Story = { name: 'بلا صلاحية التطبيق', parameters: serve(definitions({ ...siteComponents, items: siteComponents.items.map(item => ({ ...item, can_manage: false })) })) }
export const Empty: Story = { name: 'لا خدمات', parameters: serve(definitions({ items: [], total: 0 })) }
export const Failed: Story = { name: 'تعذر تحميل الخدمات', parameters: serve(definitions({ code: 'server_error', message: 'تعذر التحميل' }, 500)) }
