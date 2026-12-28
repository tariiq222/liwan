import { readFileSync } from 'node:fs'
import { compileScript, parse } from '@vue/compiler-sfc'
import { renderToString } from 'vue/server-renderer'
import ts from 'typescript'
import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import * as modeSwitch from '../zatcaModeSwitch'
import { ApiError } from '../../../../composables/useApi'
import { createI18n } from 'vue-i18n'
import ar from '../../../../../i18n/locales/ar/finance-governance.json'
import en from '../../../../../i18n/locales/en/finance-governance.json'
import { vueBindings } from '../../../../../tests/vueBindings'

function component(bindings: Record<string, unknown> = {}) {
  const filename = new URL('../ZatcaEnvironment.vue', import.meta.url).pathname
  const script = compileScript(parse(readFileSync(filename, 'utf8'), { filename }).descriptor, { id: 'ZatcaEnvironment', inlineTemplate: true }).content
    .replace(/^import\s*\{([^}]*)\}\s*from\s*['"]vue['"];?\s*$/gm, (_, names: string) => `const {${names.replace(/ as /g, ': ')}} = Vue`)
    .replace(/^import\s(?:type\s)?[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '').replace('export default', 'return')
  const base = {
    Vue, ...vueBindings, ...modeSwitch, ApiError,
    useI18n: () => ({ t: (key: string, params?: Record<string, unknown>) => params?.count === undefined ? key : `${key}:${params.count}` }),
    useAccess: () => ({ can: () => true }),
    useHydrated: () => Vue.ref(true),
    useSetZatcaMode: () => ({ mutateAsync: async () => ({}), isPending: Vue.ref(false) }),
    zatcaErrorMessage: () => '',
    ...bindings,
  }
  const code = ts.transpileModule(script, { compilerOptions: { module: ts.ModuleKind.None, target: ts.ScriptTarget.ES2022 } }).outputText
  return new Function(...Object.keys(base), code)(...Object.values(base))
}

// The environment section compiled with its template and rendered on the server, with the shared pieces stubbed to plain markup.
async function render({ editable = true, ...rest }: { mode: 'sandbox' | 'preprod' | 'prod'; testDocuments: number; editable?: boolean }) {
  const props = { ...rest, editable }
  const section = component()
  const passthrough = (tag: string) => Vue.defineComponent({ inheritAttrs: true, setup: (_, { slots }) => () => Vue.h(tag, slots.default?.()) })
  const app = Vue.createSSRApp(section, props)
  app.component('SharedRecordSection', passthrough('section'))
    .component('SharedInlineConfirm', passthrough('div'))
    .component('UButton', Vue.defineComponent({ props: ['label'], setup: (p, { attrs }) => () => Vue.h('button', attrs, p.label) }))
    .component('UFormField', passthrough('div'))
    .component('URadioGroup', passthrough('div'))
    .component('UInput', passthrough('input'))
    .component('UCheckbox', passthrough('input'))
    .component('UAlert', passthrough('div'))
  return renderToString(app)
}

describe('ZatcaEnvironment test documents line', () => {
  it('shows the count of test documents on the page for a company in a test environment', async () => {
    const html = await render({ mode: 'sandbox', testDocuments: 3 })
    expect(html).toContain('data-testid="finance-zatca-test-documents-note"')
    expect(html).toContain('financeGovernance.zatca.environment.testDocuments.count:3')
  })

  it('keeps showing it once production is reached, where the switch is gone', async () => {
    const html = await render({ mode: 'prod', testDocuments: 2 })
    expect(html).toContain('data-testid="finance-zatca-test-documents-note"')
    expect(html).not.toContain('finance-zatca-mode-open')
  })

  it('shows no line when there is no test document', async () => {
    const html = await render({ mode: 'sandbox', testDocuments: 0 })
    expect(html).not.toContain('finance-zatca-test-documents-note')
  })
})

describe('ZatcaEnvironment on a branch', () => {
  it('offers the switch on the main company and explains on a branch where it is', async () => {
    const root = await render({ mode: 'sandbox', testDocuments: 0 })
    expect(root).toContain('data-testid="finance-zatca-mode-open"')
    expect(root).toContain('financeGovernance.zatca.environment.resetNote')
    const branch = await render({ mode: 'sandbox', testDocuments: 0, editable: false })
    expect(branch).not.toContain('finance-zatca-mode-open')
    expect(branch).toContain('financeGovernance.zatca.environment.rootOnly')
    expect(branch).not.toContain('financeGovernance.zatca.environment.resetNote')
  })
})


type HostNode = { type: string; text: string; props: Record<string, any>; children: HostNode[]; parent: HostNode | null }
const node = (type = 'root', text = ''): HostNode => ({ type, text, props: {}, children: [], parent: null })
const renderer = Vue.createRenderer<HostNode, HostNode>({
  patchProp: (el, key, _old, value) => { el.props[key] = value },
  insert(child, parent, anchor) {
    if (child.parent) child.parent.children.splice(child.parent.children.indexOf(child), 1)
    child.parent = parent
    const index = anchor ? parent.children.indexOf(anchor) : -1
    parent.children.splice(index < 0 ? parent.children.length : index, 0, child)
  },
  remove(child) { if (child.parent) child.parent.children.splice(child.parent.children.indexOf(child), 1) },
  createElement: type => node(type), createText: text => node('text', text), createComment: () => node('comment'),
  setText: (el, text) => { el.text = text },
  setElementText: (el, text) => { el.text = text; el.children = [] },
  parentNode: el => el.parent, nextSibling: el => el.parent?.children[el.parent.children.indexOf(el) + 1] ?? null,
})
const allNodes = (root: HostNode): HostNode[] => [root, ...root.children.flatMap(allNodes)]
const textOf = (root: HostNode): string => root.text + root.children.map(textOf).join('')

async function refusedSwitch(code: string, details: Record<string, unknown>, locale: 'ar' | 'en') {
  const i18n = createI18n({ legacy: false, locale, messages: { ar, en } })
  const app = renderer.createApp(component({
    useI18n: () => i18n.global,
    useSetZatcaMode: () => ({ mutateAsync: async () => { throw new ApiError(422, code, 'refused', undefined, details) }, isPending: Vue.ref(false) }),
  }), { mode: 'sandbox', testDocuments: 0, editable: true })
  const passthrough = (tag: string) => Vue.defineComponent({ setup: (_, { slots }) => () => Vue.h(tag, slots.default?.()) })
  for (const name of ['SharedRecordSection', 'UFormField', 'URadioGroup', 'UInput', 'UCheckbox']) app.component(name, passthrough(name))
  app.component('UButton', Vue.defineComponent({ props: ['label'], setup: p => () => Vue.h('button', p.label) }))
  app.component('SharedInlineConfirm', Vue.defineComponent({ emits: ['confirm'], setup: (_, { emit }) => () => Vue.h('button', { 'data-testid': 'confirm-switch', onClick: () => emit('confirm') }) }))
  app.component('UAlert', Vue.defineComponent({ props: ['title'], setup: (p, { slots }) => () => Vue.h('aside', [p.title, slots.description?.()]) }))
  app.component('NuxtLink', Vue.defineComponent({ props: ['to'], setup: (p, { slots }) => () => Vue.h('a', { href: p.to }, slots.default?.()) }))
  const root = node()
  app.mount(root)
  const find = (key: string, value: string) => allNodes(root).find(el => el.props[key] === value)!
  find('data-testid', 'finance-zatca-mode-open').props.onClick()
  await Vue.nextTick()
  allNodes(root).find(el => el.type === 'UInput')!.props['onUpdate:modelValue']('SIMULATION')
  await Vue.nextTick()
  find('data-testid', 'finance-zatca-mode-form').props.onSubmit({ preventDefault() {} })
  await Vue.nextTick()
  await find('data-testid', 'confirm-switch').props.onClick()
  await Vue.nextTick()
  return { root, app }
}

describe('ZatcaEnvironment refused establishment switch', () => {
  it.each([
    ['ar', 'company_profile_incomplete', 'عنوان', 'صلاحية'],
    ['en', 'company_profile_incomplete', 'address', 'access'],
    ['ar', 'zatca_backlog_pending', 'مستندات', 'صلاحية'],
    ['en', 'zatca_backlog_pending', 'documents', 'access'],
  ] as const)('names the affected branch and gives safe localized guidance: %s %s', async (locale, code, correction, permission) => {
    const { root, app } = await refusedSwitch(code, { branch: { id: 42, name: 'فرع الرياض' } }, locale)
    try {
      const alert = allNodes(root).find(el => el.type === 'aside')!
      expect(textOf(alert)).toContain('فرع الرياض')
      expect(textOf(alert)).toContain(correction)
      expect(textOf(alert)).toContain(permission)
      expect(allNodes(alert).filter(el => el.type === 'a')).toEqual([])
    } finally { app.unmount() }
  })

  it.each([
    ['company_profile_incomplete', '/settings/company'],
    ['zatca_backlog_pending', '/settings/apps/finance?tab=compliance#zatca'],
  ])('keeps the current company correction link for %s', async (code, href) => {
    const { root, app } = await refusedSwitch(code, {}, 'en')
    try { expect(allNodes(root).find(el => el.type === 'a')?.props.href).toBe(href) }
    finally { app.unmount() }
  })
})
