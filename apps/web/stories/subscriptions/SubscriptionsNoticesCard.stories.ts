import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import SubscriptionsNoticesCard from '../../app/components/subscriptions/settings/SubscriptionsNoticesCard.vue'
import { storyContext } from '../support/context'
import { subscriptionsMeWith, subscriptionsSettings } from './subscriptionsFixtures'

const manage = http.get('/api/v1/me', () => HttpResponse.json(subscriptionsMeWith(['subscriptions.settings.manage'])))
const save = http.put('/api/v1/subscriptions/settings', async ({ request }) => HttpResponse.json({ ...subscriptionsSettings, ...await request.json() as object, revision: 4 }))
const refused = (field: string) => http.put('/api/v1/subscriptions/settings', () => HttpResponse.json({ code: 'invalid', message: 'bad', field }, { status: 422 }))
const conflict = http.put('/api/v1/subscriptions/settings', () => HttpResponse.json({ code: 'conflict', message: 'changed' }, { status: 409 }))

const meta = {
  title: 'Subscriptions/SubscriptionsNoticesCard',
  component: SubscriptionsNoticesCard,
  parameters: { layout: 'padded', ...storyContext('apps/web/app/pages/settings/apps/subscriptions/index.vue:32', 'إشعارات العميل قبل نهاية فترة التأسيس وقبل نهاية الإيقاف.'), msw: { handlers: { api: [manage, save] } } },
  args: { settings: subscriptionsSettings, canEdit: true, reloadSettings: async () => ({ ...subscriptionsSettings, revision: 4 }) },
} satisfies Meta<typeof SubscriptionsNoticesCard>
export default meta
type Story = StoryObj<typeof meta>

export const Editable: Story = { name: 'قابل للتعديل' }
export const ViewOnly: Story = { name: 'للعرض فقط', args: { canEdit: false, settings: { ...subscriptionsSettings, can_manage: false } } }
export const Off: Story = { name: 'الإشعارات متوقفة', args: { settings: { ...subscriptionsSettings, customer_notices_enabled: false } } }
export const Refused: Story = { name: 'رفض الخادم', parameters: { msw: { handlers: { api: [manage, refused('founding_notice_days_first')] } } } }
