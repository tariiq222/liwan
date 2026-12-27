import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import { MeSchema } from '@liwan/contracts'
import { userEvent, waitFor, within } from 'storybook/test'
import ZatcaEnvironment from '../../app/components/finance/governance/ZatcaEnvironment.vue'
import { storyContext } from '../support/context'

const me = (capabilities: string[]) => MeSchema.parse({
  id: 7, name: 'سارة القحطاني', login: 'sara', email: 'sara@example.com', lang: 'ar_001', tz: 'Asia/Riyadh', role: 'admin', roles: [],
  access_policy_version: 1, company: { id: 1, name: 'شركة المثال' }, companies: [{ id: 1, name: 'شركة المثال' }], home_company_id: 1, is_root_company: true, capabilities, home_capabilities: capabilities, modules: ['liwan_finance'],
  platform: { schema_version: 1, policy_revision: 1, is_demo: false, demo_expires_at: null, state: 'active', valid_until: null, read_only: false, readable_features: ['finance.enabled'], writable_features: ['finance.enabled'] },
})
const as = (capabilities: string[]) => ({ msw: { handlers: { me: [http.get('/api/v1/me', () => HttpResponse.json(me(capabilities)))] } } })

const meta = {
  title: 'Finance/ZatcaEnvironment', component: ZatcaEnvironment,
  parameters: { layout: 'padded', a11y: { test: 'error' }, ...storyContext('apps/web/app/components/finance/governance/ZatcaView.vue:18', 'بيئة زاتكا للشركة وتحويلها باتجاه واحد: اختيار بيئة لاحقة، وكتابة اسمها للتأكيد، وفي الإنتاج قبول تقسيم المسؤولية، ثم تأكيد داخل الصفحة. لا تحويل بعد الإنتاج، ولا من فرع: بيئته بيئة الشركة الرئيسية.') },
  render: args => ({ components: { ZatcaEnvironment }, setup: () => ({ args }), template: '<div class="max-w-xl"><ZatcaEnvironment v-bind="args" /></div>' }),
} satisfies Meta<typeof ZatcaEnvironment>
export default meta
type Story = StoryObj<typeof meta>

export const Sandbox: Story = { name: 'تجريبية مع صلاحية التحويل', args: { mode: 'sandbox', testDocuments: 0, editable: true }, parameters: as(['finance.zatca.read', 'finance.zatca.environment']) }
export const ReadOnly: Story = { name: 'بلا صلاحية التحويل', args: { mode: 'preprod', testDocuments: 0, editable: true }, parameters: as(['finance.zatca.read']) }
export const Production: Story = { name: 'الإنتاج مقفلة', args: { mode: 'prod', testDocuments: 0, editable: true }, parameters: as(['finance.zatca.read', 'finance.zatca.environment']) }
export const Branch: Story = { name: 'فرع يتبع الشركة الرئيسية', args: { mode: 'sandbox', testDocuments: 0, editable: false }, parameters: as(['finance.zatca.read', 'finance.zatca.environment']) }
export const WithTestDocuments: Story = {
  name: 'مستندات تجريبية تحتاج إقرارًا',
  args: { mode: 'sandbox', testDocuments: 4, editable: true },
  parameters: as(['finance.zatca.read', 'finance.zatca.environment']),
  play: async ({ canvasElement }) => {
    // Open the switch: the count line and the acknowledgement box show before the request can be reviewed.
    const canvas = within(canvasElement)
    const open = await canvas.findByTestId('finance-zatca-mode-open')
    await waitFor(() => { if ((open as HTMLButtonElement).disabled) throw new Error('not hydrated') })
    await userEvent.click(open)
  },
}
