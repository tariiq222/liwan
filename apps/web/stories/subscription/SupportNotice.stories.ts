import type { Meta, StoryObj } from '@storybook/vue3-vite'
import SupportNotice from '../../app/components/subscription/SupportNotice.vue'
import { storyContext } from '../support/context'
const meta = { title: 'Subscription/SupportNotice', component: SupportNotice, parameters: { layout: 'padded', ...storyContext('apps/web/app/pages/subscription/index.vue:127') } } satisfies Meta<typeof SupportNotice>
export default meta
type Story = StoryObj<typeof meta>
export const Default: Story = {}
