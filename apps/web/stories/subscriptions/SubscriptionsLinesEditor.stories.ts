import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { ref } from 'vue'
import { http, HttpResponse } from 'msw'
import { ProductPickListSchema } from '@liwan/contracts'
import SubscriptionsLinesEditor from '../../app/components/subscriptions/SubscriptionsLinesEditor.vue'
import { newSubscriptionLine, subscriptionLinesDraft } from '../../app/composables/subscriptions/subscriptionsDraft'
import { storyContext } from '../support/context'
import { SUBSCRIPTIONS_ALL, activeSubscription, subscriptionsMeWith } from './subscriptionsFixtures'

const currency = { id: 2, name: 'SAR', symbol: 'ر.س' }
const pick = (id: number, name: string, unit: number) => ({ id, name, type: 'service', unit_price: unit, amount_untaxed: unit, amount_tax: unit * 0.15, amount_total: unit * 1.15, currency })
const picks = ProductPickListSchema.parse({ items: [pick(21, 'تطبيق إدارة العملاء', 90), pick(22, 'تطبيق الموارد البشرية', 400)], total: 2 })
const serve = { msw: { handlers: { api: [
  http.get('/api/v1/me', () => HttpResponse.json(subscriptionsMeWith([...SUBSCRIPTIONS_ALL, 'products.read']))),
  http.get('/api/v1/products/pick', () => HttpResponse.json(picks)),
] } } }

const meta = {
  title: 'Subscriptions/SubscriptionsLinesEditor',
  component: SubscriptionsLinesEditor,
  parameters: { layout: 'padded', ...storyContext('apps/web/app/components/subscriptions/SubscriptionsForm.vue:143', 'محرر بنود الاشتراك: المنتج والكمية والسعر المتفق عليه وآخر يوم مجاني.'), ...serve },
  args: { modelValue: subscriptionLinesDraft(activeSubscription), errors: [] },
  render: args => ({ components: { SubscriptionsLinesEditor }, setup: () => ({ args, value: ref(args.modelValue) }), template: '<SubscriptionsLinesEditor v-bind="args" v-model="value" />' }),
} satisfies Meta<typeof SubscriptionsLinesEditor>
export default meta
type Story = StoryObj<typeof meta>

export const Saved: Story = { name: 'بنود محفوظة' }
export const New: Story = { name: 'بند جديد', args: { modelValue: [newSubscriptionLine()] } }
export const Errors: Story = { name: 'أخطاء', args: { modelValue: [newSubscriptionLine(), { ...newSubscriptionLine(), productId: 21, productName: 'تطبيق إدارة العملاء', quantity: '0', priceUnit: '-1' }], errors: [{ product: true }, { quantity: true, price: true }] } }
export const Disabled: Story = { name: 'معطّل', args: { disabled: true } }
