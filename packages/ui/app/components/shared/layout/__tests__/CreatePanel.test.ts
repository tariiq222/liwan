import { registerCreatePanel } from '../../../../composables/usePageHeader'
import { FORM_ACTIONS_HOST } from '../../../../utils/formActions'
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { compileScript, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import * as Vue from 'vue'
import { defineComponent, h, type App, type Component } from 'vue'
import { createMemoryHistory, createRouter } from 'vue-router'
import { createHostNode, findNode, hostRenderer, type HostNode } from '../../../../../test/helpers/hostRenderer'
import { afterEach, describe, expect, it, vi } from 'vitest'

const mountedApps: App[] = []

function loadCreatePanel(): Component {
  const sourcePath = resolve(dirname(fileURLToPath(import.meta.url)), '../CreatePanel.vue')
  const descriptor = parse(readFileSync(sourcePath, 'utf8'), { filename: sourcePath }).descriptor
  const compiled = compileScript(descriptor, { id: 'create-panel-test', inlineTemplate: true }).content
    .replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '')
    .replace('export default', 'return')
  const runnable = ts.transpileModule(compiled, {
    compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.None },
  }).outputText
  const bindings: Record<string, unknown> = {
    ...Object.fromEntries(Object.entries(Vue).filter(([name]) => /^[a-zA-Z_$][a-zA-Z0-9_$]*$/.test(name)).map(([name, value]) => [`_${name}`, value])),
    computed: Vue.computed, ref: Vue.ref, watch: Vue.watch, useId: Vue.useId,
    provide: Vue.provide, useSlots: Vue.useSlots, FORM_ACTIONS_HOST,
    useI18n: () => ({ t: (key: string) => key, localeProperties: Vue.ref({ dir: 'rtl' }) }),
    usePageHeader: () => undefined,
    registerCreatePanel, onMounted: Vue.onMounted, onBeforeUnmount: Vue.onBeforeUnmount,
    useRouter: () => router,
  }
  return new Function(...Object.keys(bindings), runnable)(...Object.values(bindings)) as Component
}

const panelCount = Vue.ref(0)
let router: ReturnType<typeof createRouter>

afterEach(() => {
  for (const app of mountedApps.splice(0)) app.unmount()
})


function textOf(node: HostNode): string {
  return [node.text ?? '', ...node.children.map(textOf)].join('')
}

