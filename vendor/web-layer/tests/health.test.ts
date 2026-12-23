import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { afterEach, describe, expect, it, vi } from 'vitest'
import ts from 'typescript'
import * as Vue from 'vue'
import { compileScript, parse } from 'vue/compiler-sfc'
import { renderToString } from 'vue/server-renderer'
import { platformAttentionKindSchema, type PlatformAttentionItem, type PlatformHealthComponent } from '@liwan/commercial-contracts/platform/read'
import { ATTENTION_STYLE, attentionCode, attentionLinks, attentionMessage } from '../app/components/platform-center/health/attentionView'
import { healthCounters, healthRows } from '../app/components/platform-center/health/healthRows'

const NOW = new Date('2026-12-23T12:00:00.000Z')
const component = (name: PlatformHealthComponent['component'], state: PlatformHealthComponent['state'], extra: Partial<PlatformHealthComponent> = {}): PlatformHealthComponent =>
  ({ component: name, state, since: null, last_beat_at: null, detail: null, ...extra })
const item = (kind: PlatformAttentionItem['kind'], extra: Partial<PlatformAttentionItem> = {}): PlatformAttentionItem =>
  ({ kind, name: 'Acme', customer_id: null, workspace_id: null, operation_id: null, since: '2026-12-20T12:00:00.000Z', detail: null, ...extra })
const locale = (code: string) => JSON.parse(readFileSync(join(__dirname, '..', 'i18n', 'locales', code, 'platformCenterHealth.json'), 'utf8')).platformCenterHealth

describe('service health rows', () => {
  it('keeps the last beat of a beating process and the codes of the rest', () => {
    const [worker, scheduler, mail] = healthRows([
      component('shared_worker', 'ok', { last_beat_at: '2026-12-23T11:58:00.000Z' }),
      component('commercial_scheduler', 'ok', { detail: { failed_jobs: ['billing'] } }),
      component('mail_adapter', 'unavailable', { detail: { code: 'mail_not_configured' }, last_beat_at: '2026-12-23T11:00:00.000Z' }),
    ], NOW)
    expect(worker!.lastBeat).toEqual({ unit: 'minutes', count: 2 })
    expect(scheduler!.failedJobs).toEqual(['billing'])
    expect(mail).toMatchObject({ state: 'unavailable', tone: 'destructive', code: 'mail_not_configured', lastBeat: null })
  })

  it('reads the adapters of a stopped worker as unknown, and a never seen one as it is', () => {
    const rows = healthRows([
      component('shared_worker', 'stale', { last_beat_at: '2026-12-21T12:00:00.000Z' }),
      component('payment_adapter', 'ok'), component('alert_channel', 'never_seen'), component('api_payment_adapter', 'ok'),
    ], NOW)
    expect(rows.map(row => row.state)).toEqual(['stale', 'unknown', 'never_seen', 'ok'])
    expect(rows[0]!.lastBeat).toEqual({ unit: 'days', count: 2 })
  })
})

describe('health counters', () => {
  const counters = { workspaces: 5, active_workspaces: 4, pending_operations: 2, failed_operations: 1, last_health_at: null }

  it('links each count to its list, filtered where the list has the filter', () => {
    expect(healthCounters(counters, true).map(counter => [counter.value, counter.to, counter.tone])).toEqual([
      [5, '/platform-center/workspaces', 'neutral'], [4, '/platform-center/workspaces', 'neutral'],
      [2, '/platform-center/operations?status=pending', 'neutral'], [1, '/platform-center/operations?status=attention', 'danger'],
    ])
  })

  it('links nothing for a user who may not open the lists', () => {
    expect(healthCounters(counters, false).map(counter => counter.to)).toEqual([undefined, undefined, undefined, undefined])
  })
})

