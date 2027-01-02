import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { expect, userEvent, within } from 'storybook/test'
import SetupDemoAppsView from '../../app/components/setup/SetupDemoAppsView.vue'
import { storyContext } from '../support/context'

const meta = {
  title: 'Setup/DemoApps',
  component: SetupDemoAppsView,
  parameters: {
    layout: 'padded',
    ...storyContext('apps/web/app/components/setup/SetupWizardModal.vue:253', 'اختيار تطبيقات القائمة الجانبية للمساحة التجريبية، مع تحذير المدة والبيانات قبل الاختيار.'),
  },
  args: {
    applications: [
      { id: 'hr', labelKey: 'nav.hr', icon: 'i-lucide-users', to: '/hr' },
      { id: 'crm', labelKey: 'nav.crm', icon: 'i-lucide-handshake', to: '/crm' },
      { id: 'finance', labelKey: 'nav.finance', icon: 'i-lucide-landmark', to: '/finance' },
      { id: 'projects', labelKey: 'nav.projects', icon: 'i-lucide-folder-kanban', to: '/projects' },
    ],
    initialPins: [],
    timeRemaining: '23:45',
    canRequestQuote: true,
  },
} satisfies Meta<typeof SetupDemoAppsView>
export default meta
type Story = StoryObj<typeof meta>

export const Empty: Story = {}
export const EndingSoon: Story = { args: { timeRemaining: '01:20', endingSoon: true, readOnly: true } }
export const Support: Story = { args: { canRequestQuote: false } }
export const Saved: Story = { args: { initialPins: ['crm', 'hr'] } }
export const KeyboardSelection: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    const choice = canvas.getByTestId('setup-demo-app-hr')
    choice.focus()
    await userEvent.keyboard('[Space]')
    await expect(choice).toBeChecked()
    await expect(canvas.getByTestId('setup-demo-notice')).toBeVisible()
  },
}
