import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, parse } from '@vue/compiler-sfc'
import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { renderToString } from '@vue/server-renderer'
import ts from 'typescript'
import * as Vue from 'vue'
import { afterEach, expect, it, vi } from 'vitest'
import { safeReturnTo, returnToQuery } from '../../../../../../packages/ui/app/utils/safeReturnTo'
import * as projects from '../../../composables/useProjects'
import { listFilterQuery } from '../../../composables/useRouteListFilters'
import { settleServerQueries } from '../../../lib/vueQuerySsr'
import * as chips from '../../../utils/projectListChips'

afterEach(() => vi.unstubAllGlobals())

async function renderList(query: Record<string, string>, server = true) {
  // The browser case never gets an answer: a setup that waited for one would never finish.
  const $api = vi.fn(async (url: string, options: { query?: { archived?: number } }) => !server
    ? new Promise<never>(() => {})
    : url === '/api/v1/projects'
    ? { items: options.query?.archived ? [] : [{ id: 1, name: 'Active project' }], total: 0, can_create: false, can_list_archived: true }
    : { project_count: 0, status_counts: [] })
  const route = { path: '/projects', query, hash: '' }
  const globals = {
    useApi: () => ({ $api }), useRoute: () => route,
    useRouter: () => ({ currentRoute: { value: route }, afterEach: () => () => {}, onError: () => () => {}, resolve: () => ({ fullPath: '/projects' }), replace: async () => {} }),
    useI18n: () => ({ t: (key: string) => key }), useHydrated: () => Vue.ref(false), useKpiVisibility: () => ({ shown: Vue.ref(false) }),
    useProjectWorkspaceMemory: () => ({ entryTo: () => '/projects/1' }), navigateTo: async () => {},
    computed: Vue.computed, reactive: Vue.reactive, ref: Vue.ref, watch: Vue.watch,
  }
  for (const [name, value] of Object.entries(globals)) vi.stubGlobal(name, value)
  const filename = resolve(import.meta.dirname, '../index.vue')
  const source = compileScript(parse(readFileSync(filename, 'utf8'), { filename }).descriptor, { id: 'projects' }).content
    // The compiler's own helpers come from 'vue' too: bind them from the module rather than naming internal ones.
    .replace(/^import\s*\{([^}]*)\}\s*from\s*['"]vue['"];?/gm, (_, names: string) => `const {${names.replaceAll(' as ', ': ')}} = Vue`)
    .replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '').replace('export default', 'return').replaceAll('import.meta.server', String(server))
  const bindings = {
    ...globals, ...projects, ...chips, listFilterQuery, safeReturnTo, returnToQuery,
    Vue, onBeforeRouteLeave: () => {}, refDebounced: (value: unknown) => value,
    FilterBar: {}, ProjectTable: {}, ProjectCards: {}, ProjectKpiStrip: {}, ProjectListChips: {},
  }
  const page = new Function(...Object.keys(bindings), ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None } }).outputText)(...Object.values(bindings))
  const app = Vue.createSSRApp({ ...page, render: (_: unknown, __: unknown, ___: unknown, state: { selectedChip: string, items: { name: string }[] }) => Vue.h('p', `${state.selectedChip}|${state.items.map(item => item.name).join()}`) })
  const client = new QueryClient()
  app.use(VueQueryPlugin, { queryClient: client })
  if (server) app.mixin({ serverPrefetch: () => settleServerQueries(client) })
  const html = await renderToString(app)
  client.clear()
  return html
}

it('server-renders the archived list, not the active one, for an archived address', async () => {
  expect(await renderList({ archived: '1' })).toBe('<p>archived|</p>')
  expect(await renderList({})).toBe('<p>all|Active project</p>')
})

it('does not hold the browser setup of an archived address until the probe answers', async () => {
  expect(await renderList({ archived: '1' }, false)).toBe('<p>all|</p>')
}, 1000)
