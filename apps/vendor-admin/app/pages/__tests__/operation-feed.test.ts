import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, compileTemplate, parse } from '@vue/compiler-sfc'
import { renderToString } from '@vue/server-renderer'
import * as Vue from 'vue'
import ts from 'typescript'
import { expect, it, vi } from 'vitest'
import { invoiceStatusBadge } from '@liwan/commercial-ui/app/utils/commercialBadges'
import { paymentAttemptBadge, customerDisplayBadge, operationStatusBadge } from '../../utils/vendorBadges'
import { OPERATION_STATUS_FILTERS, operationFilterLabelKey, operationStatusFilter, operationTargetTo } from '../../utils/vendorOperations'
import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import * as clients from '../../utils/vendorClients'
import { isNotAvailable } from '../../utils/vendorSubscriptions'
import { failureKey, StepUpCancelled } from '../../composables/useStepUp'
import { canAbandonJob } from '../../utils/sharedJobAbandon'
import { canRecoverJob, recoveryTextKey } from '../../utils/sharedJobRecovery'
import { refDebounced, useDebounceFn } from '@vueuse/core'
import { formatBusinessDateTime } from '../../utils/vendorTime'

type PageOptions = { pending?: boolean, client?: boolean, refresh?: () => Promise<void>, customers?: () => Promise<unknown> }
async function page(name: string, data: unknown, source?: string, query: Record<string, string> = {}, options: PageOptions = {}) {
  const filename = resolve(import.meta.dirname, '..', name)
  const descriptor = parse(readFileSync(filename, 'utf8'), { filename }).descriptor
  const script = compileScript(descriptor, { id: 'operation-feed' }).content
    .replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '').replaceAll('import.meta.client', String(options.client ?? false)).replace('export default', 'return')
  const transpile = (s: string) => ts.transpileModule(s, { compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.None } }).outputText
  const tenants = { items: [{ id: 'tenant-id', name: 'Acme' }], total: 1 }
  const customers = options.customers ?? (async () => ({ items: [], total: 0 }))
  const request = vi.fn(async (path: string, _options?: unknown) => (path === 'commercial/customers' ? customers() : path === 'tenants' && name === 'operations/index.vue' ? tenants : data))
  const replace = vi.fn()
  const keys: string[] = []
  const route = Vue.reactive({ params: { id: 'job-id' }, query: { source, ...query } as Record<string, string | undefined>, fullPath: '/operations?source=all' })
  const unmounts: (() => void)[] = []
  const messages = JSON.parse(readFileSync(resolve(import.meta.dirname, '../../../i18n/locales/en/vendor.json'), 'utf8'))
  const t = (key: string) => key.split('.').reduce((obj: unknown, key) => (obj as Record<string, unknown> | undefined)?.[key], messages) ?? key
  const bindings = {
    formatBusinessDateTime, failureKey, useDebounceFn, refDebounced,
    useVendorTenant: (id: Vue.Ref<string>) => ({ data: Vue.ref(id.value === 'tenant-id' ? { id: 'tenant-id', name: 'Acme' } : null), error: Vue.ref(id.value && id.value !== 'tenant-id' ? { statusCode: 404 } : null) }), ...clients, isNotAvailable, canAbandonJob, canRecoverJob, recoveryTextKey,
    useVendorSubscriptions: () => ({ listClients: (query: Record<string, unknown>) => request('commercial/clients', { query }) }),
    invoiceStatusBadge, paymentAttemptBadge, customerDisplayBadge, operationStatusBadge,
    _defineComponent: Vue.defineComponent, _withAsyncContext: (fn: () => unknown) => [fn(), () => {}],
    computed: Vue.computed, ref: Vue.ref, watch: Vue.watch, onMounted: (fn: () => void) => { if (options.client) fn() }, onBeforeUnmount: (fn: () => void) => { unmounts.push(fn) },
    definePageMeta: () => {}, useI18n: () => ({ t, locale: Vue.ref('en') }), safeReturnTo, OPERATION_STATUS_FILTERS, operationFilterLabelKey, operationStatusFilter, operationTargetTo,
    useRoute: () => route,
    useRouter: () => ({ replace }), useHydrated: () => Vue.ref(true), useVendorApi: () => ({ request }), useVendorContext: () => ({ can: () => true }),
    useAsyncData: async (key: string | (() => string), fn: () => Promise<unknown>) => {
      keys.push(typeof key === 'function' ? key() : key)
      let value: unknown = null; let failure: unknown = null
      try { value = await fn() } catch (cause) { failure = cause }
      return { data: Vue.ref(value), pending: Vue.ref(options.pending ?? false), error: Vue.ref(failure), refresh: options.refresh ?? vi.fn() }
    },
  }
  const component = new Function(...Object.keys(bindings), transpile(script))(...Object.values(bindings))
  const scope = Vue.effectScope()
  const state = await scope.run(() => component.setup({}, { expose: () => {} }))
  const template = compileTemplate({ source: descriptor.template!.content, filename, id: 'operation-feed', compilerOptions: { mode: 'function', expressionPlugins: ['typescript'] } })
  const render = new Function('Vue', transpile(template.code))(Vue)
  const captured: { name: string, props: Record<string, unknown> }[] = []
  const app = Vue.createSSRApp(Vue.defineComponent({ setup: () => Object.fromEntries(Object.entries(state).filter(([key]) => !key.startsWith('$'))), render }))
  for (const name of new Set([...descriptor.template!.content.matchAll(/<([A-Z]\w*)/g)].map(m => m[1]!))) app.component(name, Vue.defineComponent({ inheritAttrs: false, setup(_, { attrs, slots }) {
    return () => { captured.push({ name, props: { ...attrs } }); return Vue.h('div', [name === 'SharedPageState' && attrs.empty ? 'Empty' : slots.default?.(), slots.header?.(), slots.actions?.(), name === 'SharedRecordPage' ? slots.aside?.() : null, slots.search?.()]) }
  } }))
  const html = await renderToString(app)
  scope.stop()
  // Renders again from the same state, so a test can change the URL while what the page already loaded stays as it was.
  const repaint = async () => { captured.length = 0; await renderToString(app) }
  return { state, request, replace, keys, captured, html, unmounts, route, repaint }
}
const operation = { id: 'job-id', tenant_id: 'tenant-id', type: 'provision', source: 'shared', status: 'verified', stage: 'verified', reason: 'shared_execution_verified', request_id: 'request-id', result: null, created_at: '2026-10-01T00:00:00Z', updated_at: null, last_event_at: null, events: [] }

