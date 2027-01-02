import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import AiSheet from '../../app/components/ai/AiSheet.vue'
import { __getRouter } from '../../.storybook/nuxt-shims'
import { assistantShellHandlers } from '../shell/assistantSheetStub'
import { storyContext } from '../support/context'

const recentRuns = [
  { run_id: 'r_1', title: 'ما مهامي المتأخرة؟', status: 'done', updated_at: new Date().toISOString(), archived: false },
  { run_id: 'r_2', title: 'جهّز مشروع بوابة العملاء', status: 'waiting_user', updated_at: new Date(Date.now() - 3_600_000).toISOString(), archived: false },
]

// The docked AI side panel body at its real width: slim switcher bar, compact thread, and composer carrying the live page context chip.
const meta = {
  title: 'Ai/Sheet',
  component: AiSheet,
  parameters: {
    layout: 'centered',
    a11y: { test: 'error' },
    msw: {
      handlers: {
        api: [
          http.get('/api/ai/runs', () => HttpResponse.json({ items: recentRuns, total: recentRuns.length })),
          ...assistantShellHandlers,
        ],
      },
    },
    ...storyContext('apps/web/app/modules/ai/manifest.ts:18', 'محتوى القائمة الجانبية للمساعد: مبدّل المحادثات الأخيرة، المحادثة المضغوطة، وصندوق الإرسال مع سياق الصفحة.'),
  },
  loaders: [async () => { await __getRouter()!.replace('/tasks'); return {} }],
  render: () => ({
    components: { AiSheet },
    template: '<div class="flex h-[40rem] w-[380px] max-w-[calc(100vw_-_2rem)] flex-col overflow-hidden rounded-card border border-default bg-default"><AiSheet /></div>',
  }),
} satisfies Meta<typeof AiSheet>
export default meta
type Story = StoryObj<typeof meta>

export const Empty: Story = { name: 'محادثة جديدة' }
