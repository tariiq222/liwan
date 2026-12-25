import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import SubscriptionsLifecycleCard from '../../app/components/subscriptions/settings/SubscriptionsLifecycleCard.vue'
import { storyContext } from '../support/context'
import { subscriptionsMeWith, subscriptionsSettings } from './subscriptionsFixtures'

const manage = http.get('/api/v1/me', () => HttpResponse.json(subscriptionsMeWith(['subscriptions.settings.manage'])))
const save = http.put('/api/v1/subscriptions/settings', async ({ request }) => HttpResponse.json({ ...subscriptionsSettings, ...await request.json() as object, revision: 4 }))
const refused = (field: string) => http.put('/api/v1/subscriptions/settings', () => HttpResponse.json({ code: 'invalid', message: 'bad', field }, { status: 422 }))
const conflict = http.put('/api/v1/subscriptions/settings', () => HttpResponse.json({ code: 'conflict', message: 'changed' }, { status: 409 }))

const meta = {
  title: 'Subscriptions/SubscriptionsLifecycleCard',
  component: SubscriptionsLifecycleCard,
  parameters: { layout: 'padded', ...storyContext('apps/web/app/pages/settings/apps/subscriptions/index.vue:66', 'مهلة السداد وأيام الإيقاف قبل أن ينتهي الاشتراك الموقوف.'), msw: { handlers: { api: [manage, save] } } },
  args: { settings: subscriptionsSettings, canEdit: true, reloadSettings: async () => ({ ...subscriptionsSettings, revision: 4 }) },
} satisfies Meta<typeof SubscriptionsLifecycleCard>
export default meta
type Story = StoryObj<typeof meta>

export const Editable: Story = { name: 'قابل للتعديل' }
export const ViewOnly: Story = { name: 'للعرض فقط', args: { canEdit: false, settings: { ...subscriptionsSettings, can_manage: false } } }
export const Refused: Story = { name: 'رفض الخادم', parameters: { msw: { handlers: { api: [manage, refused('grace_days')] } } } }
export const Conflict: Story = { name: 'تعارض مع تغيير آخر', parameters: { msw: { handlers: { api: [manage, conflict] } } } }
