import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import SalesDeliveryCard from '../../app/components/sales/settings/SalesDeliveryCard.vue'
import { storyContext } from '../support/context'
import { meWith, salesSettingsWithDelivery } from './salesFixtures'

const manage = http.get('/api/v1/me', () => HttpResponse.json(meWith(['sales.settings.manage', 'inventory.settings.manage'])))
const salesOnly = http.get('/api/v1/me', () => HttpResponse.json(meWith(['sales.settings.manage'])))
const save = http.patch('/api/v1/sales/settings', async ({ request }) => HttpResponse.json({ ...salesSettingsWithDelivery, ...await request.json() as object, revision: 4 }))
const openDeliveries = http.patch('/api/v1/sales/settings', () => HttpResponse.json({
  code: 'open_deliveries', message: 'Open deliveries exist', details: {
    items: [{ picking: { id: 31, name: 'WH/OUT/00007' }, product: { id: 5, name: 'زيت' } }, { picking: { id: 32, name: 'WH/OUT/00008' }, product: { id: 6, name: 'سكر' } }], hidden: 3,
  },
}, { status: 422 }))

const meta = {
  title: 'Sales/SalesDeliveryCard',
  component: SalesDeliveryCard,
  parameters: { layout: 'padded', ...storyContext('apps/web/app/pages/settings/apps/sales/index.vue:87', 'إعداد تسليم البضائع: هل يُنشئ الطلب المؤكد إذن تسليم من المخزون، وعلى أي كمية تُفوتر البضائع الجديدة.'), msw: { handlers: { api: [manage, save] } } },
  args: { settings: salesSettingsWithDelivery, canEdit: true, reloadSettings: async () => ({ ...salesSettingsWithDelivery, revision: 4 }) },
} satisfies Meta<typeof SalesDeliveryCard>
export default meta
type Story = StoryObj<typeof meta>

export const Editable: Story = { name: 'قابل للتعديل' }
export const Delivering: Story = { name: 'تسليم بإذن وفوترة على المسلّم', args: { settings: { ...salesSettingsWithDelivery, delivery_mode: 'picking', goods_invoice_policy_default: 'delivered' } } }
export const OpenDeliveries: Story = { name: 'إيقاف مرفوض لوجود أذونات مفتوحة', args: { settings: { ...salesSettingsWithDelivery, delivery_mode: 'picking' } }, parameters: { msw: { handlers: { api: [manage, openDeliveries] } } } }
export const NeedsInventoryRight: Story = { name: 'بلا صلاحية إعدادات المخزون', parameters: { msw: { handlers: { api: [salesOnly, save] } } } }
export const ViewOnly: Story = { name: 'للعرض فقط', args: { canEdit: false, settings: { ...salesSettingsWithDelivery, can_manage: false } } }
