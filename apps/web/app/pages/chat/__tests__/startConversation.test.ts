import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, compileTemplate, parse } from '@vue/compiler-sfc'
import { renderToString } from '@vue/server-renderer'
import ts from 'typescript'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../../composables/useApi'
import { owningListBack } from '../../../utils/recordListOrigin'
import { parseChatListRoute, serializeChatListRoute } from '../../../utils/chatState'

async function open(kind = 'direct', writable = Vue.ref(true)) {
  const filename = resolve(import.meta.dirname, '../new.vue')
  const descriptor = parse(readFileSync(filename, 'utf8'), { filename }).descriptor
  const transpile = (source: string) => ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None } }).outputText
  const script = compileScript(descriptor, { id: 'start-conversation' }).content
    .replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '').replace('export default', 'return')
  const route = Vue.reactive({ path: '/chat/new', query: { kind, q: 'existing', filter: 'unread', offset: '50' }, hash: '' })
  const hydrated = Vue.ref(false)
  const create = vi.fn(async (_payload: unknown) => ({ id: 42 }))
  const navigate = vi.fn()
  const bindings = {
    _defineComponent: Vue.defineComponent, ref: Vue.ref, computed: Vue.computed, watch: Vue.watch, nextTick: Vue.nextTick,
    useI18n: () => ({ t: (key: string) => key }), useHydrated: () => hydrated,
    useChatWritable: () => writable, useRoute: () => route,
    useRouter: () => ({ push: vi.fn(), replace: vi.fn(), resolve: () => ({ fullPath: '/chat?q=existing&filter=unread&offset=50' }) }),
    useRecordListPaths: () => Vue.ref(['/chat']), owningListBack, parseChatListRoute, serializeChatListRoute,
    useCreateConversation: () => ({ mutateAsync: create, isPending: Vue.ref(false) }),
    navigateTo: navigate, ApiError, avatarProps: () => ({}), ConversationList: {}, ChatRecipientPicker: {},
  }
  const component = new Function(...Object.keys(bindings), transpile(script))(...Object.values(bindings))
  const scope = Vue.effectScope()
  const state = scope.run(() => component.setup({}, { expose() {} }))
  const render = new Function('Vue', transpile(compileTemplate({ source: descriptor.template!.content, filename, id: 'start-conversation', compilerOptions: { mode: 'function', expressionPlugins: ['typescript'] } }).code))(Vue)
  async function nodes() {
    const captured: { name: string; props: Record<string, any> }[] = []
    const app = Vue.createSSRApp(Vue.defineComponent({ setup: () => ({ ...state }), render }))
    for (const name of new Set([...descriptor.template!.content.matchAll(/<([A-Z]\w*)/g)].map(match => match[1]!))) {
      app.component(name, Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs, slots }) => () => {
        captured.push({ name, props: { ...attrs } })
        return Vue.h('div', Object.values(slots).flatMap(slot => slot?.() ?? []))
      } }))
    }
    await renderToString(app)
    return captured
  }
  return { state, route, hydrated, create, navigate, nodes, writable, stop: () => scope.stop() }
}

describe('starting a conversation', () => {
  it('creates a group from the people the picker selected', async () => {
    const view = await open('group')
    view.hydrated.value = true
    const picker = (await view.nodes()).find(node => node.name === 'ChatRecipientPicker')!
    expect(picker.props.multiple).toBe(true)
    picker.props['onUpdate:selected']([{ id: 7, name: 'سارة' }, { id: 9, name: 'عمر' }])
    expect((await view.nodes()).find(node => node.name === 'ChatRecipientPicker')?.props.selected).toEqual([{ id: 7, name: 'سارة' }, { id: 9, name: 'عمر' }])
    expect(view.state.dirty.value).toBe(true)
    await view.state.submit()
    expect(view.create).toHaveBeenCalledWith({ type: 'group', user_ids: [7, 9], name: undefined })
    expect(view.navigate).toHaveBeenCalledWith({ path: '/chat/42', query: { q: 'existing', filter: 'unread', offset: '50', returnTo: '/chat?q=existing&filter=unread&offset=50' } }, { replace: true })
    expect(view.state.dirty.value).toBe(false)
    view.stop()
  })

  it('keeps the first submit in flight and resets the draft when switching kind without losing list filters', async () => {
    const view = await open()
    view.hydrated.value = true
    const picker = (await view.nodes()).find(node => node.name === 'ChatRecipientPicker')!
    picker.props['onUpdate:selected']([{ id: 7, name: 'سارة' }])
    let finish!: (value: { id: number }) => void
    view.create.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    const first = view.state.submit()
    await view.state.submit()
    expect(view.create).toHaveBeenCalledOnce()
    expect(view.create).toHaveBeenCalledWith({ type: 'direct', user_ids: [7] })
    finish({ id: 42 })
    await first
    view.state.groupName.value = 'unsaved'
    view.route.query.kind = 'channel'
    await Vue.nextTick()
    expect(view.state.selected.value).toEqual([])
    expect(view.state.groupName.value).toBe('')
    expect(view.state.dirty.value).toBe(false)
    expect(view.state.routeState.value).toEqual({ q: 'existing', filter: 'unread', offset: 50 })
    expect((await view.nodes()).some(node => node.name === 'ChatRecipientPicker')).toBe(false)
    view.stop()
  })

  it('denies creation on a direct visit and if write access disappears before submit', async () => {
    const view = await open('direct', Vue.ref(false))
    expect((await view.nodes()).some(node => node.name === 'SharedForbiddenState')).toBe(true)
    expect((await view.nodes()).some(node => node.name === 'ChatRecipientPicker')).toBe(false)
    view.hydrated.value = true
    view.state.selected.value = [{ id: 7, name: 'سارة' }]
    await view.state.submit()
    expect(view.create).not.toHaveBeenCalled()
    view.writable.value = true
    view.hydrated.value = false
    await view.state.submit()
    expect(view.create).not.toHaveBeenCalled()
    view.stop()
  })

  it('offers no people picker for a channel and preserves server mutation errors', async () => {
    const view = await open('channel')
    expect((await view.nodes()).some(node => node.name === 'ChatRecipientPicker')).toBe(false)
    view.hydrated.value = true
    view.state.groupName.value = 'الفريق'
    view.create.mockRejectedValueOnce(new ApiError(403, 'forbidden', 'cannot create'))
    await view.state.submit()
    expect(view.create).toHaveBeenCalledWith({ type: 'channel', name: 'الفريق' })
    expect(view.state.submitError.value).toBe('cannot create')
    expect(view.state.groupName.value).toBe('الفريق')
    expect(view.state.dirty.value).toBe(true)
    expect(view.navigate).not.toHaveBeenCalled()
    view.stop()
  })
})
