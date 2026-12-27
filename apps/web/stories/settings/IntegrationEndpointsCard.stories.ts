import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import IntegrationEndpointsCard from '../../app/components/settings/IntegrationEndpointsCard.vue'
import { storyContext } from '../support/context'
import { endpoints } from './integrationFixtures'

const serve = (body: unknown, status = 200) => ({ msw: { handlers: { integrations: [http.get('/api/v1/integrations/endpoints', () => HttpResponse.json(body, { status }))] } } })

const meta = {
  title: 'Settings/IntegrationEndpointsCard', component: IntegrationEndpointsCard,
  parameters: { layout: 'padded', a11y: { test: 'error' }, ...storyContext('apps/web/app/pages/settings/integrations.vue:90', 'بطاقة نقاط استقبال الأحداث: الاسم والعنوان والأحداث المشترك بها وحالة النقطة وعدد المحاولات الفاشلة المتتالية وآخر تسليم ناجح.') },
  render: () => ({ components: { IntegrationEndpointsCard }, template: '<div class="max-w-2xl"><IntegrationEndpointsCard /></div>' }),
} satisfies Meta<typeof IntegrationEndpointsCard>
export default meta
type Story = StoryObj<typeof meta>

export const Endpoints: Story = { name: 'نقاط', parameters: serve(endpoints) }
export const Empty: Story = { name: 'فارغة', parameters: serve({ items: [], total: 0 }) }
export const Failed: Story = { name: 'تعذر التحميل', parameters: serve({ code: 'server_error', message: 'تعذر التحميل' }, 500) }
