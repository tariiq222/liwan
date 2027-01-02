import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { compileScript, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import * as Vue from 'vue'
import { defineComponent, h, ref, type App, type Component } from 'vue'
import { createMemoryHistory, createRouter, RouterView, useRoute } from 'vue-router'
import * as VueRouter from 'vue-router'
import { createHostNode, findNode, findNodes, hostRenderer, type HostNode } from '../../../../../test/helpers/hostRenderer'
import { afterEach, describe, expect, it } from 'vitest'

const mountedApps: App[] = []
const passthrough = defineComponent({
  inheritAttrs: false,
  setup(_, { attrs, slots }) {
    return () => h('div', attrs, slots.default?.())
  },
})
const button = defineComponent({
  inheritAttrs: false,
  setup(_, { attrs, slots }) {
    return () => h('button', attrs, slots.default?.())
  },
})

let router: ReturnType<typeof createRouter>

/** With `focus` the component runs as in a browser whose focused element is what `focus` answers. */
function loadUnsavedChanges(focus?: () => unknown): Component {
  const sourcePath = resolve(dirname(fileURLToPath(import.meta.url)), '../UnsavedChanges.vue')
  const descriptor = parse(readFileSync(sourcePath, 'utf8'), { filename: sourcePath }).descriptor
  const compiled = compileScript(descriptor, { id: 'unsaved-changes-test', inlineTemplate: true }).content
    .replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '')
    .replace(/import\.meta\.client/g, String(focus !== undefined))
    .replace('export default', 'return')
  const runnable = ts.transpileModule(compiled, {
    compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.None },
  }).outputText
  const bindings: Record<string, unknown> = {
    ...Object.fromEntries(Object.entries(Vue).filter(([name]) => /^[a-zA-Z_$][a-zA-Z0-9_$]*$/.test(name)).map(([name, value]) => [`_${name}`, value])),
    onBeforeRouteLeave: VueRouter.onBeforeRouteLeave, onBeforeRouteUpdate: VueRouter.onBeforeRouteUpdate,
    onMounted: () => undefined, onBeforeUnmount: () => undefined, ref: Vue.ref, watch: Vue.watch, computed: Vue.computed, inject: Vue.inject,
    navigateTo: (...args: Parameters<typeof router.push>) => router.push(...args),
    takeNavigationFocus: () => null, HTMLElement: Object, document: { get activeElement() { return focus?.() } },
  }
  return new Function(...Object.keys(bindings), runnable)(...Object.values(bindings)) as Component
}

afterEach(() => {
  for (const app of mountedApps.splice(0)) app.unmount()
})

