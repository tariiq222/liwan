import type { Meta, StoryObj } from '@storybook/vue3-vite'
import PayOutcome from '../../app/components/payments/PayOutcome.vue'
import { storyContext } from '../support/context'

const meta = {
  title: 'Payments/PayOutcome',
  component: PayOutcome,
  parameters: {
    layout: 'padded',
    ...storyContext('apps/web/app/pages/pay/[kind]/[id]/status.vue:30', 'ما يراه الدافع العائد من البوابة.'),
  },
  args: { kind: 'invoice', view: 'confirming', fetching: false, payTo: '/pay/invoice/2?access_token=tok-2' },
} satisfies Meta<typeof PayOutcome>
export default meta
type Story = StoryObj<typeof meta>

export const Confirming: Story = {}
export const Paid: Story = { args: { view: 'paid' } }
export const Covered: Story = { args: { view: 'covered' } }
export const Processing: Story = { args: { view: 'processing' } }
export const UnderReview: Story = { args: { kind: 'order', view: 'underReview' } }
export const NotPaid: Story = { args: { view: 'notPaid' } }
export const NotPayable: Story = { args: { view: 'notPayable' } }