it('lets the operation page return only to the operations list', () => {
  expect(readFileSync(resolve(import.meta.dirname, '../operations/[id].vue'), 'utf8')).toContain("safeReturnTo(route.query.returnTo, '/operations', ['/operations'])")
  expect(safeReturnTo('/overview', '/operations', ['/operations'])).toBe('/operations')
})

it('opts the list into the combined feed and carries source through links', async () => {
  const list = await page('operations/index.vue', { items: [operation], total: 1 })
  expect(list.request).toHaveBeenCalledWith('operations', expect.objectContaining({ query: expect.objectContaining({ source: 'all' }) }))
  expect(list.keys[0]).toContain(':all:')
  expect(list.state.operationTo(operation).query).toMatchObject({ source: 'shared', returnTo: '/operations?source=all' })
  expect(list.state.operationTime(operation)).toContain('Created'); expect(list.state.operationTime(operation)).not.toContain('Invalid Date')
})
it.each(['verified','needs_intervention'])('loads shared %s detail explicitly, translates safe reason, and offers no retry or polling', async status => {
  const detail = await page('operations/[id].vue', { ...operation, status, stage: status }, 'shared')
  expect(detail.request).toHaveBeenCalledWith('operations/job-id', { query: { source: 'shared' } })
  expect(detail.keys[0]).toBe('vendor:operation:shared:job-id')
  expect(detail.state.canRetry.value).toBe(false); expect(detail.state.isActive.value).toBe(false)
  expect(detail.html).not.toContain('shared_execution_verified'); expect(detail.html).not.toContain('Retry operation')
  expect(detail.captured.find(c => c.name === 'SharedRecordPage')?.props.title).toContain('Set up customer workspace')
  expect(detail.captured.find(node => node.name === 'UAlert' && String(node.props.description).includes('readiness'))).toBeDefined()
})
it('offers abandon for a stuck backup, sends the confirmation with the job id, and refreshes', async () => {
  const stuck = { ...operation, type: 'backup', status: 'needs_intervention', stage: 'needs_intervention', reason: 'shared_execution_needs_attention', abandonment: null }
  const detail = await page('operations/[id].vue', stuck, 'shared')
  expect(detail.state.abandonAllowed.value).toBe(true)
  expect(detail.captured.find(node => node.props['data-testid'] === 'operation-abandon')?.props.title).toBe('Abandon this operation')
  expect(detail.html).toContain('Abandon operation')
  detail.state.abandonReason.value = '  The backup never started on the host  '
  await detail.state.abandonJob()
  expect(detail.request).toHaveBeenCalledWith('shared/tenants/tenant-id/jobs/job-id/abandon', { method: 'POST', body: { reason: 'The backup never started on the host', confirm_job_id: 'job-id' } })
})
it('offers recover for a stuck provision, sends the reason, and reports the request outcome', async () => {
  const stuck = { ...operation, status: 'needs_intervention', stage: 'needs_intervention', reason: 'shared_execution_needs_attention', recovery: null }
  const detail = await page('operations/[id].vue', stuck, 'shared')
  expect(detail.state.recoverAllowed.value).toBe(true)
  expect(detail.captured.find(node => node.props['data-testid'] === 'operation-recover')?.props.title).toBe('Recover this operation')
  detail.state.recoverReason.value = '  The workspace is reachable again  '
  await detail.state.recoverJob()
  expect(detail.request).toHaveBeenCalledWith('shared/tenants/tenant-id/jobs/job-id/recover', { method: 'POST', body: { reason: 'The workspace is reachable again' } })
  const ended = await page('operations/[id].vue', { ...stuck, recovery: { state: 'still_needs_intervention', error: null, requested_at: '2026-11-10T00:00:00Z' } }, 'shared')
  expect(ended.html).toContain('still needs review')
  const refused = await page('operations/[id].vue', { ...stuck, recovery: { state: 'failed', error: 'effect_identity_mismatch', requested_at: '2026-11-10T00:00:00Z' } }, 'shared')
  expect(refused.html).toContain('different key or content'); expect(refused.html).not.toContain('could not run')
  const failed = await page('operations/[id].vue', { ...stuck, recovery: { state: 'failed', error: 'authority_lost', requested_at: '2026-11-10T00:00:00Z' } }, 'shared')
  expect(failed.html).toContain('could not run')
  const pending = await page('operations/[id].vue', { ...stuck, recovery: { state: 'pending', error: null, requested_at: '2026-11-10T00:00:00Z' } }, 'shared')
  expect(pending.state.recoverAllowed.value).toBe(false); expect(pending.state.isActive.value).toBe(true)
  const empty = await page('operations/[id].vue', stuck, 'shared'); empty.request.mockClear(); await empty.state.recoverJob()
  expect(empty.request).not.toHaveBeenCalled()
})
it('does not send an abandon request without a reason, and offers none for provision or a pending request', async () => {
  const stuck = { ...operation, type: 'backup', status: 'needs_intervention', stage: 'needs_intervention', abandonment: null }
  const empty = await page('operations/[id].vue', stuck, 'shared')
  empty.request.mockClear()
  await empty.state.abandonJob()
  expect(empty.request).not.toHaveBeenCalled()
  expect((await page('operations/[id].vue', { ...stuck, type: 'provision' }, 'shared')).state.abandonAllowed.value).toBe(false)
  const pending = await page('operations/[id].vue', { ...stuck, abandonment: { state: 'pending', error: null, requested_at: '2026-11-10T00:00:00Z' } }, 'shared')
  expect(pending.state.abandonAllowed.value).toBe(false)
  expect(pending.state.isActive.value).toBe(true)
  expect(pending.html).toContain('being checked')
})
it('preserves legacy failed read-operation retry and active polling', async () => {
  const legacy = await page('operations/[id].vue', { ...operation, source: undefined, type: 'health', status: 'failed' })
  expect(legacy.state.canRetry.value).toBe(true)
  const active = await page('operations/[id].vue', { ...operation, status: 'running' }, 'shared')
  expect(active.state.isActive.value).toBe(true)
})

