import type { Meta, StoryObj } from '@storybook/vue3-vite'
import LauncherLockedRow from '../../app/components/launcher/LauncherLockedRow.vue'
import { storyContext } from '../support/context'

const meta = {
  title: 'Launcher/LauncherLockedRow',
  component: LauncherLockedRow,
  parameters: {
    layout: 'padded',
    a11y: { test: 'error' },
    ...storyContext('apps/web/app/pages/apps/index.vue:53', 'صف تطبيق خارج الاشتراك في «كل التطبيقات»: البلاطة والاسم والوصف وزر طلب التفعيل من فريق المبيعات، بلا سعر.'),
  },
  args: { app: { appId: 'hr', labelKey: 'nav.hr', icon: 'i-lucide-users' }, canRequest: true, actionPending: false },
  render: args => ({ components: { LauncherLockedRow }, setup: () => ({ args }), template: '<div class="max-w-md"><LauncherLockedRow v-bind="args" /></div>' }),
} satisfies Meta<typeof LauncherLockedRow>

export default meta
type Story = StoryObj<typeof meta>

export const Manager: Story = { name: 'مسؤول الاشتراك (زر الطلب)' }
export const ReadOnly: Story = { name: 'بلا صلاحية (يُطلب من المسؤول)', args: { canRequest: false } }
export const ActionPending: Story = { name: 'قبل جاهزية الصفحة', args: { actionPending: true } }
