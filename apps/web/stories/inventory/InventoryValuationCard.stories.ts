import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import InventoryValuationCard from '../../app/components/inventory/InventoryValuationCard.vue'
import { storyContext } from '../support/context'
import { inventorySettingsWithValuation, meWith, valuationState } from './inventoryFixtures'

const manage = http.get('/api/v1/me', () => HttpResponse.json(meWith(['inventory.settings.manage', 'finance.setup.manage'])))
const save = http.patch('/api/v1/inventory/settings', async ({ request }) => HttpResponse.json({ ...inventorySettingsWithValuation, ...await request.json() as object, revision: 4 }))
const inUse = http.patch('/api/v1/inventory/settings', () => HttpResponse.json({
  code: 'valuation_in_use', message: 'stock is held',
  details: { stock_on_hand: 12, open_period_moves: 38, unclosed_companies: 1, next_step: 'stock_closing' },
}, { status: 422 }))
const missing = http.patch('/api/v1/inventory/settings', () => HttpResponse.json({
  code: 'stock_accounts_missing', message: 'stock accounts missing', details: { missing: ['stock_journal', 'stock_variation_account'] },
}, { status: 422 }))

const meta = {
  title: 'Inventory/InventoryValuationCard',
  component: InventoryValuationCard,
  parameters: { layout: 'padded', ...storyContext('apps/web/app/pages/settings/apps/inventory/index.vue:79', 'إعداد تقييم المخزون: دوري أو لحظي، وطريقة التكلفة. يظهر فقط للمستأجر الذي عنده المالية، ويرفض التغيير ما دام في المخزون رصيد والدفاتر لم تُقفل.'), msw: { handlers: { api: [manage, save] } } },
  args: { settings: inventorySettingsWithValuation, state: valuationState, canEdit: true, reloadSettings: async () => ({ ...inventorySettingsWithValuation, revision: 4 }) },
} satisfies Meta<typeof InventoryValuationCard>
export default meta
type Story = StoryObj<typeof meta>

export const Editable: Story = { name: 'قابل للتعديل' }
export const RealTimeAverage: Story = { name: 'لحظي بمتوسط التكلفة', args: { settings: { ...inventorySettingsWithValuation, valuation: 'real_time', cost_method: 'average' } } }
export const NoDeliveries: Story = { name: 'التسليم غير مفعّل', args: { state: { ...valuationState, deliveries_enabled: false } } }
export const SwitchRefused: Story = { name: 'التغيير مرفوض مع رصيد قائم', parameters: { msw: { handlers: { api: [manage, inUse] } } } }
export const AccountsMissing: Story = { name: 'حسابات المخزون ناقصة', parameters: { msw: { handlers: { api: [manage, missing] } } } }
export const ViewOnly: Story = { name: 'للعرض فقط', args: { canEdit: false, settings: { ...inventorySettingsWithValuation, can_manage_valuation: false } } }
