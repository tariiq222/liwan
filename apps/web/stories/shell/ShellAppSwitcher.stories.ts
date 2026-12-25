import type { Meta, StoryObj } from '@storybook/vue3-vite'
import ShellAppSwitcher from '@liwan/ui/app/components/shell/ShellAppSwitcher.vue'
import { storyContext } from '../support/context'

import { switchGroups } from '../fixtures/shell'

const meta = {
  title: 'Shell/ShellAppSwitcher',
  component: ShellAppSwitcher,
  parameters: storyContext('apps/web/app/components/shell/AppSidebar.vue:110'),
  args: { app: { id: 'crm', label: 'إدارة العملاء', icon: 'i-lucide-target' }, groups: switchGroups, menuLabel: 'تبديل التطبيق' },
  render: args => ({ components: { ShellAppSwitcher }, setup: () => ({ args }), template: '<div class="liwan-shell" style="width: 264px; padding: 18px 14px"><ShellAppSwitcher v-bind="args" /></div>' }),
} satisfies Meta<typeof ShellAppSwitcher>
export default meta
type Story = StoryObj<typeof meta>

export const Switcher: Story = { name: 'كتلة التطبيق مع قائمة التبديل' }
export const Drawer: Story = { name: 'شبكة التطبيقات في الدرج', args: { drawer: { all: `الكل (${switchGroups.flatMap(group => group.items).length})`, collapse: 'طيّ القائمة', sections: 'أقسام التطبيق' } } }
export const NoApplications: Story = { name: 'بلا تطبيقات مثبّتة', args: { groups: [] } }
