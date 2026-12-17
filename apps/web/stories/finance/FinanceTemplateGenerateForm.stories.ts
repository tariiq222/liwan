import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import { FinanceEntryTemplateDetailSchema } from '@liwan/contracts'
import FinanceTemplateGenerateForm from '../../app/components/finance/templates/FinanceTemplateGenerateForm.vue'
import { me } from '../fixtures/pmo'
import { storyContext } from '../support/context'

const manage = http.get('/api/v1/me', () => HttpResponse.json({
  ...me,
  capabilities: ['finance.entries.read', 'finance.entries.manage', 'finance.entries.post', 'finance.partners.read'],
}))

const partners = http.get('/api/v1/finance/partners', () => HttpResponse.json({
  items: [{ id: 30, name: 'شركة العقارات المتحدة', vat: null, email: null, phone: null, is_customer: false, is_supplier: true }],
  total: 1,
}))

const withInputs = FinanceEntryTemplateDetailSchema.parse({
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
      partner: null,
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

const allComputed = FinanceEntryTemplateDetailSchema.parse({
  ...withInputs,
  id: 2,
  name: 'قيد رسوم ثابتة',
  lines: [
    { ...withInputs.lines[0]!, kind: 'computed', formula: '2500' },
    withInputs.lines[1]!,
  ],
})

const meta = {
  title: 'Finance/FinanceTemplateGenerateForm',
  component: FinanceTemplateGenerateForm,
  parameters: {
    layout: 'padded',
    a11y: { test: 'error' },
    ...storyContext('apps/web/app/pages/finance/accounting/templates/[id]/entries/new.vue:31', 'نموذج توليد مسودة قيد من قالب قيد متكرر مع مبالغ البنود المُدخلة وخيار جدولة الترحيل مباشرة.'),
    msw: { handlers: { api: [manage, partners] } },
  },
  args: { template: withInputs, backTo: '/finance/accounting/templates/1' },
} satisfies Meta<typeof FinanceTemplateGenerateForm>
export default meta
type Story = StoryObj<typeof meta>

export const WithInputLines: Story = { name: 'قالب ببنود مُدخلة' }
export const AllComputedLines: Story = { name: 'قالب ببنود محسوبة بالكامل', args: { template: allComputed } }
