import { mkdtempSync, mkdirSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterEach, describe, expect, it } from 'vitest'
import { siteComponents } from '../../stories/settings/integrationFixtures'
import { buildLocalePlan } from '../build/routeLocalePlan'

const messageAt = (messages: Record<string, unknown>, key: string): unknown =>
  key.split('.').reduce<unknown>((node, part) => (node as Record<string, unknown> | undefined)?.[part], messages)

const roots: string[] = []
function fixture() {
  const root = mkdtempSync(join(tmpdir(), 'liwan-route-locales-'))
  roots.push(root)
  function file(path: string, value: string | object) {
    const target = join(root, path)
    mkdirSync(join(target, '..'), { recursive: true })
    writeFileSync(target, typeof value === 'string' ? value : JSON.stringify(value))
    return target
  }
  for (const locale of ['ar', 'en']) {
    file(`i18n/locales/${locale}/common.json`, { nav: { tasks: `${locale} tasks` } })
    file(`i18n/locales/${locale}/tasks.json`, { tasks: { title: `${locale} tasks`, state: { done: 'Done' } } })
    file(`i18n/locales/${locale}/finance.json`, { finance: { title: 'Finance', nav: { invoices: 'Invoices' }, document: { body: 'Heavy finance body' } } })
    file(`i18n/locales/${locale}/hr.json`, { hr: { title: 'HR', bell: { leave: 'Leave {name}' }, employee: { body: 'Heavy HR body' } } })
  }
  return { root, file, plan: (extra = {}) => buildLocalePlan({ srcDir: join(root, 'app'), localesDir: join(root, 'i18n/locales'), ...extra }) }
}

afterEach(() => { for (const root of roots.splice(0)) rmSync(root, { recursive: true, force: true }) })