it('keeps navigation available when a combined-feed page is empty but has earlier records', async () => {
  const list = await page('operations/index.vue', { items: [], total: 28 })
  expect(list.captured.find(node => node.name === 'SharedDataTable')?.props.pages).toBe(2)
})

const lastQuery = (list: { replace: ReturnType<typeof vi.fn> }) => list.replace.mock.calls.at(-1)![0]

it('carries the workspace panels only for a chosen workspace that no commercial customer owns', async () => {
  const load = (query: Record<string, string>, customers?: () => Promise<unknown>) => page('operations/index.vue', { items: [], total: 0 }, undefined, query, { customers })
  const panels = (list: Awaited<ReturnType<typeof load>>) => list.captured.find(node => node.name === 'VendorUnownedWorkspace')?.props['tenant-id']
  const unowned = await load({ tenant_id: 'tenant-id' })
  expect(unowned.request).toHaveBeenCalledWith('commercial/customers', { query: { tenant_id: 'tenant-id', limit: 1 } })
  expect(panels(unowned)).toBe('tenant-id')
  expect(panels(await load({ tenant_id: 'tenant-id' }, async () => ({ items: [{ id: 'cust-1', tenant_id: 'tenant-id' }], total: 1 })))).toBeUndefined()
  // A service without the customers route (404/501) has no customer page to send the operator to.
  expect(panels(await load({ tenant_id: 'tenant-id' }, async () => { throw { statusCode: 501 } }))).toBe('tenant-id')
  const failed = await load({ tenant_id: 'tenant-id' }, async () => { throw { statusCode: 503 } })
  expect(panels(failed)).toBeUndefined()
  expect(failed.captured.find(node => node.name === 'SharedPageState')?.props.error).toEqual({ statusCode: 503 })
  const all = await load({})
  expect(panels(all)).toBeUndefined()
  expect(all.request.mock.calls.some(([path]) => path === 'commercial/customers')).toBe(false)
})

