import type { Meta, StoryObj } from '@storybook/vue3-vite'
import FxRevaluationLines from '../../app/components/finance/currency/FxRevaluationLines.vue'
import { fxPreview } from './currencyFixtures'
import { storyContext } from '../support/context'

const meta = {
  title: 'Finance/FxRevaluationLines',
  component: FxRevaluationLines,
  parameters: {
    layout: 'padded',
    a11y: { test: 'error' },
    ...storyContext('apps/web/app/components/finance/currency/FxRevaluationPreview.vue:96', 'جدول بنود إعادة تقييم العملات في المعاينة وسجل العملية: المتبقي بالعملة والسعر والمتبقي بالتكلفة وفرق التقييم المستهدف والتقييم السابق والفرق المرحَّل.'),
  },
  args: { lines: fxPreview.lines, page: 1 },
  render: args => ({ components: { FxRevaluationLines }, setup: () => ({ args }), template: '<div class="max-w-6xl"><FxRevaluationLines v-bind="args" /></div>' }),
} satisfies Meta<typeof FxRevaluationLines>
export default meta
type Story = StoryObj<typeof meta>

export const Lines: Story = { name: 'بنود بعملتين' }
export const Empty: Story = { name: 'لا بنود', args: { lines: { items: [], total: 0 } } }
