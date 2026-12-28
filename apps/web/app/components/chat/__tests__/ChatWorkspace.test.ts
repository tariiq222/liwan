import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { load } from '../../../pages/documents/__tests__/helpers'
import { ApiError } from '../../../composables/useApi'
import { createChatDrafts } from '../../../utils/chatDrafts'
import { isFatalChatStatus } from '../../../utils/chatState'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileTemplate, parse } from '@vue/compiler-sfc'
import { renderToString } from '@vue/server-renderer'
import ts from 'typescript'

function open(store: Map<string, string>, conversationId: number | undefined, error: Vue.Ref<unknown> = Vue.ref(null), writable = true, queries: { desktop: boolean; split: boolean; info?: boolean } = { desktop: true, split: true }, filter = 'all') {
  const media = (query: string) => Vue.ref(query.includes('1280px') ? queries.split : queries.desktop)
  const storage = { get length() { return store.size }, key: (i: number) => [...store.keys()][i] ?? null, getItem: (k: string) => store.get(k) ?? null, setItem: (k: string, v: string) => void store.set(k, v), removeItem: (k: string) => void store.delete(k) }
  const query = (data: unknown) => ({ data: Vue.ref(data), error, isLoading: Vue.ref(false), refetch: vi.fn() })
  const bindings = {
    onMounted: (fn: () => void) => fn(), useMediaQuery: media, useQueryClient: () => ({ cancelQueries: vi.fn(), removeQueries: vi.fn() }),
    useMe: () => ({ me: Vue.ref({ id: 1 }) }), useEscapeBack: () => {}, useChatConversation: () => query({ name: 'G', type: 'group' }), useChatConversations: () => query({ total: 1, items: [] }),
    chatDrafts: createChatDrafts(() => storage), chatKeys: { root: () => ['chat'] }, applyChatAccessFailure: vi.fn(), chatTypists: Vue.ref([]),
    isFatalChatStatus, parseChatListRoute: () => ({ q: '', filter, offset: 0 }), serializeChatListRoute: () => ({}), avatarProps: () => ({}),
    useChatWritable: () => Vue.computed(() => writable),
    EmptyState: {}, ChatInfoPanel: {}, ConversationList: {}, MessageHistory: {}, MessageComposer: {},
  }
  return load('app/components/chat/ChatWorkspace.vue', { conversationId, infoOpen: queries.info }, true, { bindings })
}

