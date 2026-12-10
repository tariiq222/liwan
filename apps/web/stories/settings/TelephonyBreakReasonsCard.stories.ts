import type { Meta, StoryObj } from '@storybook/vue3-vite'
import TelephonyBreakReasonsCard from '../../app/components/telephony/TelephonyBreakReasonsCard.vue'
import { storyContext } from '../support/context'
import { telephonyHandlers } from './telephonyHandlers'

const meta = {
  title: 'Settings/TelephonyBreakReasonsCard', component: TelephonyBreakReasonsCard,
  parameters: { layout: 'padded', a11y: { test: 'error' }, ...storyContext('apps/web/app/pages/settings/apps/telephony.vue:36', 'قائمة أسباب الاستراحة.') },
  args: { id: 'breakReasons', canEdit: true },
  render: args => ({ components: { TelephonyBreakReasonsCard }, setup: () => ({ args }), template: '<div class="max-w-4xl"><TelephonyBreakReasonsCard v-bind="args" /></div>' }),
} satisfies Meta<typeof TelephonyBreakReasonsCard>
export default meta
type Story = StoryObj<typeof meta>

export const Reasons: Story = { name: 'أسباب', parameters: telephonyHandlers() }
export const Empty: Story = { name: 'لا أسباب', parameters: telephonyHandlers({ breakReasons: [] }) }
export const ReadOnly: Story = { name: 'عرض فقط', args: { canEdit: false }, parameters: telephonyHandlers() }
