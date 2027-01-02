import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import IntegrationSitesCard from '../../app/components/settings/IntegrationSitesCard.vue'
import { storyContext } from '../support/context'
import { siteHandlers } from './siteHandlers'

const serve = (...first: ReturnType<typeof http.get>[]) => ({ msw: { handlers: { integrations: [...first, ...siteHandlers] } } })
const list = (body: unknown, status = 200) => http.get('/api/v1/integrations/sites', () => HttpResponse.json(body as Record<string, unknown>, { status }))

const meta = {
  title: 'Settings/IntegrationSitesCard', component: IntegrationSitesCard,
  parameters: { layout: 'padded', a11y: { test: 'error' }, ...storyContext('apps/web/app/pages/settings/integrations.vue:86', 'بطاقة المواقع المتصلة: الاسم والحالة وبادئة المفتاح وما يفعله الموقع وعناوينه.') },
  render: () => ({ components: { IntegrationSitesCard }, template: '<div class="max-w-2xl"><IntegrationSitesCard /></div>' }),
} satisfies Meta<typeof IntegrationSitesCard>
export default meta
type Story = StoryObj<typeof meta>

export const Sites: Story = { name: 'مواقع', parameters: serve() }
export const Empty: Story = { name: 'فارغة', parameters: serve(list({ items: [], total: 0 })) }
export const Failed: Story = { name: 'تعذر التحميل', parameters: serve(list({ code: 'server_error', message: 'تعذر التحميل' }, 500)) }
