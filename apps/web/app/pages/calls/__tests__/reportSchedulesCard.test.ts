import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { loadShared, renderShared } from '@liwan/ui/test/helpers/renderShared'
import * as dateFormat from '@liwan/ui/app/utils/formatDate'
import ar from '../../../../i18n/locales/ar/telephony.json'
import en from '../../../../i18n/locales/en/telephony.json'

const fixture = { id: 5, name: 'Weekly service', frequency: 'weekly', time: '08:00', timezone: 'Asia/Riyadh', queue: null, recipients: [{ id: 7, name: 'Nora' }], active: false, nextRunAt: null, lastRunAt: null, lastStatus: 'partial' }
const table = Vue.defineComponent({
  props: ['rows', 'columns', 'caption', 'rowTo'],
  setup: (props, { slots }) => () => Vue.h('div', { 'data-row-to': typeof props.rowTo }, [
    Vue.h('p', props.caption),
    ...props.rows.flatMap((row: unknown) => [
      ...props.columns.map((column: { accessorKey: string }) => slots[`${column.accessorKey}-cell`]?.({ row: { original: row } })),
      slots['mobile-row']?.({ row }),
    ]),
  ]),
})
describe('scheduled report list', () => {
  it.each(['ar', 'en'] as const)('shows period, zone, paused and partial status in desktop/mobile rows in %s', async (locale) => {
    const messages = { ar, en }[locale]
    const t = (key: string) => key.split('.').reduce((value, part) => (value as Record<string, unknown>)?.[part], messages as unknown) as string || key
    const html = await renderShared(resolve(import.meta.dirname, '../../../components/telephony/TelephonyReportSchedulesCard.vue'), {}, {}, {
      globals: { useI18n: () => ({ t }), useRoute: () => ({ query: { from: '2026-11-01', queueId: '8' } }) },
      modules: { '@liwan/ui/app/utils/formatDate': dateFormat, '@/composables/telephony/useReportSchedules': { useReportScheduleAccess: () => Vue.ref(true), useReportScheduleViewAccess: () => Vue.ref(true), useReportSchedules: () => ({ data: Vue.ref({ items: [fixture], total: 1 }), isLoading: Vue.ref(false), error: Vue.ref(null) }) } },
      stubs: { SharedListCard: loadShared('ListCard'), SharedDataTable: table, SharedStatusBadge: Vue.defineComponent({ props: ['label'], setup: props => () => Vue.h('span', props.label) }) },
    })
    expect(html).toContain(t('telephony.schedules.period.weekly'))
    expect(html).toContain(t('telephony.schedules.paused'))
    expect(html).toContain(t('telephony.schedules.status.partial'))
    expect(html).toContain(t('telephony.schedules.noNextRun'))
    expect(html).toContain('Asia/Riyadh')
    expect(html.match(/Weekly service/g)).toHaveLength(2)
    expect(html).not.toContain('mailto:')
    expect(html).not.toContain('@example')
  })
})

describe('scheduled report list of a read-only telephony', () => {
  const link = Vue.defineComponent({ inheritAttrs: false, setup: (_, { slots }) => () => Vue.h('a', slots.default?.()) })
  const button = Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs }) => () => Vue.h('button', String(attrs.label)) })
  const render = (writable: boolean) => renderShared(resolve(import.meta.dirname, '../../../components/telephony/TelephonyReportSchedulesCard.vue'), {}, {}, {
    globals: { useI18n: () => ({ t: (key: string) => key }), useRoute: () => ({ query: {} }) },
    modules: { '@liwan/ui/app/utils/formatDate': dateFormat, '@/composables/telephony/useReportSchedules': { useReportScheduleAccess: () => Vue.ref(writable), useReportScheduleViewAccess: () => Vue.ref(true), useReportSchedules: () => ({ data: Vue.ref({ items: [fixture], total: 1 }), isLoading: Vue.ref(false), error: Vue.ref(null) }) } },
    stubs: { SharedListCard: loadShared('ListCard'), SharedDataTable: table, SharedStatusBadge: Vue.defineComponent({ render: () => null }), NuxtLink: link, UButton: button },
  })

  it('names each schedule without linking to its edit page and offers no create', async () => {
    const html = await render(false)
    expect(html.match(/Weekly service/g)).toHaveLength(2)
    expect(html).not.toContain('<a')
    expect(html).toContain('data-row-to="undefined"')
    expect(html).not.toContain('telephony.schedules.create')
  })

  it('links rows and names to the edit page while telephony is writable', async () => {
    const html = await render(true)
    expect(html.match(/<a>/g)).toHaveLength(2)
    expect(html).toContain('data-row-to="function"')
    expect(html).toContain('telephony.schedules.create')
  })
})

describe('scheduled report story authorization transport', () => {
  it.each([false, true])('serves a valid authenticated identity through MSW, forbidden=%s', async (forbidden) => {
    const { setupServer } = await import('msw/node')
    const { MeSchema } = await import('@liwan/contracts')
    const { reportScheduleHandlers } = await import('../../../../stories/settings/reportScheduleHandlers')
    vi.stubGlobal('location', new URL('http://localhost/iframe.html'))
    const handlers = reportScheduleHandlers({ forbidden }).msw.handlers.api
    const server = setupServer(...handlers)
    server.listen()
    try {
      const identity = MeSchema.parse(await (await fetch('http://localhost/api/v1/me')).json())
      expect(identity.capabilities.includes('telephony.use')).toBe(true)
      expect(identity.capabilities.includes('telephony.supervise')).toBe(!forbidden)
      expect(identity.platform?.readable_features).toContain('telephony.queues')
    } finally { server.close(); vi.unstubAllGlobals() }
  })
})

it('formats next delivery with Latin digits and the schedule timezone', async () => {
  const html = await renderShared(resolve(import.meta.dirname, '../../../components/telephony/TelephonyReportSchedulesCard.vue'), {}, {}, {
    globals: { useI18n: () => ({ t: (key: string) => key, d: () => 'Dec 14, 2026 5:00 AM' }), useRoute: () => ({ query: {} }) },
    modules: { '@liwan/ui/app/utils/formatDate': dateFormat, '@/composables/telephony/useReportSchedules': { useReportScheduleAccess: () => Vue.ref(true), useReportScheduleViewAccess: () => Vue.ref(true), useReportSchedules: () => ({ data: Vue.ref({ items: [{ ...fixture, active: true, nextRunAt: '2026-12-14T05:00:00Z' }], total: 1 }), isLoading: Vue.ref(false), error: Vue.ref(null) }) } },
    stubs: { SharedListCard: loadShared('ListCard'), SharedDataTable: table, SharedStatusBadge: Vue.defineComponent({ props: ['label'], setup: props => () => Vue.h('span', props.label) }) },
  })
  expect(html).toContain('14/12/2026 08:00')
  expect(html).not.toContain('Dec 14')
})
