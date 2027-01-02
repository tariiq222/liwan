import { resolve } from 'node:path'
import * as vueQuery from '@tanstack/vue-query'
import * as Vue from 'vue'
import { vi } from 'vitest'
import type { ZodType } from 'zod'
import { IntegrationSiteSchema, type IntegrationConnectionList, type IntegrationSite, type IntegrationSiteComponentDefinitionList, type IntegrationSiteUpdate } from '@liwan/contracts'
import * as errorState from '@liwan/ui/app/utils/errorState'
import * as pageHeaderTag from '@liwan/ui/app/utils/pageHeaderTag'
import { createHostNode, findNode, findNodes, hostRenderer, type HostNode } from '@liwan/ui/test/helpers/hostRenderer'
import { DEFAULT_STUBS, fakeT, loadShared, type SharedRenderOptions } from '@liwan/ui/test/helpers/renderShared'
import { ApiError } from '../../../composables/useApi'
import * as useIntegrationConnections from '../../../composables/useIntegrationConnections'
import * as useIntegrationProviders from '../../../composables/useIntegrationProviders'
import * as useIntegrationSites from '../../../composables/useIntegrationSites'
import * as useIntegrationSitesAccess from '../../../composables/useIntegrationSitesAccess'
import * as accessPolicy from '../../../utils/accessPolicy'
import * as integrationKeys from '../../../utils/integrationKeys'
import * as integrationLabels from '../../../utils/integrationLabels'
import * as integrationSites from '../../../utils/integrationSites'
import { identity } from '../../../utils/__tests__/renderGated'
import ar from '../../../../i18n/locales/ar/integrations.json'
import { companySite, connections, providers, SITE_KEY_VALUE, siteComponents, siteOptions, turnstile, turnstileProvider } from '../../../../stories/settings/integrationFixtures'

// Mounts the pages of a website with their real components, composables and query cache over an in-memory server that
// keeps the revision rule of `controllers/sites.py`. Only the Nuxt UI primitives and the page frame are stand-ins.

const APP = resolve(import.meta.dirname, '../../..')
const SETTINGS = resolve(APP, 'components/settings')

const CHILDREN = ['IntegrationSiteForm', 'IntegrationSiteDetails', 'IntegrationSiteComponents', 'IntegrationSiteComponentFields', 'IntegrationSiteValueField', 'IntegrationSiteOptionsAlert', 'IntegrationSiteSettingsFields', 'IntegrationKeyValueReveal']

/** Every key of the Arabic locale file the site pages load, flat. */
function flatten(tree: Record<string, unknown>, prefix = ''): Record<string, string> {
  return Object.fromEntries(Object.entries(tree).flatMap(([key, value]) =>
    typeof value === 'string' ? [[`${prefix}${key}`, value]] : Object.entries(flatten(value as Record<string, unknown>, `${prefix}${key}.`))))
}
export const messages = flatten(ar)

export interface SiteServer {
  site: IntegrationSite
  definitions: IntegrationSiteComponentDefinitionList
  /** The bodies of the writes that reached it, refused or not. */
  writes: { method: string; path: string; body: Record<string, unknown> }[]
  /** Answer the next write (or read of a path) with this refusal. */
  refuseWrite: ApiError | null
  refuseRead: Record<string, ApiError>
  /** Writes wait for this before they are answered. */
  held: Promise<void> | null
  /** What another admin saves meanwhile. */
  elsewhere: (change: Partial<IntegrationSite>) => void
  $api: <T>(path: string, options?: { method?: string; body?: unknown; schema?: ZodType<T> }) => Promise<T>
}

