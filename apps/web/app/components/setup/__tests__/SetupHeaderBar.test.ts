import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { SETUP_STEP_KEYS, SetupProgressSchema } from '@liwan/contracts'
import { DEFAULT_STUBS, loadShared, renderShared } from '@liwan/ui/test/helpers/renderShared'
import * as setupSteps from '../../../composables/setup/setupSteps'

const file = resolve(import.meta.dirname, '../SetupHeaderBar.vue')

const SharedProgress = Vue.defineComponent({
  props: { value: { type: Number, default: 0 }, tone: { type: String, default: 'primary' } },
  setup: props => () => Vue.h('i', { 'data-progress': props.value, 'data-tone': props.tone }),
})

const messages = {
  'setup.header.label': 'أكمل الإعداد',
  'setup.header.completeLabel': 'إنهاء الإعداد',
  'setup.progress': '{done} من {total} خطوات',
  'setup.progressLabel': 'تقدّم الإعداد',
}

const makeProgress = (done: number, closed_at: string | null = null) => SetupProgressSchema.parse({
  steps: SETUP_STEP_KEYS.map((key, index) => ({ key, outcome: index < done ? 'done' : null, recorded_by: null, recorded_at: null })),
  closed_at,
  complete: done >= SETUP_STEP_KEYS.length,
})

async function render(opts: {
  allowed?: boolean
  demo?: boolean
  hydrated?: boolean
  data?: ReturnType<typeof makeProgress> | null
} = {}) {
  const openWizard = vi.fn()
  const useSetupProgress = vi.fn((_enabled: () => boolean) => ({
    data: Vue.ref(opts.data === undefined ? makeProgress(2) : (opts.data ?? undefined)),
  }))
  const html = await renderShared(file, {}, {}, {
    messages,
    stubs: { ...DEFAULT_STUBS, SharedProgress },
    globals: {
      useMe: () => ({ me: Vue.ref({ capabilities: [], platform: { is_demo: opts.demo ?? false } }) }),
      useHydrated: () => Vue.ref(opts.hydrated ?? true),
    },
    modules: {
      '@/composables/setup/useSetupProgress': { useSetupProgress },
      '@/composables/setup/useSetupWizard': { useSetupWizard: () => ({ openWizard }) },
      '@/composables/setup/setupSteps': { ...setupSteps, canUseSetup: () => opts.allowed ?? true },
    },
  })
  return { html, useSetupProgress, openWizard }
}

describe('SetupHeaderBar', () => {
  it('offers demo app selection without setup permissions or progress requests', async () => {
    const { html, useSetupProgress } = await render({ demo: true, allowed: false, data: null })
    expect(html).toContain('setup-demo-header')
    expect(html).not.toContain('setup-header-progress')
    expect(useSetupProgress.mock.calls[0]![0]()).toBe(false)
  })
  it('shows compact 2/7 progress pill and progress bar while setup is open', async () => {
    const { html } = await render()
    expect(html).toContain('data-testid="setup-header-bar"')
    expect(html).toContain('أكمل الإعداد')
    expect(html).toContain('2/7')
    expect(html).toContain('data-progress="29"')
    expect(html).toContain('data-tone="primary"')
  })

  it('shows completion label and success progress tone when all 7 steps are handled while still open', async () => {
    const { html } = await render({ data: makeProgress(7, null) })
    expect(html).toContain('إنهاء الإعداد')
    expect(html).toContain('7/7')
    expect(html).toContain('data-progress="100"')
    expect(html).toContain('data-tone="success"')
  })

  it('stays disabled before hydration', async () => {
    const { html } = await render({ hydrated: false })
    expect(html).toMatch(/<button[^>]*disabled[^>]*data-testid="setup-header-bar"|<button[^>]*data-testid="setup-header-bar"[^>]*disabled/)
  })

  it('only asks for progress when canUseSetup admits the session', async () => {
    const denied = await render({ allowed: false, data: null })
    expect(denied.useSetupProgress.mock.calls[0]![0]()).toBe(false)
    expect(denied.html).not.toContain('setup-header-bar')

    const allowed = await render({ allowed: true })
    expect(allowed.useSetupProgress.mock.calls[0]![0]()).toBe(true)
  })

  it('hides completely once the wizard is closed or progress is absent', async () => {
    expect((await render({ data: makeProgress(7, '2026-12-18T10:00:00Z') })).html).not.toContain('setup-header-bar')
    expect((await render({ data: null })).html).not.toContain('setup-header-bar')
  })

  it('opens the setup wizard modal with current progress when clicked after hydration', async () => {
    const progress = makeProgress(3)
    const openWizard = vi.fn()
    const hydrated = Vue.ref(false)
    const comp = loadShared(file, {
      messages,
      stubs: { ...DEFAULT_STUBS, SharedProgress },
      globals: {
        useMe: () => ({ me: Vue.ref({ capabilities: [] }) }),
        useHydrated: () => hydrated,
      },
      modules: {
        '@/composables/setup/useSetupProgress': { useSetupProgress: () => ({ data: Vue.ref(progress) }) },
        '@/composables/setup/useSetupWizard': { useSetupWizard: () => ({ openWizard }) },
        '@/composables/setup/setupSteps': { ...setupSteps, canUseSetup: () => true },
      },
    })
    interface HostNode { tag?: string; props: Record<string, unknown>; children: HostNode[]; parent: HostNode | null }
    const makeNode = (tag?: string): HostNode => ({ tag, props: {}, children: [], parent: null })
    const buttons: HostNode[] = []
    const renderer = Vue.createRenderer<HostNode, HostNode>({
      patchProp(el, key, _prev, next) { el.props[key] = next },
      insert(child, parent, anchor) {
        if (child.parent) {
          const prev = child.parent.children.indexOf(child)
          if (prev >= 0) child.parent.children.splice(prev, 1)
        }
        child.parent = parent
        const idx = anchor ? parent.children.indexOf(anchor) : -1
        if (idx >= 0) parent.children.splice(idx, 0, child)
        else parent.children.push(child)
      },
      remove(child) {
        if (!child.parent) return
        const idx = child.parent.children.indexOf(child)
        if (idx >= 0) child.parent.children.splice(idx, 1)
        child.parent = null
      },
      createElement(tag) {
        const node = makeNode(tag)
        if (tag === 'button') buttons.push(node)
        return node
      },
      createText: () => makeNode(),
      createComment: () => makeNode(),
      setText() {},
      setElementText() {},
      parentNode: node => node.parent,
      nextSibling: node => {
        if (!node.parent) return null
        const idx = node.parent.children.indexOf(node)
        return idx >= 0 ? (node.parent.children[idx + 1] ?? null) : null
      },
    })
    const app = renderer.createApp({ render: () => Vue.h(comp) })
    for (const [tag, stub] of Object.entries({ ...DEFAULT_STUBS, SharedProgress })) app.component(tag, stub)
    app.mount(makeNode('root'))
    await Vue.nextTick()
    try {
      const btn = buttons[0]!
      expect(btn.props.disabled).toBe(true)
      ;(btn.props.onClick as () => void)()
      expect(openWizard).not.toHaveBeenCalled()

      hydrated.value = true
      await Vue.nextTick()
      expect(btn.props.disabled).toBe(false)
      ;(btn.props.onClick as () => void)()
      expect(openWizard).toHaveBeenCalledWith({ progress })
    } finally {
      app.unmount()
    }
  })
})
