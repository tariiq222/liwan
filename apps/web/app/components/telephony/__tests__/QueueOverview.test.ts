import { createSSRApp, defineComponent, h, computed, ref } from 'vue'
import { renderToString } from '@vue/server-renderer'
import { describe, expect, it, vi } from 'vitest'
import QueueOverview from '../TelephonyQueueOverview.vue'
import type { TelephonySupervision } from '@liwan/contracts'

const row = { queue: { id: 1, name: 'Support' }, state: 'ready' as const, measuredAt: '2026-12-12T08:00:00Z', waitingSeconds: [20, 4], activeCalls: [{ agent: { id: 2, name: 'Agent Sam' }, connectedSeconds: 60 }] }
const snapshot: TelephonySupervision = { items: [row], total: 1, cellState: 'ready' }

async function render(data: TelephonySupervision | null = snapshot, error = false, now = Date.parse('2026-12-12T08:00:10Z')) {
  vi.stubGlobal('computed', computed)
  vi.stubGlobal('useHydrated', () => ref(true))
  vi.stubGlobal('useI18n', () => ({ t: (key: string, params?: Record<string, unknown>) => `${key}${params ? ` ${JSON.stringify(params)}` : ''}` }))
  const app = createSSRApp(QueueOverview, { snapshot: data ?? undefined, error, now, loading: false })
  const wrap = defineComponent({ setup: (_, { slots }) => () => h('section', [slots.default?.(), slots.actions?.(), slots.footer?.()]) })
  app.component('SharedRecordSection', wrap)
  app.component('SharedSubCard', wrap)
  app.component('SharedListCard', wrap)
  app.component('SharedStatusBadge', defineComponent({ props: ['label'], setup: props => () => h('span', props.label) }))
  for (const name of ['UAlert', 'SharedEmptyState']) app.component(name, defineComponent({ props: ['title', 'description'], setup: props => () => h('p', `${props.title} ${props.description ?? ''}`) }))
  app.component('UButton', defineComponent({ props: ['label', 'disabled'], setup: props => () => h('button', { disabled: props.disabled }, props.label) }))
  app.component('USkeleton', defineComponent({ setup: () => () => h('p', 'loading') }))
  return renderToString(app)
}

describe('company queue overview', () => {
  it('groups anonymous waiting durations and connected agents under the queue label', async () => {
    const html = await render()
    expect(html).toContain('Support')
    expect(html).toContain('Agent Sam')
    expect(html).toContain('telephony.supervision.waiting')
    expect(html).toContain('telephony.supervision.active')
    expect(html).toContain('telephony.supervision.measuredAt')
    expect(html).toContain('20')
  })
  it('masks counts and agent details when a refetch fails or a snapshot grows stale', async () => {
    for (const html of [await render(snapshot, true), await render(snapshot, false, Date.parse('2026-12-12T08:01:00Z'))]) {
      expect(html).not.toContain('Agent Sam')
      expect(html).toContain('telephony.supervision.retry')
      expect(html).toContain('Support')
    }
  })
  it('distinguishes an empty queue from no configured queues and a failed initial read', async () => {
    expect(await render({ ...snapshot, items: [{ ...row, activeCalls: [], waitingSeconds: [] }] })).toContain('telephony.supervision.noCalls')
    expect(await render({ items: [], total: 0, cellState: 'unknown' })).toContain('telephony.supervision.empty')
    expect(await render(null, true)).toContain('telephony.supervision.loadFailed')
  })
})
