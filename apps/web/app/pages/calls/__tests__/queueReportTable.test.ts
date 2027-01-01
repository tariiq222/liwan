import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import { loadShared, renderShared } from '@liwan/ui/test/helpers/renderShared'
import ar from '../../../../i18n/locales/ar/telephony.json'
import en from '../../../../i18n/locales/en/telephony.json'

const metrics = { total: 3, answered: 2, abandoned: 1, other: 0, waitSeconds: 15, waitCount: 3, averageWaitSeconds: 5, talkSeconds: 40, talkCount: 1, averageTalkSeconds: 40, handleSeconds: 50, averageHandleSeconds: 50, recordingsAvailable: null }
const tableFile = resolve(import.meta.dirname, '../../../components/telephony/TelephonyQueueReportTable.vue')
const table = Vue.defineComponent({
  props: ['rows', 'columns', 'caption'],
  setup: (props, { slots }) => () => Vue.h('div', [
    Vue.h('p', props.caption),
    ...props.rows.flatMap((row: unknown) => [
      ...props.columns.map((column: { accessorKey: string }) => slots[`${column.accessorKey}-cell`]?.({ row: { original: row } })),
      slots['mobile-row']?.({ row }),
    ]),
  ]),
})

describe('queue report presentation', () => {
  it.each(['ar', 'en'] as const)('shows authorized aggregate figures and measured denominators in %s without links', async (locale) => {
    const messages = { ar, en }[locale]
    const t = (key: string, params: Record<string, unknown> = {}) => {
      const text = key.split('.').reduce((value, part) => (value as Record<string, unknown>)?.[part], messages as unknown) as string
      return (text || key).replace('{count}', String(params.count ?? ''))
    }
    const html = await renderShared(tableFile, { rows: [{ key: '1', name: 'خدمة العملاء', ...metrics }], title: t('telephony.reports.byQueue') }, {}, {
      globals: { useI18n: () => ({ t, n: (value: number) => String(value) }) },
      stubs: { SharedListCard: loadShared('ListCard'), SharedDataTable: table },
    })
    expect(html).toContain(t('telephony.reports.byQueue'))
    expect(html).toContain(t('telephony.reports.unavailable'))
    expect(html).toContain(t('telephony.reports.denominator', { count: 3 }))
    expect(html).toContain(t('telephony.reports.denominator', { count: 1 }))
    expect(html).toContain('dir="ltr"')
    expect(html).not.toContain('href=')
  })
})
