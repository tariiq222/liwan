import { readFileSync } from 'node:fs'
import { compileScript, compileTemplate, parse } from '@vue/compiler-sfc'
import { renderToString } from '@vue/server-renderer'
import ts from 'typescript'
import * as Vue from 'vue'
import { computed, createSSRApp, defineComponent, h, ref, type RenderFunction } from 'vue'
import { TooltipContent, TooltipProvider, TooltipRoot, TooltipTrigger } from 'reka-ui'
import { describe, expect, it } from 'vitest'
import { moveId, stageMoveIndex } from '../../../../composables/stageOrder'

const filename = new URL('../StageListEditor.vue', import.meta.url)
const source = readFileSync(filename, 'utf8')
const parsed = parse(source, { filename: filename.pathname })
if (!parsed.descriptor.template) throw new Error('no template')
const compiled = compileTemplate({
  source: parsed.descriptor.template.content,
  filename: filename.pathname,
  id: 'stage-list-editor-ssr',
  compilerOptions: { mode: 'function', expressionPlugins: ['typescript'] },
})
const render = new Function('Vue', ts.transpileModule(compiled.code, {
  compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.None },
}).outputText)(Vue) as RenderFunction

const Stub = defineComponent({
  inheritAttrs: false,
  setup(_, { attrs, slots }) {
    return () => h('div', attrs, slots.default?.())
  },
})