describe('route locale discovery', () => {
  it('discovers a new app without a central registry edit and leaves it out of shell messages', () => {
    const f = fixture()
    for (const locale of ['ar', 'en']) f.file(`i18n/locales/${locale}/new-app.json`, { newApp: { title: 'New application' } })
    f.file('app/pages/new-app/index.vue', '<template>{{ $t("newApp.title") }}</template>')
    const plan = f.plan()
    expect(plan.pages['pages/new-app/index.vue']).toEqual(['new-app'])
    expect(plan.shell.ar).not.toHaveProperty('newApp')
    expect(plan.shell.en).not.toHaveProperty('newApp')
  })

  it('follows Nuxt component names, autoimports and local imports for deep links', () => {
    const f = fixture()
    f.file('app/pages/tasks/[id].vue', '<script setup>useTaskState()</script><template><TaskDetails /></template>')
    const component = f.file('app/components/tasks/Details.vue', '<template>{{ $t("tasks.title") }}</template>')
    const composable = f.file('app/composables/useTaskState.ts', 'import { stateLabel } from "../utils/taskState"; export function useTaskState() { return stateLabel() }')
    f.file('app/utils/taskState.ts', 'export function stateLabel() { return `tasks.state.${state}` }')
    const plan = f.plan({ components: [{ pascalName: 'TaskDetails', kebabName: 'task-details', filePath: component }], imports: [{ name: 'useTaskState', from: composable }] })
    expect(plan.pages['pages/tasks/[id].vue']).toEqual(['tasks'])
  })

  it('keeps shared dynamic navigation and bell keys without loading finance or HR bodies on tasks', () => {
    const f = fixture()
    f.file('app/pages/tasks.vue', '<template>{{ $t("tasks.title") }}</template>')
    f.file('app/modules/finance/manifest.ts', '// Visible navigation for finance.\nexport default {labelKey: "finance.nav.invoices"}')
    f.file('app/modules/hr/bell.ts', 'export const title = (kind, t) => t(`hr.bell.${kind}`)')
    const plan = f.plan()
    expect(plan.pages['pages/tasks.vue']).toEqual(['tasks'])
    expect(plan.shell.ar).toEqual({ finance: { nav: { invoices: 'Invoices' } }, hr: { bell: { leave: 'Leave {name}' } } })
    expect(plan.shell.en).not.toHaveProperty('finance.document')
    expect(plan.shell.en).not.toHaveProperty('hr.employee')
  })

  it('loads every file that contributes to the same namespace and resolves linked messages', () => {
    const f = fixture()
    for (const locale of ['ar', 'en']) f.file(`i18n/locales/${locale}/tasks-links.json`, { tasks: { subtitle: '@:finance.title' } })
    f.file('app/pages/tasks.vue', '<template>{{ $t("tasks.title") }}{{ $t("tasks.subtitle") }}</template>')
    expect(f.plan().pages['pages/tasks.vue']).toEqual(['finance', 'tasks', 'tasks-links'])
  })

  it('fails when a locale namespace pair is missing', () => {
    const f = fixture()
    f.file('i18n/locales/ar/unpaired.json', { unpaired: { title: 'Missing English' } })
    expect(() => f.plan()).toThrow(/locale namespace files differ/)
  })

  it('does not load another app merely because its file extends a shared errors root', () => {
    const f = fixture()
    for (const locale of ['ar', 'en']) {
      f.file(`i18n/locales/${locale}/common.json`, { errors: { generic: 'Try again' } })
      f.file(`i18n/locales/${locale}/crm.json`, { errors: { crm_import: 'Import failed' }, crm: { title: 'CRM' } })
    }
    f.file('app/pages/tasks.vue', '<template>{{ $t("tasks.title") }}{{ $t("errors.generic") }}</template>')
    expect(f.plan().pages['pages/tasks.vue']).toEqual(['tasks'])
  })

  it('preserves dynamic partial segments in scripts and Vue template literals', () => {
    const f = fixture()
    for (const locale of ['ar', 'en']) f.file(`i18n/locales/${locale}/finance.json`, { finance: { partners: { title: 'Customers' }, partnerKinds: { customer: 'Customer' } } })
    f.file('app/pages/finance.vue', '<template>{{ $t(`finance.partner${kind}.title`) }}</template>')
    f.file('app/modules/finance/manifest.ts', 'export const label = kind => `finance.partner${kind}`')
    const plan = f.plan()
    expect(plan.pages['pages/finance.vue']).toEqual(['finance'])
    expect(plan.shell.ar).toHaveProperty('finance.partners.title', 'Customers')
    expect(plan.shell.ar).toHaveProperty('finance.partnerKinds.customer', 'Customer')
  })

  it('ignores comment-only component, autoimport and locale references', () => {
    const f = fixture()
    f.file('app/pages/tasks.vue', '<script setup>// Same recipe as FinanceBody.vue and useHrBody()\n</script><!-- <FinanceBody /> hr.employee.body --><template>{{ $t("tasks.title") }}</template>')
    const component = f.file('app/components/finance/Body.vue', '<template>{{ $t("finance.document.body") }}</template>')
    const composable = f.file('app/composables/useHrBody.ts', 'export const useHrBody = () => "hr.employee.body"')
    expect(f.plan({ components: [{ pascalName: 'FinanceBody', filePath: component }], imports: [{ name: 'useHrBody', from: composable }] }).pages['pages/tasks.vue']).toEqual(['tasks'])
  })

  it('follows registered shared-layer components and package aliases to discovery-only messages', () => {
    const f = fixture()
    f.file('app/pages/finance.vue', '<template><SharedFinanceSummary /></template>')
    const component = f.file('layers/ui/app/components/shared/FinanceSummary.vue', '<script setup>import { label } from "@liwan/ui/app/utils/label"</script><template>{{ $t(label) }}</template>')
    f.file('layers/ui/app/utils/label.ts', 'export const label = "finance.document.body"')
    const plan = f.plan({ layerDirs: [join(f.root, 'layers/ui/app')], aliases: { '@liwan/ui': join(f.root, 'layers/ui') }, components: [{ pascalName: 'SharedFinanceSummary', filePath: component }] })
    expect(plan.pages['pages/finance.vue']).toEqual(['finance'])
    expect(plan.shell.ar).not.toHaveProperty('finance.document')
  })

  it('preserves template interpolation and regex literals while removing script comments', () => {
    const f = fixture()
    f.file('app/pages/finance.vue', '<script setup>const expression = /a\\//; const text = `prefix ${1} // template tail`; const label = "finance.document.body" // actual comment\n</script><template>{{ $t(label) }}</template>')
    expect(f.plan().pages['pages/finance.vue']).toEqual(['finance'])
  })
})

// A component an application offers to a website is drawn on the integrations pages with the label keys the server names,
// so no source of those pages spells the keys and the locale graph cannot find them by itself.
describe('the labels of the website components', () => {
  const web = join(import.meta.dirname, '../..')
  const labels = siteComponents.items.flatMap(item => [item.label, ...item.fields.flatMap(field => [field.label, ...(field.columns ?? []).map(column => column.label)])])

  it('are in a locale file each page that shows them loads, in both languages', () => {
    const plan = buildLocalePlan({ srcDir: join(web, 'app'), localesDir: join(web, 'i18n/locales') })
    const pages = ['pages/settings/integrations.vue', 'pages/settings/integrations/sites/[id].vue']
    expect(labels.length).toBeGreaterThan(0)
    const missing = pages.flatMap(page => ['ar', 'en'].flatMap(code => labels
      .filter(label => !plan.pages[page]!.some(file => typeof messageAt(plan.dictionaries[code]![file]!, label) === 'string'))
      .map(label => `${page} ${code} ${label}`)))
    expect(missing).toEqual([])
  }, 60_000)
})
