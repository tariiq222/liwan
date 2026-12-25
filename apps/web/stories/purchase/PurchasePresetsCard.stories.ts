import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import PurchasePresetsCard from '../../app/components/purchase/settings/PurchasePresetsCard.vue'
import { storyContext } from '../support/context'
import { meWith, purchasePresets, purchaseSettings, PURCHASE_SETTINGS_CAPABILITIES } from './purchaseSettingsFixtures'

const manage = http.get('/api/v1/me', () => HttpResponse.json(meWith(PURCHASE_SETTINGS_CAPABILITIES)))
const list = http.get('/api/v1/purchase/settings/presets', () => HttpResponse.json({ items: purchasePresets, total: purchasePresets.length }))
const save = http.patch('/api/v1/purchase/settings', async ({ request }) => HttpResponse.json({ ...purchaseSettings, ...await request.json() as object, revision: 4 }))
const conflict = http.patch('/api/v1/purchase/settings', () => HttpResponse.json({ code: 'conflict', message: 'Purchase settings changed; reload before saving' }, { status: 409 }))

const meta = {
  title: 'Purchase/PurchasePresetsCard',
  component: PurchasePresetsCard,
  parameters: { layout: 'padded', ...storyContext('apps/web/app/pages/settings/apps/purchase/index.vue:76', 'قوالب الإعدادات حسب القطاع: اختر قالبًا لترى الإعدادات التي سيغيّرها، ثم أكّد التطبيق. لا تظهر البطاقة ما دامت قائمة القوالب فارغة.'), msw: { handlers: { api: [manage, list, save] } } },
  args: { settings: purchaseSettings, presets: purchasePresets, canEdit: true, reloadSettings: async () => ({ ...purchaseSettings, revision: 4 }), reloadPresets: async () => undefined },
} satisfies Meta<typeof PurchasePresetsCard>
export default meta
type Story = StoryObj<typeof meta>

export const Choose: Story = { name: 'اختيار قالب' }
export const Current: Story = { name: 'قالب مطابق للإعدادات', args: { presets: purchasePresets.map(preset => ({ ...preset, matches: preset.key === 'services' })) } }
export const ViewOnly: Story = { name: 'للعرض فقط', args: { canEdit: false, settings: { ...purchaseSettings, can_manage: false } } }
export const Conflict: Story = { name: 'تعارض المراجعة', parameters: { msw: { handlers: { api: [manage, list, conflict] } } } }
