import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { expect, it, vi } from 'vitest'
import * as Vue from 'vue'
import { loadSfc } from './sfc'
import { vendorDemoDropInputSchema } from '@liwan/commercial-contracts'
import { PLATFORM_READ_MAX_PAGE, PLATFORM_READ_PAGE_SIZE } from '@liwan/commercial-contracts/platform/read'
import { failureKey, StepUpCancelled } from '../../composables/useStepUp'
import { formatBusinessDateTime } from '../../utils/vendorTime'

const slug = 'demo-012345abcdef'
const demo = { slug, state: 'active', cleanup: 'not_requested', created_at: '2026-12-29T12:00:00.000Z', expires_at: '2026-12-30T12:00:00.000Z', extended_count: 0 }
function panel(options: { allowed?: boolean; hydrated?: boolean; lang?: 'ar' | 'en'; total?: number; items?: typeof demo[] } = {}) {
  const allowed = Vue.ref(options.allowed ?? true), hydrated = Vue.ref(options.hydrated ?? true)
  const list = { items: options.items ?? [demo], total: options.total ?? 1, page: 1, page_size: 25, capacity: { used: 1, limit: 5 } }
  const request = vi.fn(async (path: string, _options?: unknown) => path === 'demos' ? list : { slug, outcome: 'dropped' })
  const data = Vue.ref(list), error = Vue.ref(null), pending = Vue.ref(false)
  const route = Vue.reactive({ query: {} as Record<string, string>, path: '/operations' })
  const replace = vi.fn()
  let load: () => Promise<unknown>
  const refresh = vi.fn(async () => { data.value = await load() as typeof list })
  const messages = JSON.parse(readFileSync(resolve(import.meta.dirname, `../../../i18n/locales/${options.lang ?? 'en'}/vendor.json`), 'utf8'))
  const t = (key: string, params: Record<string, unknown> = {}) => String(key.split('.').reduce((obj: any, part) => obj?.[part], messages) ?? key).replace(/\{(\w+)\}/g, (_, name) => String(params[name]))
  const fixture = loadSfc('components/vendor/DemoOperationsPanel.vue', {
    vendorDemoDropInputSchema, PLATFORM_READ_MAX_PAGE, PLATFORM_READ_PAGE_SIZE, failureKey, formatBusinessDateTime,
    useI18n: () => ({ t }), useVendorApi: () => ({ request }), useVendorContext: () => ({ can: () => allowed.value }), useHydrated: () => hydrated,
    useRoute: () => route, useRouter: () => ({ replace }),
    useAsyncData: (_key: unknown, fn: () => Promise<unknown>) => { load = fn; return { data, error, pending, refresh } },
  }).mount({})
  return { ...fixture, allowed, hydrated, request, refresh, replace, data, route, load: () => load() }
}
it('shows the Arabic platform name and operational slug only to authorized staff', async () => {
  const allowed = panel({ lang: 'ar' })
  expect((await allowed.render()).html).toContain('منصة التجارب')
  expect((await allowed.render()).html).toContain(slug)
  const denied = panel({ allowed: false })
  await denied.load()
  expect(denied.request).not.toHaveBeenCalled()
  expect((await denied.render()).html).not.toContain(slug)
})
it('requires hydration, live permission, a reason and exact typed target', async () => {
  const view = panel({ hydrated: false })
  view.state.openStop(demo)
  expect(view.state.target.value).toBeNull()
  view.hydrated.value = true
  view.state.openStop(demo)
  await view.state.stopDemo()
  view.state.reason.value = 'Abusive uploads'
  view.state.confirmSlug.value = 'demo-aaaaaaaaaaaa'
  await view.state.stopDemo()
  expect(view.request).not.toHaveBeenCalled()
  view.state.confirmSlug.value = slug
  view.allowed.value = false
  await view.state.stopDemo()
  expect(view.request).not.toHaveBeenCalled()
})
it('keeps the inline confirmation disabled until its target and reason match, and protects typed input', async () => {
  const view = panel()
  view.state.openStop(demo)
  expect((await view.render()).captured.find(node => node.name === 'SharedInlineConfirm')?.attrs.disabled).toBe(true)
  view.state.reason.value = 'Abusive uploads'
  view.state.confirmSlug.value = slug
  const ready = await view.render()
  expect(ready.captured.find(node => node.name === 'SharedInlineConfirm')?.attrs.disabled).toBe(false)
  expect(ready.captured.find(node => node.name === 'SharedUnsavedChanges')?.attrs.dirty).toBe(true)
  expect(ready.captured.filter(node => node.name === 'UFormField').map(node => node.attrs.label)).toEqual(['Reason for ending the demo', `Type ${slug} to confirm`])
  view.state.setPage(2)
  expect(view.replace).not.toHaveBeenCalled()
})
it('sends only typed target and reason, refreshes server truth and reports pending cleanup', async () => {
  const view = panel()
  view.state.openStop(demo)
  view.state.reason.value = '  Abusive uploads  '
  view.state.confirmSlug.value = slug
  await view.state.stopDemo()
  expect(view.request).toHaveBeenCalledWith(`demos/${slug}/drop`, { method: 'POST', body: { confirm_slug: slug, reason: 'Abusive uploads' } })
  expect(view.refresh).toHaveBeenCalledOnce()
  expect(view.state.target.value).toBeNull()
  expect((await view.render()).html).toContain('Cleanup is pending')
})
it('preserves typed fields after cancelled step-up and never offers stop for ended rows', async () => {
  const view = panel()
  view.state.openStop({ ...demo, state: 'dropped' })
  expect(view.state.target.value).toBeNull()
  view.state.openStop(demo)
  view.state.reason.value = 'Abusive uploads'
  view.state.confirmSlug.value = slug
  view.request.mockRejectedValueOnce(new StepUpCancelled())
  await view.state.stopDemo()
  expect(view.state.reason.value).toBe('Abusive uploads')
  expect(view.state.target.value.slug).toBe(slug)
  expect(view.state.actionErrorKey.value).toBe('adminAuth.stepUp.cancelled')
})
it('keeps pagination on an empty later page and carries other operation filters', async () => {
  const view = panel({ total: 26, items: [] })
  view.route.query = { tenant_id: 'existing-filter', demos_page: '2' }
  expect(view.state.pages.value).toBe(2)
  view.state.setPage(1)
  expect(view.replace).toHaveBeenCalledWith({ path: '/operations', query: { tenant_id: 'existing-filter', demos_page: undefined } })
})
