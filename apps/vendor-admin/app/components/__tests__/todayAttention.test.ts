import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, compileTemplate, parse } from '@vue/compiler-sfc'
import { renderToString } from '@vue/server-renderer'
import * as Vue from 'vue'
import ts from 'typescript'
import { describe, expect, it, vi } from 'vitest'
import { ATTENTION_LIMIT, type Attention, type AttentionItem } from '@liwan/commercial-contracts'
import type { KpiTile } from '@liwan/ui/app/utils/kpiTile'
import { isNotAvailable } from '../../utils/vendorSubscriptions'

// The component's script and template are compiled in place, the Nuxt bindings it resolves are injected and the shared components are stubs.
const transpile = (s: string) => ts.transpileModule(s, { compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.None } }).outputText
const stripImports = (s: string) => s.replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '')
const root = resolve(import.meta.dirname, '../../..')

const item: AttentionItem = { kind: 'past_due', customer_id: null, tenant_id: null, operation_id: null, invoice_id: null, name: 'Alpha', since: '2026-12-01T00:00:00Z', detail: null }
const counts: Attention['counts'] = { subscriptions_active: 4, subscriptions_pending: 1, past_due: 2, stalled: 3, setup_required: 5, renewals: 6 }
const answer = (items: AttentionItem[], total = items.length, over: Partial<Attention['counts']> = {}): Attention => ({ items, total, counts: { ...counts, ...over } })

async function rendered(load: () => Promise<Attention>) {
  const filename = resolve(root, 'app/components/vendor/TodayAttention.vue')
  const descriptor = parse(readFileSync(filename, 'utf8'), { filename }).descriptor
  const script = stripImports(compileScript(descriptor, { id: 'today-attention' }).content).replace('export default', 'return')
  const request = vi.fn(async (_path: string) => load())
  const bindings = {
    ATTENTION_LIMIT, isNotAvailable, _defineComponent: Vue.defineComponent, _withAsyncContext: (fn: () => unknown) => [fn(), () => {}], computed: Vue.computed,
    useI18n: () => ({ t: (key: string, params?: Record<string, unknown>) => (params ? `${key} ${Object.values(params).join(' ')}` : key) }),
    useVendorApi: () => ({ request }),
    useAsyncData: async (_key: string, fn: () => Promise<unknown>) => {
      const data = Vue.ref<unknown>(null); const error = Vue.ref<unknown>(null)
      try { data.value = await fn() } catch (cause) { error.value = cause }
      return { data, error, pending: Vue.ref(false), refresh: () => {} }
    },
  }
  const component = new Function(...Object.keys(bindings), transpile(script))(...Object.values(bindings))
  const state = await Vue.effectScope().run(() => component.setup({}, { expose: () => {} }))
  const template = compileTemplate({ source: descriptor.template!.content, filename, id: 'today-attention', compilerOptions: { mode: 'function', expressionPlugins: ['typescript'] } })
  const app = Vue.createSSRApp(Vue.defineComponent({ setup: () => Object.fromEntries(Object.entries(state).filter(([key]) => !key.startsWith('$'))), render: new Function('Vue', transpile(template.code))(Vue) }))
  app.component('SharedPageState', Vue.defineComponent({ props: ['loading', 'error'], setup: (props, { slots }) => () => (props.error ? Vue.h('p', 'page-state-error') : slots.default?.()) }))
  app.component('SharedEmptyState', Vue.defineComponent({ props: ['title'], setup: props => () => Vue.h('p', props.title as string) }))
  app.component('VendorAttentionList', Vue.defineComponent({ props: ['items'], setup: props => () => Vue.h('ul', (props.items as AttentionItem[]).map(i => Vue.h('li', `${i.kind} ${i.name}`))) }))
  app.component('SharedKpiStrip', Vue.defineComponent({
    props: ['tiles', 'label'],
    setup: props => () => Vue.h('dl', (props.tiles as KpiTile[]).map(tile => Vue.h('dd', `${tile.label}=${tile.value}${tile.to ? ` to ${tile.to}` : ''}`))),
  }))
  app.component('UIcon', Vue.defineComponent({ setup: () => () => null }))
  return { html: await renderToString(app), request }
}

describe('the attention list of the home page', () => {
  it('asks for the list of all customers and shows every item, billing items included', async () => {
    const { html, request } = await rendered(async () => answer([item]))
    expect(request).toHaveBeenCalledWith('commercial/attention')
    expect(html).toContain('past_due Alpha')
    expect(html).not.toContain('vendor.today.moreItems')
    expect(html).not.toContain('vendor.today.nothing')
  })
  it('says how many of the total it shows', async () => {
    const { html } = await rendered(async () => answer(Array<AttentionItem>(ATTENTION_LIMIT).fill(item), 31))
    expect(html).toContain(`vendor.today.moreItems ${ATTENTION_LIMIT} 31`)
  })
  it('says nothing needs action when the list is empty', async () => {
    const { html } = await rendered(async () => answer([]))
    expect(html).toContain('vendor.today.nothing')
    expect(html).not.toContain('<ul')
  })
  it('words a route that is not deployed apart from a failure with a retry', async () => {
    const missing = await rendered(async () => { throw { statusCode: 404 } })
    expect(missing.html).toContain('vendor.today.attentionUnavailable')
    expect(missing.html).not.toContain('page-state-error')
    const failed = await rendered(async () => { throw { statusCode: 500 } })
    expect(failed.html).toContain('page-state-error')
    expect(failed.html).not.toContain('vendor.today.attentionUnavailable')
  })
  it('shows the commercial counts of the same answer, the setup count opening its filtered list', async () => {
    const { html, request } = await rendered(async () => answer([]))
    expect(request).toHaveBeenCalledOnce()
    expect([...html.matchAll(/<dd>([^<]*)<\/dd>/g)].map(match => match[1])).toEqual([
      'vendor.today.status.subscriptionsActive=4', 'vendor.today.status.subscriptionsPending=1', 'vendor.today.status.pastDue=2', 'vendor.today.status.stalled=3',
      'vendor.today.status.setupRequired=5 to /customers?state=setup_required', 'vendor.today.status.renewals=6',
    ])
  })
  it('leaves past due out for a caller without billing access', async () => {
    const { html } = await rendered(async () => answer([], 0, { past_due: null }))
    expect(html).not.toContain('vendor.today.status.pastDue')
    expect(html).toContain('vendor.today.status.stalled=3')
  })
  it('is on the customers list, the home page, with the counts toggle in its header', () => {
    const page = readFileSync(resolve(root, 'app/pages/customers/index.vue'), 'utf8')
    expect(page).toContain('<VendorTodayAttention />')
    expect(page).toContain(' kpi-toggle ')
  })
})
