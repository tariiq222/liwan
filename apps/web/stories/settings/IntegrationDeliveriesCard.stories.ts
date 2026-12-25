import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import IntegrationDeliveriesCard from '../../app/components/settings/IntegrationDeliveriesCard.vue'
import { storyContext } from '../support/context'
import { deliveries, deliveryDelivered, endpoints } from './integrationFixtures'

const serve = (list: unknown, status = 200) => ({
  msw: { handlers: { integrations: [
    http.get('/api/v1/integrations/endpoints', () => HttpResponse.json(endpoints)),
    http.get('/api/v1/integrations/deliveries', () => HttpResponse.json(list, { status })),
    http.post('/api/v1/integrations/deliveries/:id/redeliver', () => HttpResponse.json(deliveryDelivered, { status: 201 })),
  ] } },
})

const meta = {
  title: 'Settings/IntegrationDeliveriesCard', component: IntegrationDeliveriesCard,
  parameters: { layout: 'padded', a11y: { test: 'error' }, ...storyContext('apps/web/app/pages/settings/integrations.vue:91', 'سجل التسليم: كل محاولة بحالتها ورمز الرد والمدة وصنف الفشل وموعد المحاولة التالية، وإعادة الإرسال معطّلة مع تلميح حين تكون النقطة غير مفعّلة. تُعرض فقط لمن يملك صلاحية قراءة السجل.') },
  args: { canRedeliver: true },
  render: args => ({ components: { IntegrationDeliveriesCard }, setup: () => ({ args }), template: '<div class="max-w-5xl"><IntegrationDeliveriesCard v-bind="args" /></div>' }),
} satisfies Meta<typeof IntegrationDeliveriesCard>
export default meta
type Story = StoryObj<typeof meta>

export const Log: Story = { name: 'السجل', parameters: serve(deliveries) }
export const OneEndpoint: Story = { name: 'نقطة واحدة', args: { endpointId: 1 }, parameters: serve(deliveries) }
export const WithoutRedeliver: Story = { name: 'بلا صلاحية الإدارة', args: { canRedeliver: false }, parameters: serve(deliveries) }
export const Empty: Story = { name: 'فارغ', parameters: serve({ items: [], total: 0 }) }
export const LoadFailed: Story = { name: 'تعذر التحميل', parameters: serve({ code: 'server_error', message: 'تعذر التحميل' }, 500) }
