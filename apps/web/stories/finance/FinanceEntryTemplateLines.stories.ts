import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { FinanceEntryTemplateDetailSchema } from '@liwan/contracts'
import FinanceEntryTemplateLines from '../../app/components/finance/templates/FinanceEntryTemplateLines.vue'
import { storyContext } from '../support/context'

const template = FinanceEntryTemplateDetailSchema.parse({
  id: 1,
  name: 'إيجار المقر الشهري',
  journal: { id: 2, name: 'عمليات متنوعة' },
  ref: 'RENT',
  lines: [
    {
      id: 11,
      sequence: 1,
      name: 'مصروف الإيجار',
      account: { id: 101, name: '510100 مصروف إيجار المكاتب' },
      partner: { id: 30, name: 'شركة العقارات المتحدة' },
      analytic_distribution: [],
      direction: 'debit',
      kind: 'input',
      formula: null,
    },
    {
      id: 12,
      sequence: 2,
      name: 'ذمم إيجار مستحقة',
      account: { id: 201, name: '210200 مصاريف مستحقة' },
      partner: null,
      analytic_distribution: [],
      direction: 'credit',
      kind: 'computed',
      formula: 'L1',
    },
  ],
})

const meta = {
  title: 'Finance/FinanceEntryTemplateLines',
  component: FinanceEntryTemplateLines,
  parameters: {
    layout: 'padded',
    a11y: { test: 'error' },
    ...storyContext('apps/web/app/pages/finance/accounting/templates/[id].vue:110', 'جدول بنود قالب القيد المتكرر (الترتيب L1..Ln والحساب والطرف والاتجاه والنوع والمعادلة) في صفحة سجل القالب.'),
  },
  args: { lines: template.lines },
} satisfies Meta<typeof FinanceEntryTemplateLines>
export default meta
type Story = StoryObj<typeof meta>

export const InputAndComputed: Story = { name: 'بنود مُدخلة ومحسوبة' }
