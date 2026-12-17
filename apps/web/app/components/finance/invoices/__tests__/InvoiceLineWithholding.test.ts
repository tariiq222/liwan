import type { FinanceInvoiceWithholdingOption } from '@liwan/contracts'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { computed, createSSRApp, defineComponent, h, ref, watch } from 'vue'
import { renderToString } from 'vue/server-renderer'
import InvoiceLineWithholding from '../InvoiceLineWithholding.vue'

const option = (id: number, kind: 'D' | 'G', category: FinanceInvoiceWithholdingOption['category'], active = true): FinanceInvoiceWithholdingOption =>
  ({ tax: { id, name: `WHT ${id}` }, kind, category, rate: 5, active })
const OPTIONS = [option(11, 'D', 'rental', false), option(12, 'G', 'rental'), option(21, 'D', 'royalties'), option(22, 'G', 'royalties')]

afterEach(() => vi.unstubAllGlobals())

async function render(props: Record<string, unknown>) {
  vi.stubGlobal('ref', ref)
  vi.stubGlobal('computed', computed)
  vi.stubGlobal('watch', watch)
  vi.stubGlobal('useI18n', () => ({ t: (key: string, params?: Record<string, unknown>) => params ? `${key}:${JSON.stringify(params)}` : key }))
  const app = createSSRApp(InvoiceLineWithholding, { options: OPTIONS, mode: 'enforce', state: 'open', selected: null, index: 0, canReadTaxes: true, ...props })
  app.component('UAlert', defineComponent({ props: ['title', 'color'], setup: p => () => h('div', { 'data-alert': p.title, 'data-color': p.color }) }))
    .component('UFormField', defineComponent({ props: ['label', 'error'], setup: (p, { slots }) => () => h('div', { 'data-error': p.error }, slots.default?.()) }))
    .component('USelect', defineComponent({
      props: ['modelValue', 'items'],
      setup: p => () => h('div', { 'data-category': p.modelValue }, p.items.map((item: { value: string; label: string }) => h('span', { 'data-item': item.value, 'data-item-label': item.label }))),
    }))
    .component('SharedOptionCards', defineComponent({
      props: ['modelValue', 'options'],
      setup: p => () => h('div', { 'data-kind': p.modelValue }, p.options.map((card: { value: string; disabled: boolean; disabledReason?: string }) =>
        h('span', { 'data-card': card.value, 'data-card-disabled': String(card.disabled), 'data-card-reason': card.disabledReason }))),
    }))
    .component('UButton', defineComponent({ props: ['label'], setup: p => () => h('a', { 'data-link': p.label }) }))
  return await renderToString(app)
}

describe('InvoiceLineWithholding', () => {
  it('offers each category once with its rate and no kind choice before a category is picked', async () => {
    const html = await render({})
    expect(html).toContain('data-category="none"')
    expect(html).toContain('data-item="rental"')
    expect(html).toContain('data-item="royalties"')
    expect(html).toContain('financeDocuments.withholding.rate:{&quot;rate&quot;:5}')
    expect(html).not.toContain('data-card=')
  })

  it('shows a category whose deducted tax is archived with that choice disabled, its reason and the way to the taxes', async () => {
    const html = await render({ selected: OPTIONS[1] })
    expect(html).toContain('data-category="rental"')
    expect(html).toContain('data-kind="G"')
    expect(html).toContain('data-card="D" data-card-disabled="true" data-card-reason="financeDocuments.withholding.unavailable"')
    expect(html).toContain('data-card="G" data-card-disabled="false"')
    expect(html).toContain('data-link="financeDocuments.withholding.openTaxes"')
  })

  it('tells a caller who cannot read taxes to ask a tax manager, with no link', async () => {
    const html = await render({ selected: OPTIONS[1], canReadTaxes: false })
    expect(html).toContain('data-card-reason="financeDocuments.withholding.unavailableNoRight"')
    expect(html).not.toContain('data-link=')
  })

  it('marks a missing line as an error when payment is refused and as a warning when it is only suggested', async () => {
    const required = await render({ state: 'missing', mode: 'enforce' })
    expect(required).toContain('data-alert="financeDocuments.withholding.missingRequired"')
    expect(required).toContain('data-color="error"')
    const suggested = await render({ state: 'missing', mode: 'suggest' })
    expect(suggested).toContain('data-alert="financeDocuments.withholding.missingSuggested"')
    expect(suggested).toContain('data-color="warning"')
  })

  it('shows the refusal of the line taxes at the control', async () => {
    expect(await render({ error: 'two taxes' })).toContain('data-error="two taxes"')
  })

  it('marks the control aria-disabled, not disabled, while the next answer loads so it keeps keyboard focus', async () => {
    const busy = await render({ updating: true })
    expect(busy).toContain('aria-disabled="true"')
    expect(busy).toContain('aria-busy="true"')
    const idle = await render({})
    expect(idle).not.toContain('aria-disabled')
    expect(idle).not.toContain('aria-busy')
  })
})
