import type { Meta, StoryObj } from '@storybook/vue3-vite'
import InventoryClosingPreview from '../../app/components/inventory/InventoryClosingPreview.vue'
import { storyContext } from '../support/context'
import { closingPreview } from './inventoryFixtures'

const meta = {
  title: 'Inventory/InventoryClosingPreview',
  component: InventoryClosingPreview,
  parameters: { layout: 'padded', ...storyContext('apps/web/app/pages/inventory/valuation.vue:58', 'معاينة قيد إقفال المخزون: الإجماليان وسطر لكل حساب، وما يمنع الترحيل إن وُجد.') },
  args: { preview: closingPreview },
} satisfies Meta<typeof InventoryClosingPreview>
export default meta
type Story = StoryObj<typeof meta>

export const WithLines: Story = { name: 'قيد جاهز للترحيل' }
export const Loading: Story = { name: 'قيد التحديث', args: { loading: true } }
export const NothingToClose: Story = { name: 'لا شيء للإقفال', args: { preview: { ...closingPreview, lines: [], totals: { debit: 0, credit: 0 }, blockers: ['nothing_to_close'] } } }
export const Blocked: Story = { name: 'الفترة مقفلة', args: { preview: { ...closingPreview, blockers: ['period_locked', 'stock_accounts_missing'] } } }
