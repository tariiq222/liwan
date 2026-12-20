import type { InboxCostReport } from '@liwan/contracts'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { computed, createSSRApp, defineComponent, h, ref } from 'vue'
import { renderToString } from 'vue/server-renderer'
import InboxCostCharts from '../InboxCostCharts.vue'

vi.mock('../InboxChartPanel.vue', () => ({
  default: defineComponent({
    props: ['testId', 'title', 'chart'],
    setup: props => () => h('div', {
      'data-testid': props.testId,
      'data-title': props.title,
      'data-series': props.chart?.series?.[0]?.label ?? '',
    }),
  }),
}))

afterEach(() => vi.unstubAllGlobals())

const report = (currency: string | null): InboxCostReport => ({
  from: '2026-10-01',
  to: '2026-10-02',
  granularity: 'day',
  currency,
  totals: { volume: 10, paid_volume: 10, free_volume: 0, cost: 43.35 },
  by_category: [{ category: 'marketing', type: 'regular', volume: 10, cost: 43.35 }],
  by_country: [],
  series: [{ start: '2026-10-01', volume: 10, paid_volume: 10, cost: 43.35 }],
  channels: [],
})

async function render(currency: string | null, localeValue: string) {
  vi.stubGlobal('computed', computed)
  vi.stubGlobal('useI18n', () => ({ t: (key: string) => key, locale: ref(localeValue) }))
  const app = createSSRApp(InboxCostCharts, { report: report(currency) } as never)
  return renderToString(app)
}

describe('InboxCostCharts', () => {
  it('uses the localized currency label for SAR in daily title and series, and keeps other codes unchanged', async () => {
    const arSar = await render('SAR', 'ar')
    expect(arSar).toContain('data-title="inbox.reports.costs.charts.daily.title (ر.س)"')
    expect(arSar).toContain('data-series="inbox.reports.costs.charts.daily.series (ر.س)"')

    const enSar = await render('SAR', 'en')
    expect(enSar).toContain('data-title="inbox.reports.costs.charts.daily.title (SAR)"')
    expect(enSar).toContain('data-series="inbox.reports.costs.charts.daily.series (SAR)"')

    const arUsd = await render('USD', 'ar')
    expect(arUsd).toContain('data-title="inbox.reports.costs.charts.daily.title (USD)"')
    expect(arUsd).toContain('data-series="inbox.reports.costs.charts.daily.series (USD)"')

    const none = await render(null, 'ar')
    expect(none).toContain('data-title="inbox.reports.costs.charts.daily.title"')
    expect(none).toContain('data-series="inbox.reports.costs.charts.daily.series"')
  })
})
