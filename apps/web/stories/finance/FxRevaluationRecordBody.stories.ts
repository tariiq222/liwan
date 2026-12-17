import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import FxRevaluationRecordBody from '../../app/components/finance/currency/FxRevaluationRecordBody.vue'
import { currencyMe, fxCancelledRun, fxRecordState } from './currencyFixtures'
import { storyContext } from '../support/context'

const serve = () => ({ msw: { handlers: { fxBody: [http.get('/api/v1/me', () => HttpResponse.json(currencyMe))] } } })

const meta = {
  title: 'Finance/FxRevaluationRecordBody',
  component: FxRevaluationRecordBody,
  parameters: {
    layout: 'padded',
    a11y: { test: 'error' },
    ...serve(),
    ...storyContext('apps/web/app/pages/finance/accounting/fx-revaluations/[id].vue:13', 'جسم سجل إعادة التقييم: تنبيه التقادم، وتأكيد الإلغاء بسببه المطلوب، والمجاميع والبنود، ورابط إعادة التقييم بعد الإلغاء.'),
  },
  render: () => ({
    components: { FxRevaluationRecordBody },
    setup: () => ({ record: fxRecordState() }),
    template: '<div class="max-w-5xl"><FxRevaluationRecordBody :record="record" /></div>',
  }),
} satisfies Meta<typeof FxRevaluationRecordBody>
export default meta
type Story = StoryObj<typeof meta>

export const StaleRun: Story = { name: 'عملية تحتاج إعادة' }
export const CancelledRun: Story = {
  name: 'عملية ملغاة',
  render: () => ({
    components: { FxRevaluationRecordBody },
    setup: () => ({ record: fxRecordState(fxCancelledRun) }),
    template: '<div class="max-w-5xl"><FxRevaluationRecordBody :record="record" /></div>',
  }),
}
