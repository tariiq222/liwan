import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import FxRevaluationList from '../../app/components/finance/currency/FxRevaluationList.vue'
import { currencyMe, fxRuns } from './currencyFixtures'
import { storyContext } from '../support/context'

const serve = (body: unknown) => ({
  msw: {
    handlers: {
      fxList: [
        http.get('/api/v1/me', () => HttpResponse.json(currencyMe)),
        http.get('/api/v1/finance/fx-revaluations', () => HttpResponse.json(body)),
      ],
    },
  },
})
const createTo = { path: '/finance/accounting/fx-revaluations/new', query: { returnTo: '/finance/accounting/fx-revaluations' } }

const meta = {
  title: 'Finance/FxRevaluationList',
  component: FxRevaluationList,
  parameters: {
    layout: 'padded',
    a11y: { test: 'error' },
    ...serve(fxRuns),
    ...storyContext('apps/web/app/pages/finance/accounting/fx-revaluations/index.vue:15', 'قائمة عمليات إعادة تقييم العملات: التاريخ والحالة وشارة التقادم والطريقة والعكس والأرباح والخسائر.'),
  },
  args: { createTo },
  render: args => ({ components: { FxRevaluationList }, setup: () => ({ args }), template: '<div class="max-w-5xl"><FxRevaluationList v-bind="args" /></div>' }),
} satisfies Meta<typeof FxRevaluationList>
export default meta
type Story = StoryObj<typeof meta>

export const Runs: Story = { name: 'عمليات إعادة التقييم' }
export const Empty: Story = { name: 'فارغة', parameters: serve({ items: [], total: 0 }) }
