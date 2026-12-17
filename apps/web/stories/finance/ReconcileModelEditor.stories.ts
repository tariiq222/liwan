import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import { FinanceReconcileModelSchema } from '@liwan/contracts'
import ReconcileModelEditor from '../../app/components/finance/records/ReconcileModelEditor.vue'
import { storyContext } from '../support/context'

const rule = FinanceReconcileModelSchema.parse({
  id: 7,
  name: 'رسوم بنكية',
  active: true,
  sequence: 10,
  configured: true,
  match_journals: [{ id: 3, name: 'BNK البنك الأهلي' }],
  match_partners: [],
  match_amount: 'lower',
  match_amount_min: 0,
  match_amount_max: -1,
  match_label: 'contains',
  match_label_param: 'رسوم',
  lines: [{
    id: 1, sequence: 10, account: { id: 40, name: '540001 رسوم بنكية' }, partner: null, label: 'رسوم', amount_type: 'percentage', amount_string: '100.0',
    taxes: [{ id: 5, name: 'ضريبة القيمة المضافة 15%' }], analytic_distribution: [],
  }],
})

const empty = { items: [], total: 0 }
const meta = {
  title: 'Finance/ReconcileModelEditor',
  component: ReconcileModelEditor,
  parameters: {
    layout: 'padded',
    a11y: { test: 'error' },
    msw: { handlers: { reconcileModelEditor: [
      http.get('/api/v1/finance/journals', () => HttpResponse.json({ items: [{ id: 3, name: 'البنك الأهلي', code: 'BNK', type: 'bank', currency: 'SAR', default_account: null, active: true }], total: 1 })),
      http.get('/api/v1/finance/taxes', () => HttpResponse.json(empty)),
      http.get('/api/v1/finance/partners', () => HttpResponse.json(empty)),
      http.get('/api/v1/finance/accounts', () => HttpResponse.json(empty)),
    ] } },
    ...storyContext('apps/web/app/pages/settings/apps/finance/reconcile-models/new.vue:21', 'نموذج قاعدة المطابقة البنكية في لوحة الإنشاء: شروط الاقتراح والقيود التي تسجّلها القاعدة.'),
  },
  render: args => ({
    components: { ReconcileModelEditor },
    setup: () => ({ args }),
    template: '<div class="max-w-4xl"><ReconcileModelEditor v-bind="args" /></div>',
  }),
} satisfies Meta<typeof ReconcileModelEditor>
export default meta
type Story = StoryObj<typeof meta>

export const NewRule: Story = { name: 'قاعدة جديدة' }
export const EditRule: Story = { name: 'تعديل قاعدة', args: { rule } }
