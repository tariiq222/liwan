import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import FxRevaluationRecordActions from '../../app/components/finance/currency/FxRevaluationRecordActions.vue'
import { currencyMe, fxCancelledRun, fxRecordState } from './currencyFixtures'
import { storyContext } from '../support/context'

const serve = () => ({ msw: { handlers: { fxActions: [http.get('/api/v1/me', () => HttpResponse.json(currencyMe))] } } })

const meta = {
  title: 'Finance/FxRevaluationRecordActions',
  component: FxRevaluationRecordActions,
  parameters: {
    layout: 'padded',
    a11y: { test: 'error' },
    ...serve(),
    ...storyContext('apps/web/app/pages/finance/accounting/fx-revaluations/[id].vue:12', 'إجراء ترويسة سجل إعادة التقييم: إلغاء العملية لأحدث عملية مرحّلة فقط، حين يسمح الخادم وصلاحيات المستخدم.'),
  },
  render: () => ({
    components: { FxRevaluationRecordActions },
    setup: () => ({ record: fxRecordState() }),
    template: '<div class="flex flex-wrap items-center gap-2"><FxRevaluationRecordActions :record="record" /></div>',
  }),
} satisfies Meta<typeof FxRevaluationRecordActions>
export default meta
type Story = StoryObj<typeof meta>

export const Cancellable: Story = { name: 'قابلة للإلغاء' }
export const CancelledRun: Story = {
  name: 'عملية ملغاة',
  render: () => ({
    components: { FxRevaluationRecordActions },
    setup: () => ({ record: fxRecordState(fxCancelledRun) }),
    template: '<div class="flex flex-wrap items-center gap-2"><FxRevaluationRecordActions :record="record" /></div>',
  }),
}
