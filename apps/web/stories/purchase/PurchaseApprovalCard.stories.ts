import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import PurchaseApprovalCard from '../../app/components/purchase/settings/PurchaseApprovalCard.vue'
import { me } from '../fixtures/pmo'
import { storyContext } from '../support/context'
import { meWith, purchaseSettings, purchaseSettingsReady, PURCHASE_SETTINGS_CAPABILITIES } from './purchaseSettingsFixtures'

const manage = http.get('/api/v1/me', () => HttpResponse.json(meWith(PURCHASE_SETTINGS_CAPABILITIES)))
const save = http.patch('/api/v1/purchase/settings', async ({ request }) => HttpResponse.json({ ...purchaseSettings, ...await request.json() as object, revision: 4 }))
const conflict = http.patch('/api/v1/purchase/settings', () => HttpResponse.json({ code: 'conflict', message: 'Purchase settings changed; reload before saving' }, { status: 409 }))
const processMissing = http.patch('/api/v1/purchase/settings', () => HttpResponse.json({ code: 'approval_process_missing', field: 'order_approval', message: 'No approval process is published', details: { companies: [{ id: 41, name: 'فرع جدة' }, { id: 42, name: 'فرع الدمام' }] } }, { status: 422 }))
const createProcess = http.post('/api/v1/purchase/settings/approval/default-process', () => HttpResponse.json(purchaseSettingsReady))

const meta = {
  title: 'Purchase/PurchaseApprovalCard',
  component: PurchaseApprovalCard,
  parameters: { layout: 'padded', ...storyContext('apps/web/app/pages/settings/apps/purchase/index.vue:72'), msw: { handlers: { api: [manage, save, createProcess] } } },
  args: { settings: purchaseSettings, canEdit: true, reloadSettings: async () => ({ ...purchaseSettings, revision: 4 }) },
} satisfies Meta<typeof PurchaseApprovalCard>
export default meta
type Story = StoryObj<typeof meta>

export const NoProcess: Story = { name: 'بلا عملية اعتماد' }
export const AboveThresholdReady: Story = { name: 'اعتماد فوق حد وعملية جاهزة', args: { settings: purchaseSettingsReady } }
export const ProcessNotReady: Story = { name: 'عملية غير جاهزة', args: { settings: { ...purchaseSettingsReady, approval: { process: { id: 7, name: 'اعتماد أوامر الشراء' }, ready: false, blocked_companies: [{ id: me.company.id, name: me.company.name, reason: 'no_approver' }] } } } }
export const BranchesBlocked: Story = { name: 'فروع تمنع التفعيل', args: { settings: { ...purchaseSettings, approval: { ...purchaseSettingsReady.approval, blocked_companies: [{ id: 41, name: 'فرع جدة', reason: 'no_process' }, { id: 42, name: 'فرع الدمام', reason: 'no_approver' }] } } } }
export const NotEveryCompanyManager: Story = { name: 'لا يدير كل الفروع', args: { settings: { ...purchaseSettingsReady, approval: { ...purchaseSettingsReady.approval, blocked_companies: null } } } }
export const ViewOnly: Story = { name: 'للعرض فقط', args: { canEdit: false, settings: { ...purchaseSettingsReady, approval: { ...purchaseSettingsReady.approval, blocked_companies: null }, can_manage: false } } }
export const ProcessMissingRefusal: Story = { name: 'رفض: لا توجد عملية منشورة', parameters: { msw: { handlers: { api: [manage, processMissing] } } } }
export const Conflict: Story = { name: 'تعارض المراجعة', parameters: { msw: { handlers: { api: [manage, conflict] } } } }
