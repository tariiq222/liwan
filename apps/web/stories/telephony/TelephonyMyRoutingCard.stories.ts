import type { Meta, StoryObj } from '@storybook/vue3-vite'
import type { TelephonyMyRouting, TelephonyMyRoutingWrite } from '@liwan/contracts'
import { http, HttpResponse } from 'msw'
import TelephonyMyRoutingCard from '../../app/components/telephony/TelephonyMyRoutingCard.vue'
import { storyContext } from '../support/context'

const initial: TelephonyMyRouting = {
  extension: { id: 10, number: '1001', userName: 'أحمد السالم' },
  doNotDisturb: false, ringSeconds: 20, dndDestination: null, noAnswerDestination: null, pending: false,
  extensions: [{ id: 11, number: '1002', userName: 'نورة العتيبي' }, { id: 12, number: '1003', userName: 'محمد الغامدي' }],
  queues: [{ id: 8, number: '6000', name: 'خدمة العملاء' }, { id: 9, number: '6001', name: 'المبيعات' }],
}
function scenario(options: { values?: Partial<TelephonyMyRouting>; status?: number; unassigned?: boolean; saveFailed?: boolean } = {}) {
  let saved = { ...initial, ...options.values }
  let pendingReads = 0
  return { msw: { handlers: { routing: [
    http.get('/api/v1/telephony/my-routing', () => {
      if (options.unassigned) return HttpResponse.json(null)
      if (options.status) return HttpResponse.json({ code: options.status === 403 ? 'forbidden' : 'server_error', message: 'تعذّر تحميل تفضيلات المكالمات' }, { status: options.status })
      if (pendingReads > 0 && --pendingReads === 0) saved = { ...saved, pending: false }
      return HttpResponse.json(saved)
    }),
    http.patch('/api/v1/telephony/my-routing', async ({ request }) => {
      if (options.saveFailed) return HttpResponse.json({ code: 'unavailable', message: 'تعذّر حفظ التفضيلات؛ أعد المحاولة.' }, { status: 503 })
      saved = { ...saved, ...await request.json() as TelephonyMyRoutingWrite, pending: true }
      pendingReads = 2
      return HttpResponse.json(saved)
    }),
  ] } } }
}
const meta = {
  title: 'Telephony/MyRouting', component: TelephonyMyRoutingCard,
  parameters: { layout: 'padded', a11y: { test: 'error' }, ...storyContext('apps/web/app/pages/calls/routing.vue:16', 'تفضيلات الموظف لتحويلته في الشركة الحالية: عدم الإزعاج والتحويل الداخلي الاختياري.') },
  args: { canEdit: true },
  render: args => ({ components: { TelephonyMyRoutingCard }, setup: () => ({ args }), template: '<div class="max-w-4xl"><TelephonyMyRoutingCard v-bind="args" /></div>' }),
} satisfies Meta<typeof TelephonyMyRoutingCard>
export default meta
type Story = StoryObj<typeof meta>
export const Default: Story = { name: 'الافتراضيات · بدون تحويل', parameters: scenario() }
export const DoNotDisturb: Story = { name: 'عدم الإزعاج ووجهتان مختلفتان', parameters: scenario({ values: { doNotDisturb: true, dndDestination: { type: 'extension', id: 11 }, noAnswerDestination: { type: 'queue', id: 8 }, ringSeconds: 30 } }) }
export const Pending: Story = { name: 'المزامنة قيد الانتظار', parameters: scenario({ values: { doNotDisturb: true, pending: true } }) }
export const WithoutQueues: Story = { name: 'تحويلات فقط دون طوابير', parameters: scenario({ values: { queues: [] } }) }
export const Unassigned: Story = { name: 'دون تحويلة نشطة', parameters: scenario({ unassigned: true }) }
export const Forbidden: Story = { name: 'دون صلاحية', parameters: scenario({ status: 403 }) }
export const LoadFailed: Story = { name: 'تعذّر التحميل', parameters: scenario({ status: 500 }) }
export const SaveFailed: Story = { name: 'تعذّر الحفظ مع بقاء التعديلات', parameters: scenario({ saveFailed: true }) }