describe('SharedUnsavedChanges route update guard', () => {
  it('keeps a dirty charter in edit mode on stay and reaches persisted mode on discard', async () => {
    const dirty = ref(true)
    const UnsavedChanges = loadUnsavedChanges()
    const CharterRoute = defineComponent({
      setup() {
        const route = useRoute()
        return () => h('div', [
          h(UnsavedChanges, { dirty: dirty.value, guardRouteUpdates: true }),
          h('span', { 'data-testid': 'mode' }, route.query.edit ? 'edit' : 'readonly'),
        ])
      },
    })

    router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/projects/:id/charter', component: CharterRoute }],
    })
    await router.push({ path: '/projects/3/charter', query: { edit: '1' } })
    await router.isReady()

    const app = hostRenderer.createApp(defineComponent({ render: () => h(RouterView) }))
    app.component('UButton', button)
    app.component('UModal', defineComponent({
      props: { open: Boolean, content: Object },
      setup(props, { slots }) { return () => props.open ? h('div', props.content, slots.footer?.()) : null },
    }))
    app.config.globalProperties.$t = (key: string) => key
    app.use(router)
    const host = createHostNode()
    app.mount(host)
    mountedApps.push(app)

    const stayResult = await router.push({ path: '/projects/3/charter', query: {} })
    expect(stayResult).toBeTruthy()
    expect(router.currentRoute.value.query.edit).toBe('1')
    expect(findNode(host, node => node.props['data-testid'] === 'mode')?.text).toBe('edit')
    expect(findNode(host, node => node.props['data-testid'] === 'unsaved-changes-dialog')).toBeTruthy()

    const buttons = findNodes(host, node => node.type === 'button')
    const discard = buttons.at(-1)?.props.onClick as (() => Promise<void>) | undefined
    expect(discard).toBeTypeOf('function')
    await discard?.()

    expect(router.currentRoute.value.query.edit).toBeUndefined()
    expect(findNode(host, node => node.props['data-testid'] === 'mode')?.text).toBe('readonly')
  })

  it('lets a guarded form rewrite its own ignored query keys while still guarding a real departure', async () => {
    const UnsavedChanges = loadUnsavedChanges()
    const WizardRoute = defineComponent({
      setup() {
        const route = useRoute()
        return () => h('div', [
          h(UnsavedChanges, { dirty: true, guardRouteUpdates: true, ignoreQueryKeys: ['step'] }),
          h('span', { 'data-testid': 'step' }, String(route.query.step ?? 'basics')),
          h('span', { 'data-testid': 'mode' }, route.query.edit ? 'edit' : 'readonly'),
        ])
      },
    })

    router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/projects/:id/charter', component: WizardRoute }],
    })
    await router.push({ path: '/projects/3/charter', query: { edit: '1', step: 'basics' } })
    await router.isReady()

    const app = hostRenderer.createApp(defineComponent({ render: () => h(RouterView) }))
    app.component('UButton', button)
    app.component('UModal', defineComponent({
      props: { open: Boolean, content: Object },
      setup(props, { slots }) { return () => props.open ? h('div', props.content, slots.footer?.()) : null },
    }))
    app.config.globalProperties.$t = (key: string) => key
    app.use(router)
    const host = createHostNode()
    app.mount(host)
    mountedApps.push(app)

    // The wizard moves to its next step: not a departure, no dialog.
    await router.replace({ path: '/projects/3/charter', query: { edit: '1', step: 'scope' } })
    expect(router.currentRoute.value.query.step).toBe('scope')
    expect(findNode(host, node => node.props['data-testid'] === 'step')?.text).toBe('scope')
    expect(findNode(host, node => node.props['data-testid'] === 'unsaved-changes-dialog')).toBeFalsy()

    // Dropping edit mode is a departure even though the path is unchanged.
    await router.push({ path: '/projects/3/charter', query: { step: 'scope' } })
    expect(router.currentRoute.value.query.edit).toBe('1')
    expect(findNode(host, node => node.props['data-testid'] === 'mode')?.text).toBe('edit')
    expect(findNode(host, node => node.props['data-testid'] === 'unsaved-changes-dialog')).toBeTruthy()
  })

  it('does not ask when only the hash changes, even on a form that guards its route updates', async () => {
    const UnsavedChanges = loadUnsavedChanges()
    const SettingsRoute = defineComponent({
      setup: () => () => h('div', [h(UnsavedChanges, { dirty: true, guardRouteUpdates: true })]),
    })
    router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/settings/company', component: SettingsRoute }] })
    await router.push({ path: '/settings/company', query: { tab: 'a' }, hash: '#profile' })
    await router.isReady()
    const host = mountGuarded(router)

    await router.push({ path: '/settings/company', query: { tab: 'a' }, hash: '#contact' })
    expect(router.currentRoute.value.hash).toBe('#contact')
    expect(findNode(host, node => node.props['data-testid'] === 'unsaved-changes-dialog')).toBeFalsy()

    // A changed query on the same path is still a departure for a form that guards its route updates.
    await router.push({ path: '/settings/company', query: { tab: 'b' }, hash: '#contact' })
    expect(router.currentRoute.value.query.tab).toBe('a')
    expect(findNode(host, node => node.props['data-testid'] === 'unsaved-changes-dialog')).toBeTruthy()
  })

  it('asks once when several dirty forms are mounted and leaves after one confirmation', async () => {
    const UnsavedChanges = loadUnsavedChanges()
    const CardsRoute = defineComponent({
      setup: () => () => h('div', [h(UnsavedChanges, { dirty: true }), h(UnsavedChanges, { dirty: true }), h(UnsavedChanges, { dirty: true })]),
    })
    const OtherRoute = defineComponent({ setup: () => () => h('span', { 'data-testid': 'screen' }, 'other') })
    router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: '/settings/company', component: CardsRoute }, { path: '/settings/team', component: OtherRoute }],
    })
    await router.push('/settings/company')
    await router.isReady()
    const host = mountGuarded(router)

    await router.push('/settings/team')
    expect(router.currentRoute.value.path).toBe('/settings/company')
    expect(findNodes(host, node => node.props['data-testid'] === 'unsaved-changes-dialog')).toHaveLength(1)

    const discard = findNodes(host, node => node.type === 'button').at(-1)?.props.onClick as (() => Promise<void>) | undefined
    await discard?.()
    expect(router.currentRoute.value.path).toBe('/settings/team')
    expect(findNode(host, node => node.props['data-testid'] === 'screen')?.text).toBe('other')
    expect(findNode(host, node => node.props['data-testid'] === 'unsaved-changes-dialog')).toBeFalsy()
  })

  it('protects a dirty project task page when its back link leaves for the task list', async () => {
    // The sheet's presentation toggle is gone: a project task is a page, so the
    // draft is defended on the ordinary departure its back link performs.
    const dirty = ref(true)
    const UnsavedChanges = loadUnsavedChanges()
    const TaskRoute = defineComponent({
      setup() {
        return () => h('div', [
          h(UnsavedChanges, { dirty: dirty.value }),
          h('span', { 'data-testid': 'screen' }, 'task'),
        ])
      },
    })
    const ListRoute = defineComponent({
      setup() {
        return () => h('span', { 'data-testid': 'screen' }, 'list')
      },
    })

    router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/projects/:id/tasks/:taskId', component: TaskRoute },
        { path: '/projects/:id/tasks', component: ListRoute },
      ],
    })
    await router.push({ path: '/projects/3/tasks/7', query: { q: 'عقد' } })
    await router.isReady()

    const app = hostRenderer.createApp(defineComponent({ render: () => h(RouterView) }))
    app.component('UButton', button)
    app.component('UModal', defineComponent({
      props: { open: Boolean, content: Object },
      setup(props, { slots }) { return () => props.open ? h('div', props.content, slots.footer?.()) : null },
    }))
    app.config.globalProperties.$t = (key: string) => key
    app.use(router)
    const host = createHostNode()
    app.mount(host)
    mountedApps.push(app)

    const stayResult = await router.push({ path: '/projects/3/tasks', query: { q: 'عقد' } })
    expect(stayResult).toBeTruthy()
    expect(router.currentRoute.value.path).toBe('/projects/3/tasks/7')
    expect(findNode(host, node => node.props['data-testid'] === 'screen')?.text).toBe('task')
    expect(findNode(host, node => node.props['data-testid'] === 'unsaved-changes-dialog')).toBeTruthy()

    const buttons = findNodes(host, node => node.type === 'button')
    const discard = buttons.at(-1)?.props.onClick as (() => Promise<void>) | undefined
    expect(discard).toBeTypeOf('function')
    await discard?.()

    expect(router.currentRoute.value.fullPath).toBe('/projects/3/tasks?q=%D8%B9%D9%82%D8%AF')
    expect(findNode(host, node => node.props['data-testid'] === 'screen')?.text).toBe('list')
  })
})

