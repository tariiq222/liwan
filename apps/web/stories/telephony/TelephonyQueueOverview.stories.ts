import type { Meta, StoryObj } from '@storybook/vue3-vite'
import TelephonyQueueOverview from '../../app/components/telephony/TelephonyQueueOverview.vue'
import { storyContext } from '../support/context'

const queue = { queue: { id: 4, name: 'خدمة العملاء' }, state: 'ready' as const, measuredAt: '2026-12-12T08:00:00Z', waitingSeconds: [42, 18], activeCalls: [{ agent: { id: 8, name: 'سارة' }, connectedSeconds: 60 }] }
const meta = {
  title: 'Telephony/QueueOverview', component: TelephonyQueueOverview,
  parameters: { layout: 'padded', a11y: { test: 'error' }, ...storyContext('apps/web/app/pages/calls/agents.vue:113', 'قياسات الطوابير دون بيانات العملاء.') },
  args: { snapshot: { items: [queue], total: 1, cellState: 'ready' }, loading: false, error: false, now: Date.parse('2026-12-12T08:00:10Z') },
} satisfies Meta<typeof TelephonyQueueOverview>
export default meta
type Story = StoryObj<typeof meta>
export const Active: Story = {}
export const Empty: Story = { args: { snapshot: { items: [], total: 0, cellState: 'unknown' } } }
export const EmptyQueue: Story = { args: { snapshot: { items: [{ ...queue, waitingSeconds: [], activeCalls: [] }], total: 1, cellState: 'ready' } } }
export const Stale: Story = { args: { now: Date.parse('2026-12-12T08:01:00Z') } }
export const FailedRefresh: Story = { args: { error: true } }
export const Warming: Story = { args: { snapshot: { items: [{ ...queue, state: 'warming', measuredAt: null, waitingSeconds: null, activeCalls: null }], total: 1, cellState: 'unknown' } } }
