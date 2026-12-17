import type { FinanceSchedule } from '@liwan/contracts'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { computed, createSSRApp, defineComponent, h, ref } from 'vue'
import { renderToString } from 'vue/server-renderer'
import FinanceScheduleSummary from '../FinanceScheduleSummary.vue'

const clearSchedule = vi.hoisted(() => vi.fn())
vi.mock('@/composables/finance/useFinanceRecurring', () => ({
  useClearFinanceSchedule: () => ({ mutateAsync: clearSchedule, isPending: ref(false) }),
}))

const scheduled: FinanceSchedule = {
  auto_post: 'monthly',
  until: '2027-06-30',
  origin_id: 14,
  author: { id: 7, name: 'سارة القحطاني' },
  held: null,
}

afterEach(() => {
  clearSchedule.mockReset()
  vi.unstubAllGlobals()
})

async function renderSummary(props: Record<string, unknown>) {
  vi.stubGlobal('ref', ref)
  vi.stubGlobal('computed', computed)
  vi.stubGlobal('useHydrated', () => ref(true))
  vi.stubGlobal('useI18n', () => ({ t: (key: string) => key }))

  const app = createSSRApp(FinanceScheduleSummary, {
    family: 'entries',
    recordId: 42,
    recordDate: '2026-12-31',
    schedule: scheduled,
    ...props,
  })
  const pass = defineComponent({ setup: (_, { slots }) => () => h('div', slots.default?.()) })
  app.component('SharedRecordSection', defineComponent({
    props: ['title'],
    setup: (p, { slots }) => () => h('section', { 'data-title': p.title }, slots.default?.()),
  }))
    .component('SharedPropertyRow', defineComponent({
      props: ['label', 'value'],
      setup: (p, { slots }) => () => h('div', [h('dt', p.label), h('dd', slots.default ? slots.default() : String(p.value ?? ''))]),
    }))
    .component('SharedStatusBadge', defineComponent({
      props: ['label', 'tone'],
      setup: p => () => h('span', { 'data-tone': p.tone }, p.label),
    }))
    .component('SharedInlineConfirm', pass)
    .component('UAlert', defineComponent({
      props: ['title', 'description'],
      setup: p => () => h('div', { 'data-alert': p.title }, `${p.title} ${p.description ?? ''}`),
    }))
    .component('UButton', defineComponent({
      props: ['label', 'disabled'],
      setup: p => () => h('button', { disabled: p.disabled }, p.label),
    }))
    .component('NuxtLink', defineComponent({
      props: ['to'],
      setup: (p, { slots }) => () => h('a', { href: typeof p.to === 'string' ? p.to : '' }, slots.default?.()),
    }))
  return await renderToString(app)
}

describe('FinanceScheduleSummary', () => {
  it('renders nothing when unscheduled and neither schedule nor unschedule is offered', async () => {
    const html = await renderSummary({
      schedule: { auto_post: 'no', until: null, origin_id: null, author: null, held: null },
      offersSchedule: false,
      offersUnschedule: false,
    })
    expect(html).toBe('<!---->')
  })

  it('renders schedule frequency, author, origin link, and held reason with next step', async () => {
    const html = await renderSummary({
      schedule: { ...scheduled, held: { reason: 'period_locked' } },
      scheduleTo: '/finance/accounting/entries/42/schedule',
      originTo: '/finance/accounting/entries/14',
      canSchedule: true,
      offersSchedule: true,
      canUnschedule: true,
      offersUnschedule: true,
    })
    expect(html).toContain('finance.recurring.status.held')
    expect(html).toContain('finance.recurring.holdReasons.period_locked')
    expect(html).toContain('finance.recurring.holdNextStep.period_locked')
    expect(html).toContain('finance.recurring.frequency.monthly')
    expect(html).toContain('سارة القحطاني')
    expect(html).toContain('#14')
    expect(html).toContain('finance.recurring.schedule.edit')
    expect(html).toContain('finance.recurring.schedule.stop')
  })

  it('shows blocked reason when schedule action is offered but refused', async () => {
    const html = await renderSummary({
      schedule: { auto_post: 'no', until: null, origin_id: null, author: null, held: null },
      canSchedule: false,
      offersSchedule: true,
      scheduleBlockedReason: 'module_disabled',
    })
    expect(html).toContain('finance.actionBlocked.module_disabled')
  })
})