it('drops the panels of the previous workspace while the lookup of the newly chosen one is still pending', async () => {
  // The harness loads once: after the filter changes, the page still holds the first workspace's answer, as during a pending lookup.
  const list = await page('operations/index.vue', { items: [], total: 0 }, undefined, { tenant_id: 'workspace-a' })
  const panels = () => list.captured.find(node => node.name === 'VendorUnownedWorkspace')?.props['tenant-id']
  expect(panels()).toBe('workspace-a')
  list.route.query.tenant_id = 'workspace-b'
  await list.repaint()
  expect(panels()).toBeUndefined()
})

it('filters the operation list by status and installation from the URL and shows installation names', async () => {
  const list = await page('operations/index.vue', { items: [operation], total: 1 }, undefined, { tenant_id: 'tenant-id', status: 'attention', page: '2' })
  expect(list.request).toHaveBeenCalledWith('operations', { query: { source: 'all', tenant_id: 'tenant-id', status: 'attention', page: 2 } })
  expect(list.keys[0]).toBe('vendor:operations:all:tenant-id:attention:2')
  // The chosen workspace is read by its id: no page of workspaces is loaded for the filter.
  expect(list.request.mock.calls.some(([path]) => path === 'tenants')).toBe(false)
  expect(list.state.tenantName('tenant-id')).toBe('Acme'); expect(list.state.tenantName('other-id')).toBe('other-id')
  expect(list.state.tenantItems.value.map((item: { value: string }) => item.value)).toEqual(['all', 'tenant-id'])
  expect(list.state.filtered.value).toBe(true)
  expect(list.state.statusItems.value.map((item: { value: string }) => item.value)).toEqual(['all', 'pending', 'attention', 'succeeded', 'verified'])
})

