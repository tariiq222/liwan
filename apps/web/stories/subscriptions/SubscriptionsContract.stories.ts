import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import SubscriptionsContract from '../../app/components/subscriptions/SubscriptionsContract.vue'
import { storyContext } from '../support/context'
import { signedContract, subscriptionsMeWith } from './subscriptionsFixtures'

const reader = http.get('/api/v1/me', () => HttpResponse.json(subscriptionsMeWith(['subscriptions.read', 'sales.read'])))
const serve = (contract: typeof signedContract) => ({
  msw: { handlers: { api: [reader, http.get('/api/v1/subscriptions/1/contract', () => HttpResponse.json(contract))] } },
})

const meta = {
  title: 'Subscriptions/SubscriptionsContract',
  component: SubscriptionsContract,
  parameters: {
    layout: 'padded',
    ...storyContext('apps/web/app/pages/subscriptions/[id].vue:104', 'عقد الاشتراك: عرض السعر الموقّع ورابطه وشروطه عند التوقيع ورد العميل وتنزيل PDF.'),
    ...serve(signedContract),
  },
  args: { subscriptionId: 1 },
} satisfies Meta<typeof SubscriptionsContract>
export default meta
type Story = StoryObj<typeof meta>

export const SignedDrawn: Story = { name: 'موقّع بالرسم' }
export const SignedTyped: Story = { name: 'موقّع بكتابة الاسم', parameters: serve({ ...signedContract, prepaid: 0, signature_method: 'typed' }) }
export const AcceptedWithoutSignature: Story = { name: 'مقبول دون توقيع', parameters: serve({ ...signedContract, prepaid: 0, signed_by: null, signed_at: null, signature_method: null }) }
export const ConfirmedByStaff: Story = { name: 'مؤكّد دون رد إلكتروني', parameters: serve({ ...signedContract, prepaid: 0, answer: null, answered_at: null, signed_by: null, signed_at: null, signature_method: null }) }
export const NoContract: Story = { name: 'بلا عقد (404)', parameters: { msw: { handlers: { api: [reader, http.get('/api/v1/subscriptions/1/contract', () => HttpResponse.json({ code: 'not_found', message: 'this subscription has no contract' }, { status: 404 }))] } } } }
export const Failed: Story = { name: 'فشل التحميل', parameters: { msw: { handlers: { api: [reader, http.get('/api/v1/subscriptions/1/contract', () => HttpResponse.json({ code: 'unavailable', message: 'down' }, { status: 503 }))] } } } }