export function siteServer(site: IntegrationSite = companySite): SiteServer {
  const accounts: IntegrationConnectionList = { items: [...connections.items, turnstile], total: connections.total + 1 }
  const server: SiteServer = {
    site, definitions: siteComponents, writes: [], refuseWrite: null, refuseRead: {}, held: null,
    elsewhere(change) { server.site = IntegrationSiteSchema.parse({ ...server.site, ...change, revision: server.site.revision + 1 }) },
    async $api(path, { method = 'GET', body, schema } = {}) {
      const at = path.replace('/api/v1/integrations', '')
      const answer = (value: unknown) => (schema ? schema.parse(value) : value) as never
      if (method === 'GET') {
        const refusal = Object.entries(server.refuseRead).find(([part]) => at.startsWith(part))
        if (refusal) throw refusal[1]
        if (at === '/site-components') return answer(server.definitions)
        if (at.startsWith('/site-components/')) return answer(siteOptions)
        if (at === '/connections') return answer(accounts)
        if (at === '/providers') return answer({ items: [...providers.items, turnstileProvider], total: providers.total + 1 })
        if (at === `/sites/${server.site.id}`) return answer(server.site)
        throw new ApiError(404, 'not_found', 'not found')
      }
      const sent = (body ?? {}) as Record<string, unknown>
      server.writes.push({ method, path: at, body: sent })
      await server.held
      const refusal = server.refuseWrite
      if (refusal) {
        server.refuseWrite = null
        throw refusal
      }
      if (method === 'POST') return answer({ site: server.site, value: SITE_KEY_VALUE })
      if (method === 'DELETE') return answer(undefined)
      if (sent.revision !== server.site.revision) throw new ApiError(409, 'conflict', 'The website changed; reload before saving')
      if (method === 'PUT') {
        const key = at.split('/').at(-1)!
        server.elsewhere({ components: server.site.components.map(item => (item.key === key ? { ...item, enabled: sent.enabled === true } : item)) })
        return answer(server.site)
      }
      const { name, active, allowed_origins, visitor_limit_per_minute } = sent as unknown as IntegrationSiteUpdate
      server.elsewhere({
        ...(name === undefined ? {} : { name }),
        ...(active === undefined ? {} : { active }),
        ...(visitor_limit_per_minute === undefined ? {} : { visitor_limit_per_minute }),
        ...(allowed_origins === undefined ? {} : { key: { ...server.site.key, allowed_origins } }),
      })
      return answer(server.site)
    },
  }
  return server
}

const box = (tag: string, ...texts: string[]) => Vue.defineComponent({
  inheritAttrs: false,
  setup: (_, { attrs, slots }) => () => Vue.h(tag, attrs, [...texts.map(name => attrs[name] as string | undefined), slots.actions?.(), slots.default?.()]),
})

/** Stand-ins that keep what a reader sees (labels, errors, hints) and what a control answers to. */
const stubs: Record<string, Vue.Component> = {
  ...DEFAULT_STUBS,
  ...Object.fromEntries(['UInput', 'UTextarea', 'USelect', 'USwitch', 'SharedUnsavedChanges'].map(name => [name, box(name)])),
  ...Object.fromEntries(['SharedRecordSection', 'SharedFormSection', 'SharedActionModal'].map(name => [name, box('section', 'title')])),
  ...Object.fromEntries(['UForm', 'SharedFormActions', 'SharedSubCard'].map(name => [name, box('div')])),
  UButton: box('button', 'label'),
  UFormField: box('label', 'label', 'description', 'error'),
  SharedStatusBadge: box('b', 'label'),
  SharedSettingRow: box('div', 'label', 'disabled-reason'),
  SharedInlineConfirm: Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs }) => () => Vue.h('button', { 'data-testid': 'inline-confirm-action', onClick: attrs.onConfirm }) }),
  SubscriptionLockedApplication: box('aside', 'application', 'cause', 'audience'),
}
const pageHeader = Vue.defineComponent({ props: ['title'], setup: props => () => Vue.h('h1', props.title) })

export const textOf = (node: HostNode): string => [node.type === 'comment' ? '' : node.text ?? '', ...node.children.map(textOf)].join(' ')

export interface MountOptions {
  server?: SiteServer
  /** The id in the address. */
  id?: string
  capabilities?: readonly string[]
  featuresOff?: readonly string[]
  /** Features switched off but kept for reading. */
  retained?: readonly string[]
  /** The cache of a page mounted before in the same session. */
  queryClient?: vueQuery.QueryClient
}

const mounted: (() => void)[] = []
export function unmountAll() {
  for (const unmount of mounted.splice(0)) unmount()
}

/** Timers of the query cache run as macrotasks: a few turns settle a request, its cache write and the render. */
export async function settle() {
  for (let turn = 0; turn < 8; turn += 1) await new Promise(done => setTimeout(done, 0))
}

