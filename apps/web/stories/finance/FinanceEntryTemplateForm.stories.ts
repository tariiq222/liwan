import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import { FinanceEntryTemplateDetailSchema } from '@liwan/contracts'
import FinanceEntryTemplateForm from '../../app/components/finance/templates/FinanceEntryTemplateForm.vue'
import { me } from '../fixtures/pmo'
import { storyContext } from '../support/context'

const manage = http.get('/api/v1/me', () => HttpResponse.json({
  ...me,
  capabilities: ['finance.entries.read', 'finance.entries.manage', 'finance.partners.read'],
}))

const journals = http.get('/api/v1/finance/journals', () => HttpResponse.json({
  items: [{ id: 2, name: 'عمليات متنوعة', code: 'MISC', type: 'general', active: true, default_account: null }],
  total: 1,
}))

const accounts = http.get('/api/v1/finance/accounts', () => HttpResponse.json({
  items: [
    { id: 101, code: '510100', name: 'مصروف إيجار المكاتب', account_type: 'expense', reconcile: false, active: true, used: false },
    { id: 201, code: '210200', name: 'مصاريف مستحقة', account_type: 'liability_current', reconcile: true, active: true, used: false },
  ],
  total: 2,
}))

const partners = http.get('/api/v1/finance/partners', () => HttpResponse.json({
  items: [{ id: 30, name: 'شركة العقارات المتحدة', vat: null, email: null, phone: null, is_customer: false, is_supplier: true }],
  total: 1,
}))

const existing = FinanceEntryTemplateDetailSchema.parse({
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
  title: 'Finance/FinanceEntryTemplateForm',
  component: FinanceEntryTemplateForm,
  parameters: {
    layout: 'padded',
    a11y: { test: 'error' },
    ...storyContext('apps/web/app/pages/finance/accounting/templates/new.vue:23', 'نموذج إنشاء وتعديل قالب القيد المتكرر على SharedLinesEditor بصفوف مُدخلة أو محسوبة بصيغة L1..Ln.'),
    msw: { handlers: { api: [manage, journals, accounts, partners] } },
  },
  args: { backTo: '/finance/accounting/templates' },
} satisfies Meta<typeof FinanceEntryTemplateForm>
export default meta
type Story = StoryObj<typeof meta>

export const CreateTemplate: Story = { name: 'قالب جديد' }
export const EditTemplate: Story = { name: 'تعديل قالب', args: { template: existing, backTo: '/finance/accounting/templates/1' } }