it('keeps an unknown installation id selectable and ignores an invalid status', async () => {
  const list = await page('operations/index.vue', { items: [], total: 0 }, undefined, { tenant_id: 'gone-id', status: 'bogus' })
  expect(list.request).toHaveBeenCalledWith('operations', { query: { source: 'all', tenant_id: 'gone-id', status: undefined, page: undefined } })
  expect(list.state.tenantItems.value.map((item: { value: string }) => item.value)).toEqual(['all', 'gone-id'])
  expect(list.state.status.value).toBe('all')
})

it('asks the server for workspaces by the typed text, only once the picker is opened or typed into', async () => {
  const list = await page('operations/index.vue', { items: [], total: 0 })
  expect(list.request.mock.calls.some(([path]) => path === 'tenants')).toBe(false)
  await list.state.searchTenants()
  expect(list.request).toHaveBeenCalledWith('tenants', { query: { q: undefined } })
  expect(list.state.tenantItems.value.map((item: { value: string }) => item.value)).toEqual(['all', 'tenant-id'])
  list.state.tenantSearch.value = ' acm '
  await new Promise(resolve => setTimeout(resolve, 400))
  expect(list.request).toHaveBeenLastCalledWith('tenants', { query: { q: 'acm' } })
})

it('keeps the chosen workspace in the picker while another search is shown, and says when the search failed', async () => {
  const list = await page('operations/index.vue', { items: [], total: 0 }, undefined, { tenant_id: 'tenant-id' })
  list.request.mockImplementation(async (path: string) => { if (path === 'tenants') throw { statusCode: 503 }; return {} })
  await list.state.searchTenants()
  expect(list.state.tenantItems.value.map((item: { value: string }) => item.value)).toEqual(['all', 'tenant-id'])
  expect(list.state.tenantsFailed.value).toBe(true)
})

it('writes operation filters to the URL and resets the page', async () => {
  const list = await page('operations/index.vue', { items: [], total: 0 }, undefined, { tenant_id: 'tenant-id', page: '3' })
  list.state.patch({ status: 'pending' })
  expect(lastQuery(list)).toEqual({ path: '/operations', query: { source: undefined, tenant_id: 'tenant-id', page: undefined, status: 'pending' } })
})

it('keeps client search, state and page in the URL and queries the unified list', async () => {
  const list = await page('customers/index.vue', { items: [], total: 60 }, undefined, { q: 'acme', state: 'active', page: '2' })
  expect(list.request).toHaveBeenCalledWith('commercial/clients', { query: { q: 'acme', state: 'active', page: 2 } })
  expect(list.keys[0]).toBe('vendor:clients:acme:active:2')
  expect(list.state.q.value).toBe('acme'); expect(list.state.state.value).toBe('active')
  expect(list.captured.find(node => node.name === 'SharedDataTable')?.props.pages).toBe(3)
  list.state.patch({ state: undefined })
  expect(lastQuery(list)).toMatchObject({ path: '/customers', query: { q: 'acme', page: undefined, state: undefined } })
  const invalid = await page('customers/index.vue', { items: [], total: 0 }, undefined, { state: 'bogus' })
  expect(invalid.state.state.value).toBe('all')
  expect(invalid.request).toHaveBeenCalledWith('commercial/clients', { query: { q: undefined, state: undefined, page: undefined } })
})
it('opens a client on its customer page, or on the operations of its workspace when it has no commercial record', async () => {
  const list = await page('customers/index.vue', { items: [], total: 0 })
  expect(list.state.to({ customer_id: 'cust 1', tenant_id: null })).toEqual({ path: '/customers/cust%201', query: { returnTo: '/operations?source=all' } })
  expect(list.state.to({ customer_id: 'cust-1', tenant_id: 'tenant-1' }).path).toBe('/customers/cust-1')
  expect(list.state.to({ customer_id: null, tenant_id: 'tenant-1' })).toEqual({ path: '/operations', query: { tenant_id: 'tenant-1' } })
  expect(list.state.rowKey({ customer_id: null, tenant_id: 'tenant-1' })).toBe('tenant-1')
})
it('offers the create action to tenant managers only', async () => {
  const list = await page('customers/index.vue', { items: [], total: 0 })
  expect(list.captured.find(node => node.name === 'SharedListPage')?.props['create-to']).toEqual({ path: '/customers/new', query: { returnTo: '/operations?source=all' } })
})

