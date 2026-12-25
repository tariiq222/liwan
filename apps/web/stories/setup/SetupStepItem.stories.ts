import type { Meta, StoryObj } from '@storybook/vue3-vite'
import SetupStepItem from '../../app/components/setup/SetupStepItem.vue'
import { storyContext } from '../support/context'

const meta = {
  title: 'Setup/StepItem',
  component: SetupStepItem,
  parameters: {
    layout: 'padded',
    a11y: { test: 'error' },
    ...storyContext('apps/web/app/pages/setup.vue:145', 'خطوة واحدة في قائمة الإعداد: رقم الخطوة وما تفيده بجملة واحدة وحالتها والإجراء الذي يفتح الصفحة المالكة للعمل، مع «تمت» و«تخطَّ».'),
  },
  args: { stepKey: 'team', index: 4, outcome: null, access: { kind: 'open', to: '/settings/team/users' }, busy: false, loadingAction: null, disabled: false },
  render: args => ({ components: { SetupStepItem }, setup: () => ({ args }), template: '<ol class="mx-auto max-w-3xl"><SetupStepItem v-bind="args" /></ol>' }),
} satisfies Meta<typeof SetupStepItem>
export default meta
type Story = StoryObj<typeof meta>

export const Todo: Story = { name: 'للإنجاز' }
export const Done: Story = { name: 'منجزة', args: { outcome: 'done' } }
export const Skipped: Story = { name: 'متخطّاة', args: { outcome: 'skipped' } }
export const ClosedWizard: Story = { name: 'بعد إنهاء الإعداد', args: { outcome: 'done', disabled: true } }
export const AppNotInPlan: Story = { name: 'التطبيق خارج الباقة', args: { stepKey: 'channels', index: 5, access: { kind: 'feature' } } }
export const NoPermission: Story = { name: 'بلا صلاحية الصفحة', args: { stepKey: 'contacts', index: 6, access: { kind: 'permission' } } }
export const VendorSupport: Story = { name: 'خطوة شراء لحساب دعم المورّد', args: { stepKey: 'capacity', index: 3, access: { kind: 'support' } } }
