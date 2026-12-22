import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import { FinanceFiscalPositionDetailSchema, FinanceTaxListSchema, MeSchema } from '@liwan/contracts'
import FiscalPositionEditor from '../../app/components/finance/records/FiscalPositionEditor.vue'
import { storyContext } from '../support/context'

const company = { id: 1, name: 'شركة المثال' }
const me = MeSchema.parse({
  id: 7,
  name: 'سارة القحطاني',
  login: 'sara',
  email: 'sara@example.com',
  lang: 'ar_001',
  tz: 'Asia/Riyadh',
  role: 'admin',
  roles: [],
  access_policy_version: 1,
  company,
  companies: [company],
  home_company_id: 1,
  is_root_company: true,
  capabilities: ['finance.taxes.read', 'finance.taxes.manage'],
  home_capabilities: ['finance.taxes.read', 'finance.taxes.manage'],
  modules: ['liwan_finance'],
  platform: {
    schema_version: 1,
    policy_revision: 1, is_demo: false, demo_expires_at: null,
    state: 'active',
    valid_until: null,
    read_only: false,
    readable_features: ['finance.enabled'],
    writable_features: ['finance.enabled'],
  },
})

const taxes = FinanceTaxListSchema.parse({
  items: [
    { id: 10, name: 'ضريبة المبيعات 15%', type_tax_use: 'sale', amount_type: 'percent', amount: 15, price_include: false, price_include_editable: false, tax_account: { id: 1, name: 'ضريبة مخرجات' }, active: true, used: true },
    { id: 11, name: 'تصدير سلع 0%', type_tax_use: 'sale', amount_type: 'percent', amount: 0, price_include: false, price_include_editable: false, tax_account: null, active: true, used: false },
    { id: 12, name: 'ضريبة مخصصة 0%', type_tax_use: 'sale', amount_type: 'percent', amount: 0, price_include: false, price_include_editable: false, tax_account: null, active: true, used: false },
  ],
  total: 3,
})

const protectedPosition = FinanceFiscalPositionDetailSchema.parse({
  id: 2,
  name: 'التصدير والخارج',
  active: true,
  company,
  auto_apply: true,
  protected: true,
  revision: 4,
  mappings: [
    { source: { id: 10, name: 'ضريبة المبيعات 15%' }, destination: { id: 11, name: 'تصدير سلع 0%' }, protected: true },
  ],
  member_taxes: [],
})

const manualPosition = FinanceFiscalPositionDetailSchema.parse({
  id: 3,
  name: 'منطقة خاصة يدوية',
  active: true,
  company,
  auto_apply: false,
  protected: false,
  revision: 2,
  mappings: [
    { source: { id: 10, name: 'ضريبة المبيعات 15%' }, destination: { id: 12, name: 'ضريبة مخصصة 0%' }, protected: false },
  ],
  member_taxes: [],
})

const mswHandlers = {
  msw: {
    handlers: {
      fiscalPositionEditor: [
        http.get('/api/v1/me', () => HttpResponse.json(me)),
        http.get('/api/v1/finance/taxes', () => HttpResponse.json(taxes)),
      ],
    },
  },
}

const meta = {
  title: 'Finance/FiscalPositionEditor',
  component: FiscalPositionEditor,
  parameters: {
    layout: 'padded',
    a11y: { test: 'error' },
    ...mswHandlers,
    ...storyContext('apps/web/app/pages/settings/apps/finance/fiscal-positions/[id]/edit.vue:47', 'محرر الوضع الضريبي وتحويلات الضرائب في لوحة الإنشاء وصفحة التعديل.'),
  },
  render: args => ({
    components: { FiscalPositionEditor },
    setup: () => ({ args }),
    template: '<div class="max-w-3xl"><FiscalPositionEditor v-bind="args" /></div>',
  }),
} satisfies Meta<typeof FiscalPositionEditor>
export default meta
type Story = StoryObj<typeof meta>

export const CreateManual: Story = { name: 'إنشاء وضع ضريبي يدوي', args: {} }
export const EditManual: Story = { name: 'تعديل وضع ضريبي يدوي', args: { position: manualPosition } }
export const EditProtected: Story = { name: 'تعديل وضع تلقائي محمي', args: { position: protectedPosition } }
