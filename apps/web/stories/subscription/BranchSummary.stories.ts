import type { Meta, StoryObj } from '@storybook/vue3-vite'
import BranchSummary from '../../app/components/subscription/BranchSummary.vue'
import { storyContext } from '../support/context'
import { branches } from './fixtures'
const meta = { title: 'Subscription/BranchSummary', component: BranchSummary, parameters: { layout: 'padded', ...storyContext('apps/web/app/pages/subscription/branches.vue:54') }, args: { summary: branches } } satisfies Meta<typeof BranchSummary>
export default meta
type Story = StoryObj<typeof meta>
export const Mixed: Story = {}
export const HeadquartersOnly: Story = { args: { summary: { ...branches, items: branches.items.slice(0, 1), total: 1, free_extra_used: 0, paid: 0 } } }
const covered = { ...branches, free_extra_allowed: 2, free_extra_used: 2, paid: 0, items: [branches.items[0]!, branches.items[1]!, { ...branches.items[2]!, billing: 'free_extra' as const, state: 'archived' as const, odoo_company_id: 3 }] }
export const ManagerWithRoom: Story = { args: { actions: true, summary: { ...covered, free_extra_used: 1 } } }
export const ManagerFull: Story = { args: { actions: true, summary: covered } }
export const ManagerWithPaidBranch: Story = { args: { actions: true } }
