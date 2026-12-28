import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { AdminLoginSchema, WorkspaceSlugSchema } from '@liwan/contracts'
import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import { ApiError } from '../../../composables/useApi'
import { subscriptionFormField, subscriptionRefusalKey } from '../../../composables/subscriptions/subscriptionsErrors'
import { foundingSubscription } from '../../../../stories/subscriptions/subscriptionsFixtures'
import { SUBSCRIPTION_REASON_MAX } from '../../../composables/subscriptions/subscriptionsDraft'
import { vueBindings } from '../../../../tests/vueBindings'

function setup(options: { manage?: boolean; delivered?: boolean; ended?: boolean; hydrated?: boolean; pending?: boolean; run?: ReturnType<typeof vi.fn> } = {}) {
  const filename = resolve(import.meta.dirname, '../[id]/edit.vue')
  const script = compileScript(parse(readFileSync(filename, 'utf8'), { filename }).descriptor, { id: 'founding-edit' }).content
    .replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '').replace('export default', 'return')
  const code = ts.transpileModule(script, { compilerOptions: { module: ts.ModuleKind.None, target: ts.ScriptTarget.ES2022 } }).outputText
  const record = Vue.ref({ ...foundingSubscription, id: 3, revision: 5, admin: { name: 'Sara', login: 'sara@example.com' }, workspace_slug: 'old-name', delivery_state: options.delivered ? 'delivered' : 'failed', status: options.ended ? 'ended' : 'founding' })
  const route = Vue.reactive({ params: { id: '3' }, query: { returnTo: '/subscriptions/3?returnTo=%2Fsubscriptions%3Fstatus%3Dfounding' }, hash: '' })
  const run = options.run ?? vi.fn().mockResolvedValue(record.value)
  const navigate = vi.fn()
  const globals = {
    ...vueBindings, _defineComponent: Vue.defineComponent,
    AdminLoginSchema, WorkspaceSlugSchema, safeReturnTo, ApiError, subscriptionFormField, subscriptionRefusalKey, SUBSCRIPTION_REASON_MAX,
    saveErrorMessage: () => 'save failed', focusFormField: () => false,
    useRoute: () => route, useI18n: () => ({ t: (key: string) => key }), useAccess: () => ({ can: () => options.manage !== false }),
    useHydrated: () => Vue.ref(options.hydrated !== false),
    useSubscription: () => ({ data: record, error: Vue.ref(null), isLoading: Vue.ref(false), refetch: vi.fn(async () => ({ error: null, data: record.value })) }),
    useEditSubscription: () => ({ mutateAsync: run, isPending: Vue.ref(options.pending === true) }), navigateTo: navigate,
  }
  const component = new Function(...Object.keys(globals), code)(...Object.values(globals))
  const page = component.setup({}, { expose: () => {} })
  return { page, record, route, run, navigate }
}

describe('subscription founding edit page logic', () => {
  it('saves the displayed revision and changes, then returns to detail with list filters', async () => {
    const { page, run, navigate } = setup()
    page.adminLogin.value = ' new@example.com '
    page.workspaceSlug.value = 'NEW-NAME'
    page.reason.value = 'correct before delivery'
    await page.save()
    expect(run).toHaveBeenCalledWith({ id: 3, body: { admin_login: 'new@example.com', workspace_slug: 'new-name', reason: 'correct before delivery', expected_revision: 5 } })
    expect(navigate).toHaveBeenCalledWith('/subscriptions/3?returnTo=%2Fsubscriptions%3Fstatus%3Dfounding', { replace: true })
    expect(page.dirty.value).toBe(false)
  })
  it.each([{ manage: false }, { delivered: true }, { ended: true }, { hydrated: false }, { pending: true }])('refuses writes when unavailable: %s', async (options) => {
    const { page, run } = setup(options)
    page.adminLogin.value = 'new@example.com'; page.reason.value = 'correct'
    await page.save()
    expect(run).not.toHaveBeenCalled()
  })
  it('validates email, slug and reason without sending', async () => {
    const { page, run } = setup()
    page.adminLogin.value = ''; page.workspaceSlug.value = '12'; page.reason.value = ''
    await page.save()
    expect(page.summaryErrors.value).toHaveLength(3)
    expect(run).not.toHaveBeenCalled()
  })
  it('keeps dirty values and their revision on background refresh, and blocks repeated stale saves', async () => {
    const run = vi.fn().mockRejectedValue(new ApiError(409, 'conflict', 'x', undefined, { reason: 'revision_changed' }))
    const { page, record } = setup({ run })
    page.adminLogin.value = 'mine@example.com'; page.reason.value = 'correct'
    record.value = { ...record.value, revision: 6, admin: { ...record.value.admin, login: 'other@example.com' } }
    await Vue.nextTick()
    expect(page.adminLogin.value).toBe('mine@example.com')
    await page.save(); await page.save()
    expect(run).toHaveBeenCalledTimes(1)
    expect(run.mock.calls[0]![0].body.expected_revision).toBe(5)
    expect(page.dirty.value).toBe(true)
  })
  it('clears an optional address while preserving an unchanged older login', async () => {
    const { page, record, run } = setup()
    record.value = { ...record.value, admin: { name: 'Sara', login: 'older-login' } }
    await Vue.nextTick()
    page.workspaceSlug.value = ''; page.reason.value = 'generate it'
    await page.save()
    expect(run).toHaveBeenCalledWith({ id: 3, body: { workspace_slug: null, reason: 'generate it', expected_revision: 5 } })
  })
  it('reloads the latest revision only after explicitly discarding a stale draft', async () => {
    const run = vi.fn().mockRejectedValue(new ApiError(409, 'conflict', 'x', undefined, { reason: 'revision_changed' }))
    const { page, record } = setup({ run })
    page.adminLogin.value = 'mine@example.com'; page.reason.value = 'correct'
    await page.save()
    record.value = { ...record.value, revision: 6, admin: { name: 'Sara', login: 'other@example.com' } }
    await Vue.nextTick()
    expect(page.adminLogin.value).toBe('mine@example.com')
    await page.reload()
    expect(page.adminLogin.value).toBe('other@example.com')
    expect(page.baseline.value.revision).toBe(6)
    expect(page.stale.value).toBe(false)
    expect(page.dirty.value).toBe(false)
  })
  it('never applies one record draft to a different route id', async () => {
    const { page, route, run } = setup()
    page.adminLogin.value = 'mine@example.com'; page.reason.value = 'correct'
    route.params.id = '4'
    await page.save()
    expect(run).not.toHaveBeenCalled()
  })
})
