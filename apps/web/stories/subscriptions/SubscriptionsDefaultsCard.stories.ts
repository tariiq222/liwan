import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import SubscriptionsDefaultsCard from '../../app/components/subscriptions/settings/SubscriptionsDefaultsCard.vue'
import { storyContext } from '../support/context'
import { subscriptionsMeWith, subscriptionsSettings } from './subscriptionsFixtures'

const manage = http.get('/api/v1/me', () => HttpResponse.json(subscriptionsMeWith(['subscriptions.settings.manage'])))
const save = http.put('/api/v1/subscriptions/settings', async ({ request }) => HttpResponse.json({ ...subscriptionsSettings, ...await request.json() as object, revision: 4 }))
const refused = (field: string) => http.put('/api/v1/subscriptions/settings', () => HttpResponse.json({ code: 'invalid', message: 'bad', field }, { status: 422 }))
const conflict = http.put('/api/v1/subscriptions/settings', () => HttpResponse.json({ code: 'conflict', message: 'changed' }, { status: 409 }))

const meta = {
  title: 'Subscriptions/SubscriptionsDefaultsCard',
  component: SubscriptionsDefaultsCard,
  parameters: { layout: 'padded', ...storyContext('apps/web/app/pages/settings/apps/subscriptions/index.vue:65', 'القيم الابتدائية للاشتراك الجديد: الدورة وأيام التأسيس واشتراك قائم واحد لكل عميل.'), msw: { handlers: { api: [manage, save] } } },
  args: { settings: subscriptionsSettings, canEdit: true, reloadSettings: async () => ({ ...subscriptionsSettings, revision: 4 }) },
} satisfies Meta<typeof SubscriptionsDefaultsCard>
export default meta
type Story = StoryObj<typeof meta>

export const Editable: Story = { name: 'قابل للتعديل' }
export const ViewOnly: Story = { name: 'للعرض فقط', args: { canEdit: false, settings: { ...subscriptionsSettings, can_manage: false } } }
export const Yearly: Story = { name: 'دورة سنوية', args: { settings: { ...subscriptionsSettings, default_cycle: 'yearly', one_live_per_customer: false } } }
export const Refused: Story = { name: 'رفض الخادم', parameters: { msw: { handlers: { api: [manage, refused('default_founding_days')] } } } }
export const Conflict: Story = { name: 'تعارض مع تغيير آخر', parameters: { msw: { handlers: { api: [manage, conflict] } } } }