/** One page of `pages/settings/integrations/sites`, settled. */
export async function mountSitePage(page: 'new' | '[id]', options: MountOptions = {}) {
  const server = options.server ?? siteServer()
  const me = Vue.ref(identity(true, options.capabilities, options.featuresOff, options.retained))
  const queryClient = options.queryClient ?? new vueQuery.QueryClient({ defaultOptions: { queries: { staleTime: 5_000 } } })
  const visited: string[] = []
  const t = fakeT(messages)
  const globals = {
    watch: Vue.watch, toValue: Vue.toValue, computed: Vue.computed, ref: Vue.ref, shallowRef: Vue.shallowRef,
    useApi: () => ({ $api: server.$api }),
    useI18n: () => ({ t, te: (key: string) => key in messages }),
    useMe: () => ({ me }),
    useAccess: () => ({ can: (capability: string) => accessPolicy.canReach(me.value, capability) }),
    useRoute: () => ({ params: { id: options.id ?? String(server.site.id) }, path: `/settings/integrations/sites/${options.id ?? server.site.id}`, query: {} }),
    useToast: () => ({ add: () => undefined }),
    useClipboard: () => ({ copy: async () => undefined }),
    navigateTo: async (to: string) => { visited.push(to) },
  }
  for (const [name, value] of Object.entries(globals)) vi.stubGlobal(name, value)
  vi.stubGlobal('window', { location: { origin: 'https://acme.example' } })
  vi.stubGlobal('document', { getElementById: () => null })

  const loaded: SharedRenderOptions = { messages, globals, stubs }
  const shared = { ...loaded, modules: { '../../../utils/errorState': errorState, './PageHeader.vue': { __esModule: true, default: pageHeader }, './PageContainer.vue': { __esModule: true, default: box('main') } } }
  const component = (name: string): object => ({ __esModule: true, default: loadShared(resolve(SETTINGS, `${name}.vue`), pageOptions) })
  const pageOptions = {
    ...loaded,
    modules: {
      '@tanstack/vue-query': vueQuery,
      '@liwan/ui/app/utils/formatDate': { formatDateTime: (value: string) => value },
      '@liwan/ui/app/utils/pageHeaderTag': pageHeaderTag,
      '@/composables/useApi': { ApiError },
      '@/composables/useIntegrationSites': useIntegrationSites,
      '@/composables/useIntegrationSitesAccess': useIntegrationSitesAccess,
      '@/composables/useIntegrationConnections': useIntegrationConnections,
      '@/composables/useIntegrationProviders': useIntegrationProviders,
      '@/utils/integrationKeys': integrationKeys,
      '@/utils/integrationLabels': integrationLabels,
      '@/utils/integrationSites': integrationSites,
    },
  }
  // Each child component is compiled for real, on first use.
  for (const name of CHILDREN) {
    for (const path of [`./${name}.vue`, `@/components/settings/${name}.vue`]) Object.defineProperty(pageOptions.modules, path, { get: () => component(name) })
  }

  const app = hostRenderer.createApp(loadShared(resolve(APP, `pages/settings/integrations/sites/${page}.vue`), pageOptions))
  app.use(vueQuery.VueQueryPlugin, { queryClient })
  app.config.globalProperties.$t = t as never
  ;(app.config.globalProperties as Record<string, unknown>).navigateTo = globals.navigateTo
  for (const [name, stub] of Object.entries(stubs)) app.component(name, stub)
  for (const name of ['RecordPage', 'PageState', 'ForbiddenState']) app.component(`Shared${name}`, loadShared(name, shared))
  const root = createHostNode()
  app.mount(root)
  let open = true
  const unmount = () => {
    if (open) app.unmount()
    open = false
  }
  mounted.push(() => { unmount(); queryClient.clear() })
  await settle()

  const node = (id: string) => findNode(root, candidate => candidate.props['data-testid'] === id)
  const nodes = (id: string) => findNodes(root, candidate => candidate.props['data-testid'] === id)
  return {
    server, queryClient, node, visited, unmount,
    text: () => textOf(root),
    has: (slot: string) => findNode(root, candidate => candidate.props['data-slot'] === slot) !== undefined,
    /** What a control shows; `v-model` and `:model-value` reach a stand-in under different names. */
    value: (id: string) => node(id)!.props.modelValue ?? node(id)!.props['model-value'],
    /** The page asks before it is left. */
    dirty: () => findNodes(root, candidate => candidate.type === 'SharedUnsavedChanges').some(candidate => candidate.props.dirty === true),
    click: async (id: string) => { await (node(id)!.props.onClick as () => unknown)(); await settle() },
    /** `at` picks one of the controls that share an id, the rows of a field. */
    type: async (id: string, value: unknown, at = 0) => { (nodes(id)[at]!.props['onUpdate:modelValue'] as (next: unknown) => void)(value); await settle() },
    heading: () => findNode(root, candidate => candidate.type === 'h1')?.text,
    submit: async () => { await (node('integration-site-form')!.props.onSubmit as () => unknown)(); await settle() },
    /** What the window does when it gets the focus back. */
    refocus: async () => { await queryClient.refetchQueries({ type: 'active' }); await settle() },
  }
}
