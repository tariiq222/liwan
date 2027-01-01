import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileTemplate, parse } from '@vue/compiler-sfc'
import { renderToString } from '@vue/server-renderer'
import ts from 'typescript'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { mutation, setupSfc } from '../../../../../components/access/__tests__/sfcSetup'

const file = resolve(import.meta.dirname, '../[userId]/index.vue')
const user = { id: 9, name: 'Sara', login: 'sara@example.com', active: true, protected: false, invitation: null, version: 'u1', assignments: [], capabilities: [{ key: 'tasks.tasks.read', sources: [] }], allowed_actions: ['read'] }

/** Renders the page and returns each element it draws with its attributes. */
async function draw(catalog: { data?: unknown; error?: unknown; caps?: string[] }) {
  const refetch = vi.fn()
  const query = (data: unknown, over = {}) => ({ data: Vue.ref(data), error: Vue.ref(null), isLoading: Vue.ref(false), refetch: vi.fn(), ...over })
  const { state } = setupSfc(file, {}, {
    CapabilityGroups: {}, MAX_SEAT_PRIORITY: 10, ApiError: Error, formatDateTime: () => '', adminUserMutationKey: [], adminListQuery: () => ({}), accessErrorMessage: () => '',
    owningListBack: () => '/', recordChildTo: () => '/', accessBadge: () => ({ tone: 'success', labelKey: 'on', icon: '' }), invitationStatus: () => null,
    useRoute: () => ({ params: { userId: '9' }, query: {}, hash: '', path: '/' }), useRouter: () => ({ resolve: () => ({ fullPath: '/' }) }), useRecordListPaths: () => Vue.ref([]),
    useAccess: () => ({ can: (key: string) => !catalog.caps || catalog.caps.includes(key) }), useMe: () => ({ me: Vue.ref({ id: 1, company: { id: 1 }, read_only: false }) }), useIsMutating: () => Vue.ref(0),
    useAdminUser: () => query(user), useSetAdminUserSeat: () => mutation(vi.fn()), useResendAdminUserInvitation: () => mutation(vi.fn()),
    useChangeAdminUserInvitationLogin: () => mutation(vi.fn()), useCancelAdminUserInvitation: () => mutation(vi.fn()),
    useAdminPermissionCatalog: () => query(catalog.data, { error: Vue.ref(catalog.error ?? null), refetch }),
  })
  const template = parse(readFileSync(file, 'utf8'), { filename: file }).descriptor.template!.content
  const compiled = compileTemplate({ source: template, filename: file, id: 'user', compilerOptions: { mode: 'function', expressionPlugins: ['typescript'] } })
  const render = new Function('Vue', ts.transpileModule(compiled.code, { compilerOptions: { module: ts.ModuleKind.None, target: ts.ScriptTarget.ES2022 } }).outputText)(Vue)
  const nodes: { name: string; attrs: Record<string, any> }[] = []
  const app = Vue.createSSRApp(Vue.defineComponent({ setup: () => ({ ...state }), render }))
  for (const name of new Set([...template.matchAll(/<([A-Z]\w*)/g)].map(match => match[1]!))) {
    app.component(name, Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs, slots }) => () => { nodes.push({ name, attrs: { ...attrs } }); return Vue.h('div', slots.default?.()) } }))
  }
  await renderToString(app)
  return { nodes, refetch }
}

describe('the capabilities of a user', () => {
  it('wait for the permission catalog', async () => {
    const { nodes } = await draw({})
    expect(nodes.some(node => node.name === 'SharedPageState' && node.attrs.loading === true)).toBe(true)
    expect(nodes.some(node => node.name === 'CapabilityGroups')).toBe(false)
  })

  it('say that the catalog could not be read, with a retry', async () => {
    const failure = new Error('down')
    const { nodes, refetch } = await draw({ error: failure })
    const failed = nodes.find(node => node.name === 'SharedPageState' && node.attrs.error === failure)
    expect(failed).toBeDefined()
    failed!.attrs.onRetry()
    expect(refetch).toHaveBeenCalledOnce()
    expect(nodes.some(node => node.name === 'CapabilityGroups')).toBe(false)
  })

  it('still show to a reader who may not see the catalog', async () => {
    const { nodes } = await draw({ caps: ['access.users.read'] })
    expect(nodes.find(node => node.name === 'CapabilityGroups')?.attrs.capabilities).toEqual(user.capabilities)
    expect(nodes.some(node => node.name === 'SharedPageState' && node.attrs.loading === true)).toBe(false)
  })

  it('show once it is read', async () => {
    const { nodes } = await draw({ data: { items: [{ key: 'tasks.tasks.read' }] } })
    expect(nodes.find(node => node.name === 'CapabilityGroups')?.attrs.permissions).toEqual([{ key: 'tasks.tasks.read' }])
  })
})