describe('ChatWorkspace', () => {
  it('offers the desktop empty-state start action only with write access', async () => {
    const filename = resolve(import.meta.dirname, '../ChatWorkspace.vue')
    const descriptor = parse(readFileSync(filename, 'utf8'), { filename }).descriptor
    const compiled = compileTemplate({ source: descriptor.template!.content, filename, id: 'chat-empty-action', compilerOptions: { mode: 'function', expressionPlugins: ['typescript'] } })
    const code = ts.transpileModule(compiled.code, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None } }).outputText
    const render = new Function('Vue', code)(Vue)
    for (const writable of [true, false]) {
      const view = await open(new Map(), undefined, Vue.ref(null), writable)
      const app = Vue.createSSRApp(Vue.defineComponent({ setup: () => ({ props: {}, ...view.state }), render }))
      const pass = Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs, slots }) => () => Vue.h('div', attrs, slots.default?.()) })
      for (const name of new Set([...descriptor.template!.content.matchAll(/<([A-Z]\w*)/g)].map(match => match[1]!))) app.component(name, pass)
      // Exercise the workspace's real #empty content and EmptyState's real #action slot.
      app.component('SharedConversationLayout', Vue.defineComponent({ setup: (_, { slots }) => () => Vue.h('div', slots.empty?.()) }))
      app.component('EmptyState', Vue.defineComponent({ setup: (_, { slots }) => () => Vue.h('div', slots.action?.()) }))
      const markup = await renderToString(app)
      expect(markup.includes('chat.start')).toBe(writable)
      view.stop()
    }
  })

  it('opens the whole thread whatever the list filter is', async () => {
    const thread = async (filter: string) => {
      const view = await open(new Map(), 5, Vue.ref(null), true, { desktop: true, split: true }, filter)
      const filename = resolve(import.meta.dirname, '../ChatWorkspace.vue')
      const descriptor = parse(readFileSync(filename, 'utf8'), { filename }).descriptor
      const compiled = compileTemplate({ source: descriptor.template!.content, filename, id: 'chat-thread', compilerOptions: { mode: 'function', expressionPlugins: ['typescript'] } })
      const render = new Function('Vue', ts.transpileModule(compiled.code, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None } }).outputText)(Vue)
      const app = Vue.createSSRApp(Vue.defineComponent({ setup: () => ({ props: { conversationId: 5 }, ...view.state }), render }))
      let history: Record<string, unknown> | undefined
      const pass = Vue.defineComponent({ inheritAttrs: false, setup: () => () => null })
      for (const name of new Set([...descriptor.template!.content.matchAll(/<([A-Z]\w*)/g)].map(match => match[1]!))) app.component(name, pass)
      app.component('SharedPageContainer', Vue.defineComponent({ setup: (_, { slots }) => () => slots.default?.() }))
      app.component('SharedConversationLayout', Vue.defineComponent({ inheritAttrs: false, setup: (_, { slots }) => () => slots.thread?.() }))
      app.component('MessageHistory', Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs }) => () => { history = { ...attrs }; return null } }))
      await renderToString(app)
      view.stop()
      return Object.fromEntries(Object.entries(history!).filter(([, value]) => typeof value !== 'function'))
    }
    const starred = await thread('starred')
    expect(starred['conversation-id']).toBe(5)
    expect(starred).toEqual(await thread('all'))
  })

  it('restores the draft of a conversation after leaving it and coming back, and clears it after a send', async () => {
    const store = new Map<string, string>()
    const first = await open(store, 5)
    first.state.draft.value = 'half-written'
    await Vue.nextTick()
    first.stop()
    const other = await open(store, 6)
    expect(other.state.draft.value).toBe('')
    other.stop()
    const back = await open(store, 5)
    expect(back.state.draft.value).toBe('half-written')
    back.state.draft.value = ''
    await Vue.nextTick()
    expect(store.size).toBe(0)
    back.stop()
  })

  it('marks an unknown conversation as denied with its status so the thread shows a not-found state', async () => {
    const error = Vue.ref<unknown>(null)
    const view = await open(new Map(), 5, error)
    error.value = new ApiError(404, 'not_found', 'gone')
    await Vue.nextTick()
    // The thread slot then renders the not-found state (404) or the forbidden state (403), not a blank page.
    expect(view.state.denied.value).toBe(true)
    expect(view.state.deniedStatus.value).toBe(404)
    expect(view.state.composerOpen.value).toBe(false)
    view.stop()
  })

  it('reports the tenant as read-only so no composer or message action is offered', async () => {
    const writing = await open(new Map(), 5)
    expect(writing.state.writable.value).toBe(true)
    writing.stop()

    const reading = await open(new Map(), 5, Vue.ref(null), false)
    expect(reading.state.writable.value).toBe(false)
    reading.stop()
  })

  it('hands the selection and the open info panel to the shared conversation frame', async () => {
    const open5 = await open(new Map(), 5, Vue.ref(null), true, { desktop: true, split: true, info: true })
    expect(open5.state.hasSelection.value).toBe(true)
    expect(open5.state.infoOpen.value).toBe(true)
    open5.stop()

    const none = await open(new Map(), undefined, Vue.ref(null), true, { desktop: true, split: true, info: true })
    expect(none.state.hasSelection.value).toBe(false)
    expect(none.state.infoOpen.value).toBe(false)
    none.stop()
  })
})