describe('the attention list', () => {
  const variants = platformAttentionKindSchema.options.flatMap(kind => kind === 'stalled_activation'
    ? [item(kind), item(kind, { detail: 'failed' })]
    : kind === 'service_down' ? [item(kind, { detail: 'stale' }), item(kind, { detail: 'unavailable' })] : [item(kind)])

  it('has a style for every kind and a sentence in both languages', () => {
    expect(Object.keys(ATTENTION_STYLE).sort()).toEqual([...platformAttentionKindSchema.options].sort())
    for (const code of ['ar', 'en']) {
      const kinds = locale(code).attention.kinds
      for (const entry of variants) {
        const message = attentionMessage(entry, NOW)
        expect(kinds[message.key], `${code} ${message.key}`).toEqual(expect.any(String))
        if (kinds[message.key].includes('{duration}')) expect(message.days, `${code} ${message.key}`).not.toBeNull()
      }
    }
  })

  it('counts whole days, and a renewal on the business calendar', () => {
    expect(attentionMessage(item('billing_blocked'), NOW)).toEqual({ key: 'billing_blocked', days: 3 })
    expect(attentionMessage(item('renewal_missed'), NOW)).toEqual({ key: 'renewal_missed', days: 3 })
    // 22:00 UTC on the 24th is already the 25th in Riyadh.
    expect(attentionMessage(item('renewal_soon', { since: '2026-12-24T22:00:00.000Z' }), NOW)).toEqual({ key: 'renewal_soon', days: 2 })
  })

  it('links the operation and the workspace when the item has their ids', () => {
    expect(attentionLinks(item('setup_required'))).toEqual({ operation: null, workspace: null })
    expect(attentionLinks(item('shared_operation_failed', { operation_id: 'o1', workspace_id: 'w1' }))).toEqual({
      operation: { path: '/platform-center/operations/o1', query: { source: 'shared' } }, workspace: { path: '/platform-center/workspaces/w1' },
    })
    expect(attentionLinks(item('operation_failed', { operation_id: 'o2' })).operation?.query.source).toBe('legacy')
  })

  it('shows the code beside the sentence unless the sentence already says it', () => {
    expect(attentionCode(item('operation_failed', { detail: 'backup' }))).toBe('backup')
    expect(attentionCode(item('service_down', { detail: 'stale' }))).toBeNull()
    expect(attentionCode(item('stalled_activation', { detail: 'failed' }))).toBeNull()
  })
})

/** Compiles one of the centre's .vue files; `modules` stands for its imports, by file name. */
function compileSfc(path: string, modules: Record<string, unknown>): Vue.Component {
  const filename = join(__dirname, '..', 'app', path)
  const { descriptor } = parse(readFileSync(filename, 'utf8'), { filename })
  const { content } = compileScript(descriptor, { id: path, inlineTemplate: true })
  const js = ts.transpileModule(content, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, esModuleInterop: true } }).outputText
  const exports: { default?: Vue.Component } = {}
  new Function('require', 'exports', js)((id: string) => id === 'vue' ? Vue : modules[id.split('/').at(-1)!] ?? {}, exports)
  return exports.default!
}

describe('the index page', () => {
  afterEach(() => { vi.unstubAllGlobals() })

  /** Renders the page for a user holding `capabilities` and answers the routes it asked for. */
  async function requestedBy(capabilities: string[]): Promise<string[]> {
    const requested: string[] = []
    const api = { usePlatformCenterApi: (path: string) => { requested.push(path); return { data: Vue.ref(), error: Vue.ref(), status: Vue.ref('pending'), refresh: () => {} } } }
    const shared = { usePlatformCenterApi: api }
    vi.stubGlobal('computed', Vue.computed)
    vi.stubGlobal('useI18n', () => ({ t: (key: string) => key, te: () => true }))
    vi.stubGlobal('useAccess', () => ({ can: (capability: string) => capabilities.includes(capability) }))
    const page = compileSfc('pages/platform-center/index.vue', {
      'AttentionList.vue': { __esModule: true, default: compileSfc('components/platform-center/health/AttentionList.vue', shared) },
      'HealthOverview.vue': { __esModule: true, default: compileSfc('components/platform-center/health/HealthOverview.vue', shared) },
    })
    const app = Vue.createSSRApp(page)
    const stub = { setup: (_: unknown, { slots }: Vue.SetupContext) => () => Vue.h('div', slots.default?.()) }
    for (const name of ['SharedPageContainer', 'SharedPageHeader', 'SharedForbiddenState', 'SharedPageState', 'SharedRecordSection']) app.component(name, stub)
    await renderToString(app)
    return requested.sort()
  }

  it('asks only for the sections the user may read', async () => {
    expect(await requestedBy(['platform_center.health.read', 'platform_center.workspaces.read'])).toEqual(['/attention', '/health'])
    expect(await requestedBy(['platform_center.health.read'])).toEqual(['/health'])
    expect(await requestedBy(['platform_center.workspaces.read'])).toEqual(['/attention'])
    expect(await requestedBy([])).toEqual([])
  })
})
