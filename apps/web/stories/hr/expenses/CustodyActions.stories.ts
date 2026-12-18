import type { Meta, StoryObj } from '@storybook/vue3-vite'
import CustodyActions from '../../../app/components/hr/expenses/CustodyActions.vue'
import { storyContext } from '../../support/context'
import { custodyFixture } from './fixtures'

const meta = {
  title: 'HR/Expenses/CustodyActions',
  component: CustodyActions,
  parameters: storyContext('apps/web/app/pages/hr/custody/[custodyId].vue:114', 'أزرار العهدة بحسب `allowed_actions`: الصرف والرد يفتحان نموذج الدفتر، والإقفال والإلغاء بتأكيد مضمّن.'),
  args: { custody: custodyFixture({ allowed_actions: ['return', 'close'] }), editTo: '/hr/custody/4?edit=1', pending: null },
} satisfies Meta<typeof CustodyActions>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = { name: 'الحالة الافتراضية' }
export const Draft: Story = { name: 'مسودة', args: { custody: custodyFixture({ state: 'draft', allowed_actions: ['edit', 'issue', 'cancel'] }) } }
export const Pending: Story = { name: 'أثناء الإرسال', args: { pending: 'close' } }