describe('StageListEditor SSR', () => {
  async function renderStages(stages: { id: number; name: string; fold: boolean; task_count: number }[]) {
    const localStages = ref(stages)
    const hydrated = ref(true)
    const bindings = {
      props: { busy: false },
      stages,
      localStages,
      hydrated,
      disabled: computed(() => false),
      editingId: ref<number | string | null>(null),
      editDraft: ref(''),
      pendingDeleteId: ref<number | string | null>(null),
      renameInputEl: ref<HTMLInputElement | null>(null),
      newName: ref(''),
      foldOptions: computed(() => [
        { value: 'open', label: 'projects.stages.open' },
        { value: 'folded', label: 'projects.stages.folded' },
      ]),
      t: (key: string, params?: Record<string, unknown>) => params ? `${key}:${String(params.count)}` : key,
      onDragEnd: () => {},
      onHandleKeydown: () => {},
      startRename: () => {},
      cancelRename: () => {},
      commitRename: () => {},
      onFoldChange: () => {},
      submitAdd: () => {},
      requestDelete: () => {},
      cancelDelete: () => {},
      confirmDelete: () => {},
    }
    const app = createSSRApp(defineComponent({ setup: () => bindings, render }))
    for (const name of ['UButton', 'UInput', 'UIcon', 'UFormField', 'SharedSubCard', 'SharedInlineConfirm', 'VueDraggable']) app.component(name, Stub)
    app.component('SharedSegmentedControl', defineComponent({
      inheritAttrs: false,
      props: ['modelValue', 'items', 'label', 'size', 'disabled'],
      setup(props, { attrs }) {
        return () => h('div', {
          ...attrs,
          role: 'group',
          'aria-label': props.label,
          'data-slot': 'segmented-control',
          'data-size': props.size,
          'data-model-value': props.modelValue,
          'data-disabled': props.disabled ? 'true' : undefined,
        }, (props.items as Array<{ value: string; label: string }> | undefined)?.map(item =>
          h('button', { type: 'button', 'data-value': item.value, 'aria-pressed': String(item.value === props.modelValue) }, item.label),
        ))
      },
    }))
    app.component('UTooltip', defineComponent({
      props: ['text'],
      setup(props, { slots }) {
        // A closed tooltip renders no content on the server, so the text it was
        // given is surfaced here; the provider context is still exercised.
        return () => h('div', { 'data-tooltip-text': props.text }, [
          h(TooltipProvider, {}, { default: () => h(TooltipRoot, {}, { default: () => [
            h(TooltipTrigger, { asChild: true }, { default: () => slots.default?.() }),
            h(TooltipContent, {}, { default: () => props.text }),
          ] }) }),
        ])
      },
    }))
    app.component('TooltipProvider', TooltipProvider)
    app.component('Tooltip', TooltipRoot)
    app.component('TooltipTrigger', TooltipTrigger)
    app.component('TooltipContent', TooltipContent)

    return renderToString(app)
  }

  it('offers a plain delete for an empty stage', async () => {
    const html = await renderStages([{ id: 1, name: 'Empty', fold: false, task_count: 0 }])
    expect(html).toContain('data-testid="stage-delete"')
    // The rename pencil carries the only tooltip; the delete of an empty stage has none (no reason to explain).
    expect([...html.matchAll(/data-tooltip-text="([^"]*)"/g)].map(match => match[1])).toEqual(['projects.stages.rename'])
  })

  it('replaces the delete of an occupied stage with a tooltip naming the count', async () => {
    // A stage holding tasks cannot be deleted, and the reason has to be
    // readable rather than a control that silently does nothing.
    const html = await renderStages([{ id: 1, name: 'In use', fold: false, task_count: 2 }])
    expect(html).toContain('data-tooltip-text="projects.stages.notEmpty:2"')
    expect(html).toContain('data-state="closed"')
    // The control stays visible and disabled inside the tooltip, so the reason
    // is reachable; a removed button would explain nothing.
    expect(html).toMatch(/data-tooltip-text="projects\.stages\.notEmpty:2"[\s\S]*data-testid="stage-delete"[^>]*disabled/)
  })

  it('uses balanced max-w-4xl stage rows, a concise visible reorder hint, and a clear open/folded segmented control', async () => {
    const html = await renderStages([
      { id: 1, name: 'Open stage', fold: false, task_count: 0 },
      { id: 2, name: 'Folded stage', fold: true, task_count: 0 },
    ])
    expect(html).toContain('max-w-4xl')
    expect(html).not.toContain('max-w-3xl')
    expect(html).toContain('<p id="stage-reorder-help" class="text-xs text-toned">projects.stages.reorderHelp</p>')
    expect(html).not.toContain('sr-only')
    expect(html).toContain('aria-describedby="stage-reorder-help"')
    expect(html).toContain('title="projects.stages.reorderHint"')
    expect(html).not.toContain('<kbd')
    expect(html).toContain('projects.stages.boardColumn')
    expect(html).toContain('aria-label="projects.stages.boardColumn: Open stage"')
    expect(html).toContain('aria-label="projects.stages.boardColumn: Folded stage"')
    expect(html).toContain('data-size="sm"')
    expect(html).toMatch(/aria-label="projects\.stages\.boardColumn: Open stage"[^>]*data-model-value="open"[\s\S]*data-value="open" aria-pressed="true">projects\.stages\.open<\/button><button type="button" data-value="folded" aria-pressed="false">projects\.stages\.folded<\/button>/)
    expect(html).toMatch(/aria-label="projects\.stages\.boardColumn: Folded stage"[^>]*data-model-value="folded"[\s\S]*data-value="open" aria-pressed="false">projects\.stages\.open<\/button><button type="button" data-value="folded" aria-pressed="true">projects\.stages\.folded<\/button>/)
  })

  it('caps the add-stage input width, shows a placeholder and uses a neutral outline button while empty', async () => {
    const html = await renderStages([])
    expect(html).toContain('max-w-md')
    expect(html).toMatch(/placeholder="projects\.stages\.addPlaceholder"[^>]*data-testid="stage-add-input"/)
    expect(html).toMatch(/color="neutral"[^>]*variant="outline"[^>]*data-testid="stage-add-button"/)
  })

  it('emits fold only when switching between open and folded states', () => {
    const script = compileScript(parsed.descriptor, { id: 'stage-list-editor-script' }).content
      .replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '')
      .replace('export default', 'return')
    const bindings = {
      _defineComponent: Vue.defineComponent,
      ref: Vue.ref,
      shallowRef: Vue.shallowRef,
      computed: Vue.computed,
      watch: Vue.watch,
      nextTick: Vue.nextTick,
      useI18n: () => ({ t: (key: string) => key }),
      useHydrated: () => Vue.ref(true),
      VueDraggable: Stub,
      moveId,
      stageMoveIndex,
    }
    const component = new Function(...Object.keys(bindings), ts.transpileModule(script, {
      compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.None },
    }).outputText)(...Object.values(bindings))
    const emitted: unknown[][] = []
    const stage = { id: 1, name: 'Open stage', fold: false, task_count: 0 }
    const scope = Vue.effectScope()
    const state = scope.run(() => component.setup({ stages: [stage], busy: false }, { emit: (...args: unknown[]) => emitted.push(args), expose: () => {} }))
    expect(state.foldOptions.value).toEqual([
      { value: 'open', label: 'projects.stages.open' },
      { value: 'folded', label: 'projects.stages.folded' },
    ])
    state.onFoldChange(stage, false)
    expect(emitted).toEqual([])
    state.onFoldChange(stage, true)
    expect(emitted).toEqual([['fold', 1, true]])
    scope.stop()
  })
})
