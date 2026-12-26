import type { Meta, StoryObj } from '@storybook/vue3-vite'
import SalesOrderSubscription from '../../app/components/sales/SalesOrderSubscription.vue'
import { storyContext } from '../support/context'
import { orderSubscription, orderSubscriptionOpened, orderSubscriptionWithProblem } from './salesFixtures'

const meta = {
  title: 'Sales/SalesOrderSubscription',
  component: SalesOrderSubscription,
  parameters: {
    layout: 'padded',
    ...storyContext('apps/web/app/pages/sales/[id].vue:353', 'شروط الاشتراك المرتبطة بعرض السعر في صفحة السجل: الدورة وأول يوم فوترة والمسؤول والبنود وأي مانع ورابط الاشتراك المفتوح.'),
  },
  args: {
    terms: orderSubscription.terms!,
    problem: orderSubscription.problem,
    subscription: orderSubscription.subscription,
    returnToDraftHint: false,
  },
} satisfies Meta<typeof SalesOrderSubscription>
export default meta
type Story = StoryObj<typeof meta>

export const Terms: Story = { name: 'شروط الاشتراك على المسودة' }
export const WithProblem: Story = {
  name: 'مع مانع لفتح الاشتراك',
  args: {
    terms: orderSubscriptionWithProblem.terms!,
    problem: orderSubscriptionWithProblem.problem,
    subscription: null,
  },
}
export const OpenedSubscription: Story = {
  name: 'بعد فتح الاشتراك',
  args: {
    terms: orderSubscriptionOpened.terms!,
    problem: null,
    subscription: orderSubscriptionOpened.subscription,
  },
}
export const ReturnToDraftHint: Story = {
  name: 'عرض غير قابل للتعديل',
  args: {
    terms: orderSubscription.terms!,
    problem: null,
    subscription: null,
    returnToDraftHint: true,
  },
}
