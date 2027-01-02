import { readFileSync } from 'node:fs'
import { basename, dirname, relative, resolve } from 'node:path'
import { compileScript, parse } from '@vue/compiler-sfc'
import { renderToString } from '@vue/server-renderer'
import ts from 'typescript'
import * as Vue from 'vue'
import { vi } from 'vitest'
import * as contracts from '@liwan/contracts'
import * as VueUse from '@vueuse/core'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { hasFeature } from '../../modules/registry'
import { canReach, canView } from '../accessPolicy'

// Renders one page or component of apps/web as a given `/me`, under the real access rules: data hooks answer from the
// fixture, child components are drawn as markers, and every drawn component is recorded with what it was passed.

// Plain vitest does not resolve the `@/` alias, which some of the loaded composables use for a value import.
vi.mock('@/modules/registry', () => import('../../modules/registry'))
vi.mock('@/composables/useApi', () => import('../../composables/useApi'))

const APP = resolve(import.meta.dirname, '../..')
const UI = resolve(APP, '../../../packages/ui/app')
/** Composables that put data hooks together: compiled like a component, so that their hooks answer from the fixture too. */
const COMPOSED = ['useInboxBoardAutomation']
const sources = {
  ...import.meta.glob(['../../composables/**/*.ts', '../*.ts', '../../modules/registry.ts', '../../modules/inbox/companyHours.ts', '../../lib/vueQuerySsr.ts', '../../components/**/*.ts']),
  ...import.meta.glob('../../../../../packages/ui/app/utils/*.ts'),
}
const utils = import.meta.glob(['../*.ts', '../../../../../packages/ui/app/utils/*.ts'], { eager: true })

// The feature hooks run for real: they are part of what decides whether a control is offered.
const REAL_HOOKS = /^useInbox(?:Writable|Feature|AnyKindWritable|(?:WhatsApp|TikTok|Team|Flows|Automation|Catalog|Campaigns|ChannelKind)(?:Enabled|Writable|Open)|Module(?:Off|Open)|ChannelKindOff|ChannelRefusal|SharedBox|BoardDraft|BoardSettle|BoardGate)$|^useIntegrationSitesAccess$/
// Slots that take no row or item, so a marker can draw them.
const SLOTS = ['default', 'filters', 'actions', 'action', 'emptyAction', 'add', 'before', 'footer', 'header', 'thread', 'composer', 'list', 'info', 'empty', 'bar', 'aside', 'content']

const FEATURES = [
  'inbox.enabled', 'inbox.whatsapp', 'inbox.tiktok', 'inbox.team', 'inbox.campaigns', 'inbox.flows', 'inbox.automation', 'inbox.catalog', 'inbox.reports',
  'payments.enabled', 'telephony.enabled', 'telephony.queues', 'telephony.ivr', 'integrations.enabled', 'integrations.sites', 'crm.enabled',
]
export const CAPABILITIES = [
  'inbox.conversations.read', 'inbox.conversations.reply', 'inbox.conversations.assign', 'inbox.settings.manage', 'inbox.channels.manage',
  'inbox.campaigns.manage', 'inbox.templates.manage', 'inbox.flows.manage', 'inbox.automation.manage', 'inbox.catalog.manage', 'inbox.reports.read',
  'inbox.orders.manage', 'telephony.use', 'telephony.supervise', 'telephony.manage', 'integrations.read', 'integrations.manage',
]

/** The same holder of every capability, on a tenant that can write the features or can only read them. */
export const identity = (
  writable: boolean, capabilities: readonly string[] = CAPABILITIES, featuresOff: readonly string[] = [], retained: readonly string[] = [],
) => {
  const features = FEATURES.filter(feature => !featuresOff.includes(feature))
  return {
    id: 1, tz: 'Asia/Riyadh', capabilities: [...capabilities], company: { id: 1, name: 'Company' },
    // The tenant's policy, as `/me` carries it: a feature switched off but kept for reading is not in it.
    entitlements: Object.fromEntries(features.map(feature => [feature, !retained.includes(feature)])),
    platform: { readable_features: features, writable_features: writable ? features.filter(feature => !retained.includes(feature)) : [] },
  }
}

