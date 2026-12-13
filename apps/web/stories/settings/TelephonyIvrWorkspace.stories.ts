import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import { MeSchema, TelephonyIvrWriteSchema, type TelephonyIvr } from '@liwan/contracts'
import SharedSettingsPage from '@liwan/ui/app/components/shared/layout/SettingsPage.vue'
import TelephonyIvrWorkspace from '../../app/components/telephony/TelephonyIvrWorkspace.vue'
import { shellMe } from '../fixtures/shell'
import { storyContext } from '../support/context'
import { ivrHours, ivrLines, ivrNestedConfig, ivrPrompts } from './telephonyIvrFixtures'
import { telephonyQueues } from './telephonyHandlers'

/** Story-only transport for the actual routed page, including revisioned save and activation. */
function workspaceTransport(scenario: { pending?: boolean; forbidden?: boolean; failure?: boolean; conflict?: boolean } = {}) {
  let state: TelephonyIvr = { revision: 6, draft: structuredClone(ivrNestedConfig), active: structuredClone(ivrNestedConfig), pending: Boolean(scenario.pending) }
  const me = MeSchema.parse({ ...shellMe, capabilities: scenario.forbidden ? ['telephony.use'] : ['telephony.use', 'telephony.manage'], home_capabilities: ['telephony.use', 'telephony.manage'], modules: ['liwan_telephony'], platform: { ...shellMe.platform, readable_features: ['telephony.enabled', 'telephony.ivr', 'telephony.queues'], writable_features: ['telephony.enabled', 'telephony.ivr', 'telephony.queues'] } })
  const list = <T>(items: T[]) => ({ items, total: items.length })
  return { msw: { handlers: { api: [
    http.get('/api/v1/me', () => HttpResponse.json(me)),
    http.get('/api/v1/telephony/ivr', () => scenario.failure ? HttpResponse.json({ code: 'unavailable', message: 'تعذّر تحميل إعدادات الرد الآلي' }, { status: 503 }) : HttpResponse.json(state)),
    http.put('/api/v1/telephony/ivr', async ({ request }) => {
      const parsed = TelephonyIvrWriteSchema.safeParse(await request.json())
      if (!parsed.success) return HttpResponse.json({ code: 'invalid', message: 'راجع إعدادات القوائم' }, { status: 422 })
      if (scenario.conflict || parsed.data.revision !== state.revision) return HttpResponse.json({ code: 'conflict', message: 'تغيّرت الإعدادات. أعد تحميل النسخة الحالية.' }, { status: 409 })
      state = { ...state, revision: state.revision + 1, draft: parsed.data.draft }
      return HttpResponse.json(state)
    }),
    http.post('/api/v1/telephony/ivr/activate', () => { state = { ...state, active: structuredClone(state.draft), pending: false }; return HttpResponse.json(state) }),
    http.get('/api/v1/telephony/prompts', () => HttpResponse.json(list(ivrPrompts))),
    http.get('/api/v1/telephony/prompts/:id/preview', () => HttpResponse.json({ contentBase64: 'UklGRiQAAABXQVZFZm10IBAAAAABAAEAQB8AAEAfAAABAAgAZGF0YQAAAAA=' })),
    http.get('/api/v1/telephony/lines', () => HttpResponse.json(list(ivrLines))),
    http.get('/api/v1/telephony/business-hours', () => HttpResponse.json(ivrHours)),
    http.get('/api/v1/telephony/extensions', () => HttpResponse.json(list([{ id: 9, number: '1009', active: true, user: { id: 7, name: 'أحمد السالم' } }]))),
    http.get('/api/v1/telephony/queues', () => HttpResponse.json(list(telephonyQueues))),
  ] } } }
}
const meta = {
  title: 'Settings/TelephonyIvrWorkspace', component: TelephonyIvrWorkspace,
  parameters: { layout: 'fullscreen', a11y: { test: 'error' }, ...storyContext('apps/web/app/pages/settings/apps/telephony/ivr.vue:7', 'صفحة الرد الآلي الفعلية كاملة، بمخطط متفرّع ومسودة محفوظة وتفعيل ومحاكاة وتسجيلات.') },
  render: () => ({ components: { TelephonyIvrWorkspace, SharedSettingsPage }, template: '<div class="p-4 md:p-6"><main class="liwan-shell-main"><SharedSettingsPage><TelephonyIvrWorkspace /></SharedSettingsPage></main></div>' }),
} satisfies Meta<typeof TelephonyIvrWorkspace>
export default meta
type Story = StoryObj<typeof meta>
export const FiveLevels: Story = { name: 'مساحة العمل الكاملة · خمس قوائم', parameters: workspaceTransport() }
export const Pending: Story = { name: 'المزامنة قيد الانتظار', parameters: workspaceTransport({ pending: true }) }
export const Conflict: Story = { name: 'تعارض عند حفظ مسودة', parameters: workspaceTransport({ conflict: true }) }
export const Forbidden: Story = { name: 'دون صلاحية الإدارة', parameters: workspaceTransport({ forbidden: true }) }
export const LoadFailed: Story = { name: 'تعذّر تحميل إعدادات الرد الآلي', parameters: workspaceTransport({ failure: true }) }