describe('SharedUnsavedChanges for one draft over several places', () => {
  type Exposed = { confirmDiscard: () => Promise<boolean> }

  async function mountDraft(props: Record<string, unknown>, focus?: () => unknown) {
    const UnsavedChanges = loadUnsavedChanges(focus)
    const state = Vue.reactive({ dirty: true, ...props })
    const guard = ref<Exposed | null>(null)
    const BoardRoute = defineComponent({
      setup: () => () => h('div', [h(UnsavedChanges, { ref: guard, guardRouteUpdates: true, ...state })]),
    })
    router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/board', component: BoardRoute }, { path: '/other', component: BoardRoute }] })
    await router.push({ path: '/board', query: { node: 'rule-1.when' } })
    await router.isReady()
    const host = mountGuarded(router)
    const dialog = () => findNode(host, node => node.props['data-testid'] === 'unsaved-changes-dialog')
    const [stay, discard] = [0, 1].map(index => async () => {
      await (findNodes(host, node => node.type === 'button')[index]!.props.onClick as () => unknown)()
      await Vue.nextTick()
    })
    return { state, guard: guard.value!, dialog, stay: stay!, discard: discard! }
  }

  it('a same-path update the caller names the same draft is not a departure', async () => {
    const unitOf = (query: Record<string, unknown>) => String(query.node).split('.')[0]
    const draft = await mountDraft({ sameDraft: (to: { query: Record<string, unknown> }, from: { query: Record<string, unknown> }) => unitOf(to.query) === unitOf(from.query) })

    await router.push({ path: '/board', query: { node: 'rule-1.then' } })
    expect(router.currentRoute.value.query.node).toBe('rule-1.then')
    expect(draft.dialog()).toBeFalsy()

    await router.push({ path: '/board', query: { node: 'rule-2.when' } })
    expect(router.currentRoute.value.query.node).toBe('rule-1.then')
    expect(draft.dialog()).toBeTruthy()
    await draft.stay()

    // Another path is a departure whatever the caller says about the query.
    await router.push({ path: '/other', query: { node: 'rule-1.when' } })
    expect(router.currentRoute.value.path).toBe('/board')
    expect(draft.dialog()).toBeTruthy()
  })

  it("confirmDiscard resolves true when clean and with the reader's choice when dirty", async () => {
    const draft = await mountDraft({ dirty: false })
    await expect(draft.guard.confirmDiscard()).resolves.toBe(true)
    expect(draft.dialog()).toBeFalsy()

    draft.state.dirty = true
    await Vue.nextTick()
    const kept = draft.guard.confirmDiscard()
    await Vue.nextTick()
    expect(draft.dialog()).toBeTruthy()
    await draft.stay()
    await expect(kept).resolves.toBe(false)
    expect(draft.dialog()).toBeFalsy()

    const dropped = draft.guard.confirmDiscard()
    await Vue.nextTick()
    await draft.discard()
    await expect(dropped).resolves.toBe(true)
    expect(draft.dialog()).toBeFalsy()
    // It answers the caller and goes nowhere by itself.
    expect(router.currentRoute.value.fullPath).toBe('/board?node=rule-1.when')
  })

  it('asks about continuing for confirmDiscard and about leaving for a departure', async () => {
    const draft = await mountDraft({})
    const texts = () => [draft.dialog()!.props.title, draft.dialog()!.props.description, ...findNodes(draft.dialog()!, node => node.type === 'button').map(node => node.children[0]?.text)]
    const kept = draft.guard.confirmDiscard()
    await Vue.nextTick()
    expect(texts()).toEqual(['app.unsavedChangesTitle', 'app.unsavedChangesContinue', 'app.keepEditing', 'app.discardChanges'])
    await draft.stay()
    await kept

    await router.push({ path: '/other' })
    expect(texts()).toEqual(['app.unsavedChangesTitle', 'app.unsavedChanges', 'app.stay', 'app.discardAndLeave'])
  })

  it('answers an open question when another departure replaces it or the draft becomes clean', async () => {
    const draft = await mountDraft({})
    const replaced = draft.guard.confirmDiscard()
    await router.push({ path: '/other' })
    await expect(replaced).resolves.toBe(false)
    expect(draft.dialog()).toBeTruthy()
    await draft.stay()

    const saved = draft.guard.confirmDiscard()
    draft.state.dirty = false
    await expect(saved).resolves.toBe(true)
  })

  it('returns focus to where it was before the first question when a second one replaces it', async () => {
    const refocused: string[] = []
    const element = (name: string) => ({ isConnected: true, focus: () => refocused.push(name) })
    let active = element('field')
    const draft = await mountDraft({}, () => active)
    const close = () => (draft.dialog()!.props.onCloseAutoFocus as (event: { preventDefault: () => void }) => void)({ preventDefault: () => {} })

    void draft.guard.confirmDiscard()
    await Vue.nextTick()
    // The dialog holds focus while browser Back asks again.
    active = element('dialog button')
    await router.push({ path: '/other' })
    close()
    expect(refocused).toEqual(['field'])

    await draft.stay()
    active = element('another field')
    await router.push({ path: '/other' })
    close()
    expect(refocused).toEqual(['field', 'another field'])
  })
})

function mountGuarded(guardedRouter: ReturnType<typeof createRouter>): HostNode {
  const app = hostRenderer.createApp(defineComponent({ render: () => h(RouterView) }))
  app.component('UButton', button)
  app.component('UModal', defineComponent({
    props: { open: Boolean, content: Object },
    setup(props, { slots }) { return () => props.open ? h('div', props.content, slots.footer?.()) : null },
  }))
  app.config.globalProperties.$t = (key: string) => key
  app.use(guardedRouter)
  const host = createHostNode()
  app.mount(host)
  mountedApps.push(app)
  return host
}


