import { readFileSync } from 'node:fs'
import { compileScript, parse } from '@vue/compiler-sfc'
import { renderToString } from 'vue/server-renderer'
import ts from 'typescript'
import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import * as modeSwitch from '../zatcaModeSwitch'
import { vueBindings } from '../../../../../tests/vueBindings'

// The environment section compiled with its template and rendered on the server, with the shared pieces stubbed to plain markup.
async function render({ editable = true, ...rest }: { mode: 'sandbox' | 'preprod' | 'prod'; testDocuments: number; editable?: boolean }) {
  const props = { ...rest, editable }
  const filename = new URL('../ZatcaEnvironment.vue', import.meta.url).pathname
  const script = compileScript(parse(readFileSync(filename, 'utf8'), { filename }).descriptor, { id: 'ZatcaEnvironment', inlineTemplate: true }).content
    .replace(/^import\s*\{([^}]*)\}\s*from\s*['"]vue['"];?\s*$/gm, (_, names: string) => `const {${names.replace(/ as /g, ': ')}} = Vue`)
    .replace(/^import\s(?:type\s)?[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '').replace('export default', 'return')
  const base = {
    Vue, ...vueBindings, ...modeSwitch,
    useI18n: () => ({ t: (key: string, params?: Record<string, unknown>) => params?.count === undefined ? key : `${key}:${params.count}` }),
    useAccess: () => ({ can: () => true }),
    useHydrated: () => Vue.ref(true),
    useSetZatcaMode: () => ({ mutateAsync: async () => ({}), isPending: Vue.ref(false) }),
    zatcaErrorMessage: () => '',
  }
  const code = ts.transpileModule(script, { compilerOptions: { module: ts.ModuleKind.None, target: ts.ScriptTarget.ES2022 } }).outputText
  const component = new Function(...Object.keys(base), code)(...Object.values(base))
  const passthrough = (tag: string) => Vue.defineComponent({ inheritAttrs: true, setup: (_, { slots }) => () => Vue.h(tag, slots.default?.()) })
  const app = Vue.createSSRApp(component, props)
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
