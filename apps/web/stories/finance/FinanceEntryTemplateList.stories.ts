import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import { FinanceEntryTemplateListSchema } from '@liwan/contracts'
import FinanceEntryTemplateList from '../../app/components/finance/templates/FinanceEntryTemplateList.vue'
import { me } from '../fixtures/pmo'
import { storyContext } from '../support/context'

const manage = http.get('/api/v1/me', () => HttpResponse.json({
  ...me,
  capabilities: ['finance.entries.read', 'finance.entries.manage', 'finance.entries.post'],
}))

const populated = FinanceEntryTemplateListSchema.parse({
  items: [
    { id: 1, name: 'إيجار المقر الشهري', journal: { id: 2, name: 'عمليات متنوعة' }, ref: 'RENT' },
    { id: 2, name: 'استحقاق الرواتب الشهرية', journal: { id: 2, name: 'عمليات متنوعة' }, ref: 'PAYROLL' },
  ],
  total: 2,
})

const empty = FinanceEntryTemplateListSchema.parse({ items: [], total: 0 })

const meta = {
  title: 'Finance/FinanceEntryTemplateList',
  component: FinanceEntryTemplateList,
  parameters: {
    layout: 'padded',
    a11y: { test: 'error' },
    ...storyContext('apps/web/app/pages/finance/accounting/templates/index.vue:21', 'قائمة قوالب القيود المتكررة مع البحث والترقيم، وتُعرض أيضًا كخلفية للوحة إنشاء قالب جديد.'),
    msw: { handlers: { api: [manage, http.get('/api/v1/finance/entry-templates', () => HttpResponse.json(populated))] } },
  },
} satisfies Meta<typeof FinanceEntryTemplateList>
export default meta
type Story = StoryObj<typeof meta>

export const Populated: Story = { name: 'قائمة قوالب' }
export const Empty: Story = {
  name: 'لا توجد قوالب',
  parameters: { msw: { handlers: { api: [manage, http.get('/api/v1/finance/entry-templates', () => HttpResponse.json(empty))] } } },
}
