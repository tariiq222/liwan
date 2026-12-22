import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import { FinanceFiscalPositionListSchema, MeSchema } from '@liwan/contracts'
import FiscalPositionsSection from '../../app/components/finance/records/FiscalPositionsSection.vue'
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

const positions = FinanceFiscalPositionListSchema.parse({
  items: [
    { id: 1, name: 'الداخل السعودي', active: true, company, auto_apply: true, protected: true, revision: 1 },
    { id: 2, name: 'التصدير والخارج', active: true, company, auto_apply: true, protected: true, revision: 2 },
    { id: 3, name: 'مناطق خاصة يدوية', active: true, company, auto_apply: false, protected: false, revision: 1 },
  ],
  total: 3,
})

const serve = (body: unknown) => ({
  msw: {
    handlers: {
      fiscalPositions: [
        http.get('/api/v1/me', () => HttpResponse.json(me)),
        http.get('/api/v1/finance/fiscal-positions', () => HttpResponse.json(body)),
      ],
    },
  },
})

const meta = {
  title: 'Finance/FiscalPositionsSection',
  component: FiscalPositionsSection,
  parameters: {
    layout: 'padded',
    a11y: { test: 'error' },
    ...storyContext('apps/web/app/pages/settings/apps/finance/fiscal-positions/index.vue:21', 'قائمة الأوضاع الضريبية في إعدادات المالية مع تمييز الأوضاع التلقائية المحمية والأوضاع اليدوية.'),
  },
  render: args => ({
    components: { FiscalPositionsSection },
    setup: () => ({ args }),
    template: '<div class="max-w-4xl"><FiscalPositionsSection v-bind="args" /></div>',
  }),
} satisfies Meta<typeof FiscalPositionsSection>
export default meta
type Story = StoryObj<typeof meta>

export const Populated: Story = { name: 'قائمة الأوضاع الضريبية', parameters: serve(positions) }
export const Empty: Story = { name: 'فارغة', parameters: serve({ items: [], total: 0 }) }
