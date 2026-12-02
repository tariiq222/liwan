import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, parse } from '@vue/compiler-sfc'
import { renderToString } from 'vue/server-renderer'
import ts from 'typescript'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { HelpdeskPortalTicketSchema, type HelpdeskPortalTicket } from '@liwan/contracts'
import { vueBindings } from '../../../../tests/vueBindings'

function compile(inline: boolean) {
  const filename = resolve(import.meta.dirname, '../[id].vue')
  const descriptor = parse(readFileSync(filename, 'utf8'), { filename }).descriptor
  const script = compileScript(descriptor, { id: 'SupportPortalPage', inlineTemplate: inline }).content
    .replace(/^import\s*\{([^}]*)\}\s*from\s*['"]vue['"];?\s*$/gm, (_, names: string) => `const {${names.replace(/ as /g, ': ')}} = Vue`)
    .replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '').replace('export default', 'return')
  return ts.transpileModule(script, { compilerOptions: { module: ts.ModuleKind.None, target: ts.ScriptTarget.ES2022 } }).outputText
}

const TICKET: HelpdeskPortalTicket = {
  number: 'HD-0014',
  subject: 'تعذّر تسجيل الدخول',
  description: '<p>تظهر رسالة خطأ عند الدخول</p>',
  stage: { name: 'قيد المتابعة', closed: false },
  priority: 'normal',
  company: { name: 'شركة المدار', logo: false, phone: '+966501112233', email: 'support@almadar.sa' },
  created_at: '2026-11-15T08:00:00Z',
  closed_at: null,
  messages: [
    { id: 101, author: '', body: '<p>أحتاج مساعدة</p>', created_at: '2026-11-15T08:05:00Z', from_customer: true },
    { id: 102, author: 'فهد السالم', body: '<p>نعمل على المشكلة</p>', created_at: '2026-11-15T08:15:00Z', from_customer: false },
  ],
  actions: { reply: true, close: true },
}

interface MountOptions {
  params?: Record<string, string>
  query?: Record<string, string>
  data?: HelpdeskPortalTicket | null
  error?: unknown
  isError?: boolean
  isFetching?: boolean
}

