import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import IntegrationKeysCard from '../../app/components/settings/IntegrationKeysCard.vue'
import { storyContext } from '../support/context'
import { keys } from './integrationFixtures'

const serve = (body: unknown, status = 200) => ({ msw: { handlers: { integrations: [http.get('/api/v1/integrations/keys', () => HttpResponse.json(body, { status }))] } } })

const meta = {
  title: 'Settings/IntegrationKeysCard', component: IntegrationKeysCard,
  parameters: { layout: 'padded', a11y: { test: 'error' }, ...storyContext('apps/web/app/pages/settings/integrations.vue:44', 'بطاقة مفاتيح التكامل: الاسم والنوع والبادئة المقنّعة والنطاقات والسجل المربوط والمصادر وحد الطلبات وآخر استخدام.') },
  render: () => ({ components: { IntegrationKeysCard }, template: '<div class="max-w-2xl"><IntegrationKeysCard /></div>' }),
} satisfies Meta<typeof IntegrationKeysCard>
export default meta
type Story = StoryObj<typeof meta>

export const Keys: Story = { name: 'مفاتيح', parameters: serve(keys) }
export const Empty: Story = { name: 'فارغة', parameters: serve({ items: [], total: 0 }) }
export const Failed: Story = { name: 'تعذر التحميل', parameters: serve({ code: 'server_error', message: 'تعذر التحميل' }, 500) }
