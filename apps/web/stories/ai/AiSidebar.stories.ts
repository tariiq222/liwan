import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import AiSidebar from '../../app/components/ai/AiSidebar.vue'
import { assistantShellHandlers } from '../shell/assistantSheetStub'
import { storyContext } from '../support/context'

const now = Date.now()
const hoursAgo = (hours: number) => new Date(now - hours * 3_600_000).toISOString()
const runs = [
  { run_id: 'r_1', title: 'ما مهامي المتأخرة؟', status: 'done', updated_at: hoursAgo(0.2), archived: false },
  { run_id: 'r_2', title: 'جهّز لي مشروع بوابة العملاء', status: 'waiting_user', updated_at: hoursAgo(30), archived: false },
]
const archivedRuns = [
  { run_id: 'r_8', title: 'ملخص اجتماع الإطلاق', status: 'done', updated_at: hoursAgo(24 * 12), archived: true },
]

// The unified Mode 2 AI sidebar rendered at full desktop widths (>= 1100px) on `/ai` and `/ai/memory`.
const meta = {
  title: 'Ai/Sidebar',
  component: AiSidebar,
  parameters: {
    layout: 'fullscreen',
    a11y: { test: 'error' },
    msw: {
      handlers: {
        api: [
          http.get('/api/ai/runs', ({ request }) => {
            const rows = new URL(request.url).searchParams.get('archived') === 'true' ? archivedRuns : runs
            return HttpResponse.json({ items: rows, total: rows.length })
          }),
          http.get('/api/ai/memory', () => HttpResponse.json({ items: [{ id: 1, content: 'ملخصات قصيرة', created_at: hoursAgo(48) }], total: 1 })),
          ...assistantShellHandlers,
        ],
      },
    },
    ...storyContext('apps/web/app/modules/ai/manifest.ts:19', 'الشريط الجانبي الموحّد لمساحة ليوان AI على سطح المكتب (>= 1100px): المحادثات الأخيرة مع تذييل التطبيقات وذاكرتي والمؤرشفة.'),
  },
  render: () => ({
    components: { AiSidebar },
    template: '<div class="relative min-h-screen bg-default"><AiSidebar /></div>',
  }),
} satisfies Meta<typeof AiSidebar>
export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = { name: 'الشريط الجانبي الموحّد' }
