import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import SalesOrderDelivery from '../../app/components/sales/SalesOrderDelivery.vue'
import { storyContext } from '../support/context'
import { confirmedOrder, orderDelivery, orderReadyToDeliver } from './salesFixtures'

const deliver = http.post('/api/v1/sales/orders/2/deliveries', () => HttpResponse.json({ ...confirmedOrder, delivery: orderDelivery }))
const nothingToDeliver = http.post('/api/v1/sales/orders/2/deliveries', () => HttpResponse.json({ code: 'nothing_to_deliver', message: 'Nothing to deliver' }, { status: 422 }))

const meta = {
  title: 'Sales/SalesOrderDelivery',
  component: SalesOrderDelivery,
  parameters: { layout: 'padded', ...storyContext('apps/web/app/pages/sales/[id].vue:330', 'تسليم بضائع الطلب في صفحة السجل: الحالة والكميات المطلوبة والمسلّمة وأذونات التسليم برابط كل منها في المخزون، وزر صريح لإنشاء التسليم.'), msw: { handlers: { api: [deliver] } } },
  args: { delivery: orderDelivery, orderId: 2 },
} satisfies Meta<typeof SalesOrderDelivery>
export default meta
type Story = StoryObj<typeof meta>

export const PartlyDelivered: Story = { name: 'سُلّم جزء منه' }
export const ReadyToCreate: Story = { name: 'جاهز لإنشاء التسليم', args: { delivery: orderReadyToDeliver } }
export const NothingToDeliver: Story = { name: 'كل البضائع لها تسليم', args: { delivery: orderReadyToDeliver }, parameters: { msw: { handlers: { api: [nothingToDeliver] } } } }
export const Delivered: Story = { name: 'سُلّم بالكامل', args: { delivery: { ...orderDelivery, status: 'delivered', pickings: [orderDelivery.pickings![1]!], lines: orderDelivery.lines.map(line => ({ ...line, delivered: line.ordered })) } } }
export const WithoutInventoryRead: Story = { name: 'بلا صلاحية قراءة المخزون', args: { delivery: { ...orderDelivery, pickings: null } } }
