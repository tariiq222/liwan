import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import FxRevaluationRecordAside from '../../app/components/finance/currency/FxRevaluationRecordAside.vue'
import { currencyMe, fxCancelledRun, fxRecordState } from './currencyFixtures'
import { storyContext } from '../support/context'

const serve = () => ({ msw: { handlers: { fxAside: [http.get('/api/v1/me', () => HttpResponse.json(currencyMe))] } } })

const meta = {
  title: 'Finance/FxRevaluationRecordAside',
  component: FxRevaluationRecordAside,
  parameters: {
    layout: 'padded',
    a11y: { test: 'error' },
    ...serve(),
    ...storyContext('apps/web/app/pages/finance/accounting/fx-revaluations/[id].vue:14', 'خصائص إعادة التقييم في الشريط الجانبي: التاريخ والطريقة والعكس والإلغاء، وروابط كل قيد رحّلته العملية.'),
  },
  render: () => ({
    components: { FxRevaluationRecordAside },
    setup: () => ({ record: fxRecordState() }),
    template: '<div class="max-w-sm"><FxRevaluationRecordAside :record="record" /></div>',
  }),
} satisfies Meta<typeof FxRevaluationRecordAside>
export default meta
type Story = StoryObj<typeof meta>

export const PostedRun: Story = { name: 'عملية مرحّلة مع قيودها' }
export const CancelledRun: Story = {
  name: 'عملية ملغاة بسببها',
  render: () => ({
    components: { FxRevaluationRecordAside },
    setup: () => ({ record: fxRecordState(fxCancelledRun) }),
    template: '<div class="max-w-sm"><FxRevaluationRecordAside :record="record" /></div>',
  }),
}
