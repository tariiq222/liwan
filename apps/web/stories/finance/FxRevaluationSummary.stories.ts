import type { Meta, StoryObj } from '@storybook/vue3-vite'
import FxRevaluationSummary from '../../app/components/finance/currency/FxRevaluationSummary.vue'
import { fxPreview } from './currencyFixtures'
import { storyContext } from '../support/context'

const meta = {
  title: 'Finance/FxRevaluationSummary',
  component: FxRevaluationSummary,
  parameters: {
    layout: 'padded',
    a11y: { test: 'error' },
    ...storyContext('apps/web/app/components/finance/currency/FxRevaluationPreview.vue:95', 'مجاميع إعادة تقييم العملات: الأرباح والخسائر والصافي في عملة الشركة ثم لكل عملة مع سعر الصرف المستخدم.'),
  },
  args: { totals: fxPreview.totals, byCurrency: fxPreview.by_currency, rates: fxPreview.rates },
  render: args => ({ components: { FxRevaluationSummary }, setup: () => ({ args }), template: '<div class="max-w-4xl"><FxRevaluationSummary v-bind="args" /></div>' }),
} satisfies Meta<typeof FxRevaluationSummary>
export default meta
type Story = StoryObj<typeof meta>

export const WithRates: Story = { name: 'مع أسعار الصرف' }
export const PostedRunWithoutRates: Story = {
  name: 'سجل مرحّل بلا أسعار',
  args: { totals: fxPreview.totals, byCurrency: fxPreview.by_currency },
}
