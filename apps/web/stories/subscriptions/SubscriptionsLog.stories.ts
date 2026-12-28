import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import SubscriptionsLog from '../../app/components/subscriptions/SubscriptionsLog.vue'
import { storyContext } from '../support/context'
import { subscriptionLog } from './subscriptionsFixtures'

const serve = (items: typeof subscriptionLog, total = items.length) => ({ msw: { handlers: { api: [http.get('/api/v1/subscriptions/1/log', () => HttpResponse.json({ items, total }))] } } })
const meta = {
  title: 'Subscriptions/SubscriptionsLog',
  component: SubscriptionsLog,
  parameters: { layout: 'padded', ...storyContext('apps/web/app/pages/subscriptions/[id].vue:101', 'سجل نشاط الاشتراك، الأحدث أولًا: ما حدث ومن فعله وسببه وقيمه القديمة والجديدة.'), ...serve(subscriptionLog) },
  args: { subscriptionId: 1 },
} satisfies Meta<typeof SubscriptionsLog>
export default meta
type Story = StoryObj<typeof meta>

export const Rows: Story = { name: 'نشاط' }
export const Paged: Story = { name: 'عدة صفحات', parameters: serve(subscriptionLog, 45) }
export const Empty: Story = { name: 'بلا نشاط', parameters: serve([]) }
export const Failed: Story = { name: 'فشل التحميل', parameters: { msw: { handlers: { api: [http.get('/api/v1/subscriptions/1/log', () => HttpResponse.json({ code: 'unavailable', message: 'down' }, { status: 503 }))] } } } }