export interface GatedCase {
  /** Path under apps/web/app. */
  file: string
  props?: Record<string, unknown>
  /** Props the reader's render adds, for a component whose page hands it the answer (`readonly`). */
  readerProps?: Record<string, unknown>
  params?: Record<string, string>
  /** What a data hook's `data` answers, by hook name. */
  data?: Record<string, unknown>
  /** A hook whose answer is not the query or mutation shape. */
  hooks?: Record<string, (...args: never[]) => unknown>
  stubs?: Record<string, Vue.Component>
  /** Imported child components drawn for real, by file name, with their controls; the rest are markers. */
  real?: string[]
  capabilities?: readonly string[]
  /** Features the tenant did not take, on top of the writer or reader split. */
  featuresOff?: readonly string[]
  /** Features switched off but kept for reading: readable, not writable. */
  retained?: readonly string[]
}

export interface Drawn { name: string; attrs: Record<string, unknown> }

/** What a query or a mutation hook answers: the data given, idle and successful. */
export const answer = (data?: unknown) => ({
  data: Vue.ref(data), error: Vue.ref(null), isPending: Vue.ref(false), isLoading: Vue.ref(false), isFetching: Vue.ref(false),
  isError: Vue.ref(false), isSuccess: Vue.ref(true), variables: Vue.ref(), mutate: () => {}, mutateAsync: async () => {}, refetch: async () => ({}),
})