function createHarness(options: MountOptions = {}) {
  const setQueryData = vi.fn()
  const $api = vi.fn()
  const heads: Array<() => { title?: string }> = []
  let queryConfig: { enabled: Vue.ComputedRef<boolean>; queryKey: Vue.ComputedRef<readonly unknown[]> } | null = null
  const mutations: Array<{ mutationFn: (vars: unknown) => Promise<unknown>; onSuccess: (saved: HelpdeskPortalTicket, vars: unknown) => void }> = []
  const route = Vue.reactive({ params: { ...(options.params ?? { id: '14' }) }, query: { ...(options.query ?? { token: 'tok-14' }) } })

  const pageState = {
    data: Vue.ref(options.data ?? null),
    error: Vue.ref(options.error ?? null),
    isError: Vue.ref(options.isError ?? false),
    isFetching: Vue.ref(options.isFetching ?? false),
    refetch: vi.fn(),
  }

  const globals = {
    Vue,
    ...vueBindings,
    HelpdeskPortalTicketSchema,
    definePageMeta: () => {},
    formatDateTime: (value: string, tz?: string) => `${value.slice(0, 16)}@${tz ?? 'local'}`,
    useRoute: () => route,
    useI18n: () => ({ t: (key: string, params?: Record<string, string>) => (params ? `${key}:${Object.values(params).join(',')}` : key) }),
    useApi: () => ({ $api }),
    useQueryClient: () => ({ setQueryData }),
    useHydrated: () => Vue.ref(true),
    useLocaleChoice: () => ({ other: Vue.ref({ code: 'en', name: 'English' }), choose: vi.fn() }),
    useBranding: () => ({ branding: Vue.ref({ name: 'شركة المدار', logo_url: null }) }),
    useHead: (fn: () => { title?: string }) => { heads.push(fn) },
    useQuery: (config: { enabled: Vue.ComputedRef<boolean>; queryKey: Vue.ComputedRef<readonly unknown[]> }) => {
      queryConfig = config
      return pageState
    },
    useMutation: (config: { mutationFn: (vars: unknown) => Promise<unknown>; onSuccess: (saved: HelpdeskPortalTicket, vars: unknown) => void }) => {
      mutations.push(config)
      return {
        isPending: Vue.ref(false),
        mutateAsync: async (vars: unknown) => {
          const saved = await config.mutationFn(vars) as HelpdeskPortalTicket
          config.onSuccess(saved, vars)
          return saved
        },
      }
    },
  }

  const setup = () => {
    const component = new Function(...Object.keys(globals), compile(false))(...Object.values(globals))
    return component.setup({}, { expose: () => {}, emit: () => {} }) as {
      body: Vue.Ref<string>
      failure: Vue.Ref<string | null>
      confirming: Vue.Ref<boolean>
      send: () => Promise<void>
      closeTicket: () => Promise<void>
    }
  }

  const render = async () => {
    const component = new Function(...Object.keys(globals), compile(true))(...Object.values(globals))
    const app = Vue.createSSRApp(component)
    const passthrough = (tag: string) => Vue.defineComponent({ inheritAttrs: true, setup: (_, { slots }) => () => Vue.h(tag, {}, [slots.actions?.(), slots.default?.()]) })
    app.component('SharedStandalonePage', passthrough('article'))
    app.component('SharedRecordSection', Vue.defineComponent({ props: ['title'], setup: (props, { attrs, slots }) => () => Vue.h('section', { 'data-testid': attrs['data-testid'] }, [props.title, slots.actions?.(), slots.default?.()]) }))
    app.component('SharedSubCard', Vue.defineComponent({ props: ['as', 'tone'], setup: (props, { attrs, slots }) => () => Vue.h(props.as || 'div', { 'data-testid': attrs['data-testid'], 'data-tone': props.tone }, slots.default?.()) }))
    app.component('SharedStatusBadge', Vue.defineComponent({ props: ['label', 'tone', 'size'], setup: (props, { attrs }) => () => Vue.h('span', { 'data-testid': attrs['data-testid'], 'data-tone': props.tone, 'data-size': props.size }, props.label) }))
    app.component('SharedRichText', Vue.defineComponent({ props: ['html'], setup: (props) => () => Vue.h('div', props.html) }))
    app.component('SharedEmptyState', Vue.defineComponent({ props: ['title'], setup: (props) => () => Vue.h('p', props.title) }))
    app.component('SharedLoadingSkeleton', Vue.defineComponent({ setup: () => () => Vue.h('div', { 'data-testid': 'skeleton' }) }))
    app.component('SharedInlineConfirm', passthrough('div'))
    app.component('UAlert', Vue.defineComponent({ props: ['title', 'description'], setup: (props, { attrs }) => () => Vue.h('div', { 'data-testid': attrs['data-testid'] }, [props.title, ' ', props.description]) }))
    app.component('UButton', Vue.defineComponent({ props: ['label', 'disabled'], setup: (props, { attrs }) => () => Vue.h('button', { 'data-testid': attrs['data-testid'], disabled: props.disabled }, props.label) }))
    app.component('UFormField', Vue.defineComponent({ props: ['label', 'hint'], setup: (props, { slots }) => () => Vue.h('div', [props.label, props.hint, slots.default?.()]) }))
    app.component('UTextarea', Vue.defineComponent({ props: ['modelValue'], setup: (_, { attrs }) => () => Vue.h('textarea', attrs) }))
    app.component('UIcon', Vue.defineComponent({ setup: () => () => Vue.h('span') }))
    return renderToString(app)
  }

  return { render, setup, route, setQueryData, $api, heads, getQueryConfig: () => queryConfig, mutations }
}

