import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, compileTemplate, parse } from '@vue/compiler-sfc'
import { renderToString } from '@vue/server-renderer'
import { refDebounced } from '@vueuse/core'
import ts from 'typescript'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../../composables/useApi'
import { CHAT_PAGE_SIZE, isFatalChatStatus, nextListOffset, serializeChatListRoute, type ChatListRoute } from '../../../utils/chatState'

const filename = resolve(import.meta.dirname, '../ConversationList.vue')
const descriptor = parse(readFileSync(filename, 'utf8'), { filename }).descriptor
const script = compileScript(descriptor, { id: 'conversation-list' }).content
  .replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '')
  .replace('export default', 'return')
const transpile = (source: string) => ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None } }).outputText
const render = new Function('Vue', transpile(compileTemplate({ source: descriptor.template!.content, filename, id: 'conversation-list', compilerOptions: { mode: 'function', expressionPlugins: ['typescript'] } }).code))(Vue)

function mountList(initial: ChatListRoute = { q: '', filter: 'all', offset: 0 }, writable = true) {
  const props = Vue.reactive({ routeState: { ...initial } })
  const emitted: ChatListRoute[] = []
  const bindings = {
    _defineComponent: Vue.defineComponent, ref: Vue.ref, computed: Vue.computed, watch: Vue.watch,
    refDebounced, useMediaQuery: () => Vue.ref(true),
    ApiError, avatarProps: () => ({}), chatListTime: () => '', EmptyState: {},
    CHAT_PAGE_SIZE, isFatalChatStatus, nextListOffset, serializeChatListRoute,
    useI18n: () => ({ t: (k: string) => k, locale: Vue.ref('ar') }),
    useHydrated: () => Vue.ref(true), useChatWritable: () => Vue.ref(writable),
    useChatConversations: () => ({ data: Vue.ref({ items: [], total: 0 }), isLoading: Vue.ref(false), isError: Vue.ref(false), error: Vue.ref(null), refetch: vi.fn() }),
  }
  const component = new Function(...Object.keys(bindings), transpile(script))(...Object.values(bindings))
  const scope = Vue.effectScope()
  const state = scope.run(() => component.setup(props, {
    expose: () => {},
    emit: (event: string, payload: ChatListRoute) => {
      if (event === 'update:routeState') {
        emitted.push(payload)
        props.routeState = payload
      }
    },
  }))
  async function html() {
    const app = Vue.createSSRApp(Vue.defineComponent({ setup: () => ({ ...props, ...state }), render }))
    const pass = Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs, slots }) => () => Vue.h('div', attrs, [slots.default?.(), slots.trailing?.()]) })
    for (const name of ['UInput', 'UDropdownMenu', 'UButton', 'SharedSegmentedControl', 'SharedPageState', 'SharedPagination', 'EmptyState', 'NuxtLink', 'UAvatar', 'UIcon', 'UBadge']) {
      app.component(name, pass)
    }
    return renderToString(app)
  }
  return { state, emitted, html, stop: () => scope.stop() }
}

describe('ConversationList', () => {
  it('offers no conversation creation actions in a read-only workspace', async () => {
    const list = mountList(undefined, false)
    expect(await list.html()).not.toContain('label="chat.newAction"')
    list.stop()
  })

  it('wraps the 5-tab filter bar in a horizontal scroll container so tabs do not clip in narrow panes', async () => {
    const list = mountList()
    const markup = await list.html()
    expect(markup).toContain('data-testid="chat-filters-scroll"')
    expect(markup).toContain('overflow-x-auto')
    expect(markup).toContain('min-w-max')
    list.stop()
  })

  it('debounces conversation search input and clears immediately with clearSearch', async () => {
    vi.useFakeTimers()
    const list = mountList()
    try {
      list.state.q.value = 'سارة'
      await Vue.nextTick()
      expect(list.emitted).toHaveLength(0)
      await vi.advanceTimersByTimeAsync(250)
      await Vue.nextTick()
      expect(list.emitted.at(-1)).toMatchObject({ q: 'سارة', offset: 0 })
      list.state.clearSearch()
      expect(list.state.q.value).toBe('')
      expect(list.emitted.at(-1)).toMatchObject({ q: '', offset: 0 })
    } finally {
      list.stop()
      vi.useRealTimers()
    }
  })
})
