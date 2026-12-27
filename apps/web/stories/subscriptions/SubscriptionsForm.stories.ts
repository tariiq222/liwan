import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import SubscriptionsForm from '../../app/components/subscriptions/SubscriptionsForm.vue'
import { storyContext } from '../support/context'
import { SUBSCRIPTIONS_ALL, customerPicks, foundingSubscription, subscriptionsMeWith, subscriptionsSettings } from './subscriptionsFixtures'

const session = (capabilities: string[]) => http.get('/api/v1/me', () => HttpResponse.json(subscriptionsMeWith([...capabilities, 'products.read', 'customers.read'])))
const picks = [
  http.get('/api/v1/customers/pick', () => HttpResponse.json({ items: customerPicks, total: customerPicks.length })),
  http.get('/api/v1/subscriptions/settings', () => HttpResponse.json(subscriptionsSettings)),
]
const handlers = (...extra: ReturnType<typeof http.get>[]) => ({ msw: { handlers: { api: [session(SUBSCRIPTIONS_ALL), ...picks, ...extra] } } })
const refuse = (status: number, body: object) => handlers(http.post('/api/v1/subscriptions', () => HttpResponse.json(body, { status })))

const meta = {
  title: 'Subscriptions/SubscriptionsForm',
  component: SubscriptionsForm,
  parameters: { layout: 'padded', ...storyContext('apps/web/app/pages/subscriptions/new.vue:20', 'نموذج الاشتراك الجديد: العميل والبائع والدورة وفترة التأسيس ومسؤول العميل والبنود.'), ...handlers(http.post('/api/v1/subscriptions', () => HttpResponse.json(foundingSubscription, { status: 201 }))) },
  args: { backTo: '/subscriptions' },
} satisfies Meta<typeof SubscriptionsForm>
export default meta
type Story = StoryObj<typeof meta>

export const New: Story = { name: 'اشتراك جديد' }
export const CustomerRefused: Story = { name: 'عميل غير صالح', parameters: refuse(422, { code: 'invalid', message: 'bad', field: 'customer_id' }) }
export const HasLiveSubscription: Story = { name: 'لعميل اشتراك قائم', parameters: refuse(409, { code: 'conflict', message: 'live', details: { reason: 'customer_has_live_subscription' } }) }
export const WorkspaceAddressRefused: Story = { name: 'عنوان مساحة عمل مرفوض', parameters: refuse(422, { code: 'invalid', message: 'bad', field: 'workspace_slug' }) }
export const ProductWithoutCode: Story = { name: 'منتج بلا رمز', parameters: refuse(422, { code: 'invalid', message: 'code', field: 'lines', details: { reason: 'product_code_missing' } }) }