export async function renderGated(gated: GatedCase, writable: boolean) {
  const props = { ...gated.props, ...(writable ? {} : gated.readerProps) }
  const me = identity(writable, gated.capabilities, gated.featuresOff, gated.retained)
  const drawn: Drawn[] = []
  const marker = (name: string) => Vue.defineComponent({
    name, inheritAttrs: false,
    setup: (_, { attrs, slots }) => () => {
      drawn.push({ name, attrs: Object.fromEntries(Object.entries(attrs).map(([key, value]) => [/^(?:data|aria)-/.test(key) ? key : Vue.camelize(key), value])) })
      return Vue.h('div', SLOTS.map(slot => slots[slot]?.({})))
    },
  })
  const hook = (name: string) => gated.hooks?.[name] ?? (() => answer(gated.data?.[name]))
  const vueQuery = { useQuery: hook('useQuery'), useMutation: hook('useMutation'), useInfiniteQuery: hook('useInfiniteQuery'), useQueryClient: () => ({}), keepPreviousData: undefined }
  /** A real module with its data hooks answered by the fixture. */
  const faked = (module: object) => Object.fromEntries(Object.entries(module).map(([name, value]) =>
    [name, /^use[A-Z]/.test(name) && !REAL_HOOKS.test(name) ? hook(name) : value]))

  const t = (key: string) => key
  const shared: Record<string, unknown> = {
    ...Object.fromEntries(Object.entries(Vue).filter(([name]) => /^[A-Za-z_$][\w$]*$/.test(name) && name !== 'default')),
    ...Object.assign({}, ...Object.values(utils).map(module => faked(module as object))),
    useI18n: () => ({ t, te: () => false, n: String, locale: Vue.ref('ar') }),
    useHydrated: () => Vue.ref(true), useToast: () => ({ add: () => {} }), useId: Vue.useId, useTemplateRef: Vue.useTemplateRef,
    useRoute: () => ({ params: gated.params ?? {}, query: {}, path: '/current', fullPath: '/current', hash: '' }),
    useRouter: () => ({ push: async () => {}, replace: async () => {}, resolve: () => ({ href: '/' }) }),
    useMe: () => ({ me: Vue.ref(me) }),
    useAccess: () => ({ can: (capability: string) => canReach(me, capability), canView: (capability: string) => canView(me, capability) }),
    hasFeature, navigateTo: async () => {},
  }
  // The real feature hooks read these as Nuxt auto-imports.
  vi.stubGlobal('useMe', gated.hooks?.useMe ?? shared.useMe)
  vi.stubGlobal('useAccess', shared.useAccess)
  vi.stubGlobal('useI18n', shared.useI18n)
  vi.stubGlobal('useToast', shared.useToast)
  vi.stubGlobal('computed', Vue.computed)

  /** One `.vue` file compiled against the fixture, its imported modules loaded. */
  const compile = async (filename: string): Promise<Vue.Component> => {
    const script = compileScript(parse(readFileSync(filename, 'utf8'), { filename }).descriptor, { id: filename, inlineTemplate: true }).content
    return (await evaluate(filename, script)).default as Vue.Component
  }
  /** A module's source run with its imports and Nuxt's auto-imports answered. */
  const evaluate = async (filename: string, source: string): Promise<Record<string, unknown>> => {
    const code = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS, esModuleInterop: true } }).outputText
    const modules: Record<string, unknown> = { vue: Vue, '@liwan/contracts': contracts, '@vueuse/core': VueUse, '@tanstack/vue-query': vueQuery }
    for (const [, specifier] of code.matchAll(/require\("([^"]+)"\)/g)) {
      if (!specifier || specifier in modules) continue
      const path = specifier.startsWith('@/') ? resolve(APP, specifier.slice(2))
        : specifier.startsWith('@liwan/ui/app/') ? resolve(UI, specifier.slice('@liwan/ui/app/'.length))
          : resolve(dirname(filename), specifier)
      if (specifier.endsWith('.vue')) {
        const name = basename(specifier, '.vue')
        modules[specifier] = { __esModule: true, default: gated.real?.includes(name) ? await compile(path) : marker(name) }
        continue
      }
      if (COMPOSED.includes(basename(path))) {
        modules[specifier] = await evaluate(`${path}.ts`, readFileSync(`${path}.ts`, 'utf8'))
        continue
      }
      const key = relative(import.meta.dirname, `${path}.ts`)
      const load = sources[key.startsWith('.') ? key : `./${key}`]
      if (!load) throw new Error(`${filename} imports ${specifier}, which the harness does not load`)
      modules[specifier] = faked(await load() as object)
    }
    const auto: Record<string, unknown> = {
      // Every hook the file names and Nuxt would import for it.
      ...Object.fromEntries([...new Set(code.match(/\buse[A-Z][A-Za-z]*\b/g))].map(name => [name, hook(name)])),
      ...shared,
      ...gated.hooks,
    }
    const exports: Record<string, unknown> = {}
    const require = (specifier: string) => modules[specifier]
    const bound = Object.entries(auto).filter(([name]) => name !== 'default')
    new Function('require', 'exports', ...bound.map(([name]) => name), code)(require, exports, ...bound.map(([, value]) => value))
    return exports
  }
  const page = await compile(resolve(APP, gated.file))

  const app = Vue.createSSRApp({ render: () => Vue.h(page, props) })
  // Read by what waits for the queries of the server; the queries themselves are answered by the fixture.
  app.use(VueQueryPlugin, { queryClient: new QueryClient() })
  const registry: Record<string, Vue.Component> = { ...gated.stubs }
  // Every component the template names without importing it is a marker too.
  app._context.components = new Proxy(registry, {
    get: (known, name) => (typeof name === 'string' ? known[name] ??= marker(name) : undefined),
  })
  app.config.globalProperties.$t = t as never
  // Auto-imported helpers a template names without the script naming them.
  Object.assign(app.config.globalProperties, { joinList: shared.joinList })
  const errors: unknown[] = []
  app.config.errorHandler = (error) => { errors.push(error) }
  const html = await renderToString(app)
  if (errors.length) throw errors[0]

  return {
    html,
    /** The buttons, fields and switches answering to a test id, label or accessible name. */
    control: (key: string) => drawn.filter(item => [item.attrs['data-testid'], item.attrs.label, item.attrs['aria-label']].includes(key)),
    child: (name: string) => drawn.filter(item => item.name === name),
  }
}
