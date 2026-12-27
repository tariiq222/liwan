import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import PurchaseReceiptCard from '../../app/components/purchase/settings/PurchaseReceiptCard.vue'
import { storyContext } from '../support/context'
import { meWith, purchaseSettings, PURCHASE_SETTINGS_CAPABILITIES } from './purchaseSettingsFixtures'

const manage = http.get('/api/v1/me', () => HttpResponse.json(meWith(PURCHASE_SETTINGS_CAPABILITIES)))
const save = http.patch('/api/v1/purchase/settings', async ({ request }) => HttpResponse.json({ ...purchaseSettings, ...await request.json() as object, revision: 4 }))
const conflict = http.patch('/api/v1/purchase/settings', () => HttpResponse.json({ code: 'conflict', message: 'Purchase settings changed; reload before saving' }, { status: 409 }))

const meta = {
  title: 'Purchase/PurchaseReceiptCard',
  component: PurchaseReceiptCard,
  parameters: { layout: 'padded', ...storyContext('apps/web/app/pages/settings/apps/purchase/index.vue:73'), msw: { handlers: { api: [manage, save] } } },
  args: { settings: purchaseSettings, canEdit: true, reloadSettings: async () => ({ ...purchaseSettings, revision: 4 }) },
} satisfies Meta<typeof PurchaseReceiptCard>
export default meta
type Story = StoryObj<typeof meta>

export const Manual: Story = { name: 'استلام يدوي' }
export const ViewOnly: Story = { name: 'للعرض فقط', args: { canEdit: false, settings: { ...purchaseSettings, can_manage: false } } }
export const Conflict: Story = { name: 'تعارض المراجعة', parameters: { msw: { handlers: { api: [manage, conflict] } } } }