it('links an operation to its customer, else to the operations of its workspace, and shows the workspace name', async () => {
  const owned = { ...operation, tenant_name: 'Acme Workspace', customer_id: 'cust-1' }
  const list = await page('operations/index.vue', { items: [owned, { ...operation, id: 'job-2', tenant_name: null, customer_id: null }], total: 2 })
  expect(list.state.targetName(owned)).toBe('Acme Workspace'); expect(list.state.targetName({ ...operation, tenant_name: null })).toBe(operation.tenant_id)
  expect(operationTargetTo(owned)).toEqual({ path: '/customers/cust-1', query: { tab: 'operations' } })
  expect(operationTargetTo({ tenant_id: 'tenant id', customer_id: null })).toEqual({ path: '/operations', query: { tenant_id: 'tenant id' } })
  const detail = await page('operations/[id].vue', owned, 'shared')
  expect(detail.state.targetTo.value).toEqual({ path: '/customers/cust-1', query: { tab: 'operations' } })
  expect(detail.html).toContain('Acme Workspace'); expect(detail.html).not.toContain('open="')
})

it('keeps the operation on screen while a poll refresh is pending', async () => {
  const running = { ...operation, status: 'running', stage: 'running' }
  const detail = await page('operations/[id].vue', running, 'shared', {}, { pending: true })
  const record = detail.captured.find(node => node.name === 'SharedRecordPage')!.props
  // RecordPage draws the skeleton when `loading` is set and `keep-content` is not: a refresh must not replace the record.
  expect(Boolean(record.loading) && !record['keep-content']).toBe(false)
})
it('starts no new poll once the page was left while a refresh was in flight', async () => {
  vi.useFakeTimers()
  try {
    let finishRefresh = () => {}
    const refresh = vi.fn(() => new Promise<void>((resolveRefresh) => { finishRefresh = resolveRefresh }))
    const detail = await page('operations/[id].vue', { ...operation, status: 'running', stage: 'running' }, 'shared', {}, { client: true, refresh })
    await vi.advanceTimersByTimeAsync(5000)
    expect(refresh).toHaveBeenCalledTimes(1)
    detail.unmounts.forEach(fn => fn())
    finishRefresh()
    await vi.advanceTimersByTimeAsync(20000)
    expect(refresh).toHaveBeenCalledTimes(1)
    expect(vi.getTimerCount()).toBe(0)
  } finally { vi.useRealTimers() }
})

it('words a cancelled step-up on the operation page as its own message, not as a failed action', async () => {
  const stuck = { ...operation, type: 'backup', status: 'needs_intervention', stage: 'needs_intervention', reason: 'shared_execution_needs_attention', abandonment: null }
  const detail = await page('operations/[id].vue', stuck, 'shared')
  detail.state.abandonOpen.value = true
  detail.state.failedAction.value = { action: 'abandon', cause: new StepUpCancelled() }
  expect(detail.state.errorKeyOf('abandon')).toBe('adminAuth.stepUp.cancelled')
  detail.state.failedAction.value = { action: 'abandon', cause: { statusCode: 500 } }
  expect(detail.state.errorKeyOf('abandon')).toBe('vendor.errors.action')
})
