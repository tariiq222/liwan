import { describe, expect, it } from 'vitest'
import { defineComponent, h } from 'vue'
import { loadShared, renderShared } from '../../../../../test/helpers/renderShared'

// SharedProgress is the real component over a UProgress stand-in that renders the progressbar semantics the library gives it.
const UProgress = defineComponent({
  inheritAttrs: false,
  props: { modelValue: Number, size: String, color: String },
  setup(props) { return () => h('div', { role: 'progressbar', 'aria-valuenow': props.modelValue, style: `width:${props.modelValue}%`, 'data-color': props.color }) },
})
const render = (props: Record<string, unknown>) => renderShared('MetricTile', { label: 'Overdue', value: 18, icon: 'i-lucide-circle-alert', ...props }, {}, {
  stubs: {
    UCard: { inheritAttrs: false, props: { ui: Object }, template: '<div v-bind=\"$attrs\" :data-body=\"ui && ui.body\"><slot /></div>' },
    UProgress,
    SharedProgress: loadShared('Progress'),
  },
})

describe('SharedMetricTile', () => {
  it('keeps the default density and a neutral chip', async () => {
    const html = await render({})
    expect(html).toContain('data-density="default"')
    expect(html).toContain('bg-elevated text-primary')
    expect(html).not.toContain('order-last')
  })

  it('compact stacks label + 32px chip on the top row over the figure with dense vertical padding', async () => {
    const html = await render({ density: 'compact', tone: 'success', hint: 'Confirmed' })
    expect(html).toContain('data-density="compact"')
    expect(html).toContain('flex h-full w-full min-w-0 flex-col gap-2')
    expect(html).not.toContain('flex-col justify-between')
    expect(html).toContain('text-xs font-semibold leading-5 text-toned')
    expect(html).toContain('hidden shrink-0 items-center justify-center sm:flex')
    expect(html).toContain('size-8')
    expect(html).toContain('rounded-control')
    expect(html).toContain('text-(length:--liwan-fs-figure)')
    expect(html).toContain('bg-status-success-soft text-status-success-foreground')
    expect(html).toContain('px-(--liwan-card-pad-dense) py-3.5')
    expect(html).toContain('Confirmed')
  })

  it('compact places hint below the figure when progress is present', async () => {
    const html = await render({ density: 'compact', tone: 'success', hint: '50% done', progress: 50 })
    expect(html.indexOf('50% done')).toBeGreaterThan(html.indexOf('18'))
    expect(html.indexOf('role="progressbar"')).toBeGreaterThan(html.indexOf('50% done'))
  })

  it('compact draws the neutral tone as the application tile, and the status tones as soft chips', async () => {
    expect(await render({ density: 'compact' })).toContain('liwan-app-tile liwan-app-tile-md')
    expect(await render({ density: 'compact', tone: 'warning' })).not.toContain('liwan-app-tile')
    expect(await render({})).not.toContain('liwan-app-tile')
  })

  it('lets a currency code wrap under its amount', async () => {
    const html = await render({ density: 'compact', value: '1,604,300.00\u00A0SAR' })
    expect(html).toContain('1,604,300.00 SAR')
    expect(html).not.toContain('\u00A0SAR')
  })

  it('draws a clamped progress bar in the tone colour, and none when undefined', async () => {
    const half = await render({ density: 'compact', tone: 'success', progress: 50 })
    expect(half).toContain('role="progressbar"')
    expect(half).toContain('aria-valuenow="50"')
    expect(half).toContain('aria-label="Overdue"')
    expect(half).toContain('data-color="success"')
    expect(half).toContain('width:50%')
    expect(await render({ progress: 180 })).toContain('aria-valuenow="100"')
    expect(await render({ progress: -5 })).toContain('aria-valuenow="0"')
    expect(await render({ progress: Number.NaN })).not.toContain('progressbar')
    expect(await render({})).not.toContain('progressbar')
  })

  it('only the danger tone turns the figure red, and the tile has no border or tint of its own', async () => {
    const danger = await render({ density: 'compact', tone: 'danger' })
    expect(danger).toContain('text-status-danger-foreground')
    expect(danger).toMatch(/<p class="[^"]*text-status-danger-foreground[^"]*"[^>]*>\s*18/)
    const warning = await render({ density: 'compact', tone: 'warning' })
    expect(warning).toMatch(/<p class="[^"]*text-highlighted[^"]*"[^>]*>\s*18/)
    expect(danger).not.toMatch(/data-testid="metric-tile"[^>]*(border-|bg-status)/)
  })

  it('emphasis enlarges the figure and tints the neutral chip with the brand', async () => {
    const html = await render({ emphasis: true })
    expect(html).toContain('data-emphasis="true"')
    expect(html).toContain('var(--liwan-fs-figure)*1.2')
    expect(html).toContain('bg-primary/10 text-primary')
    expect(html).not.toContain('bg-elevated text-primary')
    const warning = await render({ emphasis: true, tone: 'warning' })
    expect(warning).toContain('bg-status-warning-soft')
    expect(await render({})).not.toContain('data-emphasis')
  })

  it('to makes the tile a named link, and a plain tile has no link', async () => {
    const link = await render({ to: '/tasks?state=overdue' })
    expect(link).toContain('to="/tasks?state=overdue"')
    expect(link).toContain('aria-label="Overdue: 18"')
    expect(link).toContain('liwan-lift')
    const plain = await render({})
    expect(plain).not.toContain('<a')
    expect(plain).not.toContain('metric-link')
  })

  it('marks an active tile with a primary border, data-active, and aria-current', async () => {
    const html = await render({ density: 'compact', to: '/meetings?state=draft', active: true })
    expect(html).toContain('data-active="true"')
    expect(html).toContain('!border-primary')
    expect(html).not.toContain('ring-2')
    expect(html).toContain('aria-current="true"')
    const inactive = await render({ density: 'compact', to: '/meetings?state=draft', active: false })
    expect(inactive).not.toContain('data-active="true"')
    expect(inactive).not.toContain('aria-current="true"')
  })

  it('anchors an LTR figure to inline-start so it stays aligned under the label in RTL', async () => {
    const html = await render({ value: '1,250 SAR', valueDir: 'ltr' })
    expect(html).toMatch(/<p class="[^"]*w-fit max-w-full justify-self-start[^"]*" dir="ltr">\s*1,250 SAR/)
  })

  it('keeps an exact sm:h-8 header row and sm:size-8 icon box even without an icon or with appTile', async () => {
    const withAppTile = await render({ density: 'compact' })
    expect(withAppTile).toContain('sm:h-8')
    expect(withAppTile).not.toContain('sm:min-h-8')
    expect(withAppTile).toContain('sm:size-8')
    expect(withAppTile).toContain('liwan-app-tile liwan-app-tile-md !size-8')

    const noIcon = await render({ density: 'compact', icon: undefined })
    expect(noIcon).toContain('sm:h-8')
    expect(noIcon).toContain('sm:size-8')
  })

  it('applies semantic hintTone colours and defaults to text-muted', async () => {
    const muted = await render({ density: 'compact', hint: 'Stable' })
    expect(muted).toContain('text-muted')
    const good = await render({ density: 'compact', hint: '+12%', hintTone: 'success' })
    expect(good).toContain('text-status-success-foreground')
    const bad = await render({ density: 'compact', hint: '-8%', hintTone: 'danger' })
    expect(bad).toContain('text-status-danger-foreground')
    const warn = await render({ hint: 'Watch', hintTone: 'warning' })
    expect(warn).toContain('text-status-warning-foreground')
  })
})