describe('support/[id] customer portal', () => {
  it('marks a missing token or bad id as invalid without querying the server', async () => {
    const harness = createHarness({ params: { id: '14' }, query: {} })
    const html = await harness.render()
    expect(harness.getQueryConfig()?.enabled.value).toBe(false)
    expect(html).toContain('data-testid="helpdesk-portal-invalid"')
    expect(html).not.toContain('helpdesk-portal-unavailable')
  })

  it('treats 404/403/400 as invalid link, and 500/429/network as retryable unavailable', async () => {
    for (const status of [404, 403, 400]) {
      const html = await createHarness({ isError: true, error: { status } }).render()
      expect(html).toContain('data-testid="helpdesk-portal-invalid"')
      expect(html).not.toContain('helpdesk-portal-retry')
    }
    for (const error of [{ status: 500 }, { status: 429 }, new Error('offline')]) {
      const html = await createHarness({ isError: true, error }).render()
      expect(html).toContain('data-testid="helpdesk-portal-unavailable"')
      expect(html).toContain('data-testid="helpdesk-portal-retry"')
      expect(html).not.toContain('helpdesk-portal-invalid')
    }
  })

  it('renders branded ticket header, isolated number, message role styling without duplicate blank author, and company contact', async () => {
    const harness = createHarness({ data: TICKET })
    const html = await harness.render()
    expect(harness.heads.at(-1)?.().title).toBe('helpdesk.portal.ticketTitle:HD-0014 — شركة المدار')
    expect(html).toContain('data-testid="portal-locale-switch"')
    expect(html).toContain('<bdi dir="ltr" class="tabular-nums">HD-0014</bdi>')
    expect(html).toContain('2026-11-15T08:00@Asia/Riyadh')
    expect(html).toContain('data-testid="helpdesk-portal-refresh"')
    expect(html).toContain('data-testid="helpdesk-portal-message-101" data-tone="tinted"')
    expect(html.match(/helpdesk\.portal\.you/g)).toHaveLength(1)
    expect(html).toContain('data-testid="helpdesk-portal-message-102" data-tone="default"')
    expect(html).toContain('helpdesk.portal.supportTeam')
    expect(html).toContain('data-testid="helpdesk-portal-author">فهد السالم</span>')
    expect(html).toContain('tel:+966501112233')
    expect(html).toContain('mailto:support@almadar.sa')
    expect(html).not.toContain('data-size="xs"')
  })

  it('hides empty description and shows closed notice when ticket is closed', async () => {
    const closed: HelpdeskPortalTicket = {
      ...TICKET,
      description: '   ',
      stage: { name: 'مغلقة', closed: true },
      closed_at: '2026-11-16T09:00:00Z',
      actions: { reply: false, close: false },
    }
    const html = await createHarness({ data: closed }).render()
    expect(html).not.toContain('helpdesk-portal-description')
    expect(html).toContain('data-testid="helpdesk-portal-closed"')
    expect(html).toContain('helpdesk.portal.closedAt:2026-11-16T09:00@Asia/Riyadh')
    expect(html).not.toContain('data-testid="helpdesk-portal-reply"')
    expect(html).not.toContain('data-testid="helpdesk-portal-close"')
  })

  it('writes reply/close results to the originating ticket cache key and resets or preserves state safely across route changes', async () => {
    const harness = createHarness({ data: TICKET })
    const state = harness.setup()
    const updated = { ...TICKET, stage: { name: 'مغلقة', closed: true }, actions: { reply: false, close: false } }

    // Same-ticket completion updates cache and clears local state.
    state.body.value = 'مرحبا'
    state.confirming.value = true
    harness.mutations[0]!.onSuccess(updated, { ticketId: 14, token: 'tok-14', body: 'مرحبا' })
    harness.mutations[1]!.onSuccess(updated, { ticketId: 14, token: 'tok-14' })
    expect(harness.setQueryData).toHaveBeenNthCalledWith(1, ['helpdesk', 'portal', 14, 'tok-14'], updated)
    expect(harness.setQueryData).toHaveBeenNthCalledWith(2, ['helpdesk', 'portal', 14, 'tok-14'], updated)
    expect(state.body.value).toBe('')
    expect(state.confirming.value).toBe(false)

    // Route change resets draft, error, and close confirmation.
    state.body.value = 'مسودة التذكرة 14'
    state.failure.value = 'خطأ قديم'
    state.confirming.value = true
    harness.route.params.id = '15'
    harness.route.query.token = 'tok-15'
    await Vue.nextTick()
    expect(state.body.value).toBe('')
    expect(state.failure.value).toBeNull()
    expect(state.confirming.value).toBe(false)

    // Late completion from ticket 14 must write to ticket 14's cache key and leave ticket 15's local draft intact.
    state.body.value = 'مسودة التذكرة 15'
    state.confirming.value = true
    harness.mutations[0]!.onSuccess(updated, { ticketId: 14, token: 'tok-14', body: 'رد متأخر' })
    harness.mutations[1]!.onSuccess(updated, { ticketId: 14, token: 'tok-14' })
    expect(harness.setQueryData).toHaveBeenNthCalledWith(3, ['helpdesk', 'portal', 14, 'tok-14'], updated)
    expect(harness.setQueryData).toHaveBeenNthCalledWith(4, ['helpdesk', 'portal', 14, 'tok-14'], updated)
    expect(state.body.value).toBe('مسودة التذكرة 15')
    expect(state.confirming.value).toBe(true)
  })
})