describe('SharedCreatePanel', () => {
  it('counts itself as an open create panel from mount to unmount', async () => {
    vi.stubGlobal('useState', () => panelCount)
    router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/tasks', component: { template: '<div/>' } }] })
    await router.push('/tasks')
    await router.isReady()
    const CreatePanel = loadCreatePanel()
    const app = hostRenderer.createApp(defineComponent({ render: () => h(CreatePanel, { title: 'x', backTo: '/tasks' }) }))
    app.component('UButton', defineComponent({ inheritAttrs: false, setup(_, { attrs }) { return () => h('button', attrs) } }))
    app.component('USlideover', defineComponent({
      inheritAttrs: false,
      props: { open: Boolean, title: String, description: String, side: String, dismissible: Boolean, ui: Object, content: Object },
      setup(_, { slots }) { return () => h('div', slots.header?.({ close: () => undefined })) },
    }))
    app.mount(createHostNode())
    expect(panelCount.value).toBe(1)
    app.unmount()
    expect(panelCount.value).toBe(0)
  })


  it('renders the title as h1', async () => {
    router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/tasks', component: { template: '<div/>' } },
        { path: '/tasks/new', component: { template: '<div/>' } },
      ],
    })
    await router.push('/tasks/new')
    await router.isReady()

    const CreatePanel = loadCreatePanel()
    const app = hostRenderer.createApp(defineComponent({
      render: () => h(CreatePanel, { title: 'مهمة جديدة', backTo: '/tasks' }),
    }))
    app.component('UButton', defineComponent({
      inheritAttrs: false,
      setup(_, { attrs }) { return () => h('button', attrs) },
    }))
    app.component('USlideover', defineComponent({
      inheritAttrs: false,
      props: { open: Boolean, title: String, description: String, side: String, dismissible: Boolean, ui: Object },
      emits: ['update:open'],
      setup(_, { slots }) {
        return () => h('div', { role: 'dialog' }, [
          slots.header?.({ close: () => undefined }),
          slots.body?.(),
          slots.footer?.(),
        ])
      },
    }))
    const host = createHostNode()
    app.mount(host)
    mountedApps.push(app)

    const heading = findNode(host, node => node.type === 'h1')
    expect(heading).toBeTruthy()
    expect(textOf(heading!)).toContain('مهمة جديدة')
  })

  it('navigates to backTo when the slideover asks to close', async () => {
    router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/tasks', component: { template: '<div/>' } },
        { path: '/tasks/new', component: { template: '<div/>' } },
      ],
    })
    await router.push('/tasks/new')
    await router.isReady()

    const CreatePanel = loadCreatePanel()
    const app = hostRenderer.createApp(defineComponent({
      render: () => h(CreatePanel, { title: 'مهمة جديدة', backTo: '/tasks' }),
    }))
    app.component('UButton', defineComponent({
      inheritAttrs: false,
      setup(_, { attrs }) { return () => h('button', attrs) },
    }))
    app.component('USlideover', defineComponent({
      inheritAttrs: false,
      props: { open: Boolean, title: String, description: String, side: String, dismissible: Boolean, ui: Object },
      emits: ['update:open'],
      setup(props, { emit }) {
        return () => h('div', {
          role: 'dialog',
          'data-open': props.open,
          onDismiss: () => emit('update:open', false),
        })
      },
    }))
    const host = createHostNode()
    app.mount(host)
    mountedApps.push(app)

    const dialog = findNode(host, node => node.props.role === 'dialog')
    expect(dialog).toBeTruthy()
    const dismiss = dialog!.props.onDismiss as (() => Promise<void> | void) | undefined
    expect(dismiss).toBeTypeOf('function')
    dismiss?.()
    // The stub's handler does not return the panel's async push; wait for the
    // router to settle on the destination instead of on the handler.
    await vi.waitFor(() => expect(router.currentRoute.value.path).toBe('/tasks'))
  })

  it('names its dialog by the h1 and describes it by the line under it', async () => {
    router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/tasks', component: { template: '<div/>' } },
        { path: '/tasks/new', component: { template: '<div/>' } },
      ],
    })
    await router.push('/tasks/new')
    await router.isReady()

    const CreatePanel = loadCreatePanel()
    let content: Record<string, unknown> | undefined
    const app = hostRenderer.createApp(defineComponent({
      render: () => h(CreatePanel, { title: 'مهمة جديدة', description: 'تُضاف إلى المشروع', backTo: '/tasks' }),
    }))
    app.component('UButton', defineComponent({
      inheritAttrs: false,
      setup(_, { attrs }) { return () => h('button', attrs) },
    }))
    app.component('USlideover', defineComponent({
      inheritAttrs: false,
      props: { open: Boolean, title: String, description: String, side: String, dismissible: Boolean, ui: Object, content: Object },
      emits: ['update:open'],
      setup(props, { slots }) {
        return () => {
          content = props.content as Record<string, unknown> | undefined
          return h('div', { role: 'dialog' }, [slots.header?.({ close: () => undefined }), slots.body?.()])
        }
      },
    }))
    const host = createHostNode()
    app.mount(host)
    mountedApps.push(app)

    const heading = findNode(host, node => node.type === 'h1')
    const description = findNode(host, node => node.type === 'p')
    expect(heading?.props.id).toBeTruthy()
    expect(content?.['aria-labelledby']).toBe(heading!.props.id)
    expect(description?.props.id).toBeTruthy()
    expect(content?.['aria-describedby']).toBe(description!.props.id)
  })

  it.each([
    { guard: 'lets the navigation through', allow: true, open: false },
    { guard: 'keeps the page', allow: false, open: true },
  ])('is open=$open after a close when the guard $guard', async ({ allow, open }) => {
    router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/tasks', component: { template: '<div/>' } },
        { path: '/tasks/new', component: { template: '<div/>' } },
      ],
    })
    await router.push('/tasks/new')
    router.beforeEach(() => allow)
    let settled = false
    router.afterEach(() => { settled = true })

    const CreatePanel = loadCreatePanel()
    let slideover: { open: boolean; dismiss: () => void } | undefined
    const app = hostRenderer.createApp(defineComponent({ render: () => h(CreatePanel, { title: 'x', backTo: '/tasks' }) }))
    app.component('USlideover', defineComponent({
      inheritAttrs: false,
      props: { open: Boolean, title: String, description: String, side: String, dismissible: Boolean, ui: Object, content: Object },
      emits: ['update:open'],
      setup(props, { emit }) {
        return () => {
          slideover = { open: props.open, dismiss: () => emit('update:open', false) }
          return h('div')
        }
      },
    }))
    app.mount(createHostNode())
    mountedApps.push(app)

    slideover!.dismiss()
    await vi.waitFor(() => expect(settled).toBe(true))
    await Vue.nextTick()
    expect(slideover!.open).toBe(open)
  })
})
