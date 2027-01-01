import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, parse } from '@vue/compiler-sfc'
import { renderToString } from '@vue/server-renderer'
import ts from 'typescript'
import * as Vue from 'vue'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, fakeT } from '@liwan/ui/test/helpers/renderShared'
import { formatDate } from '@liwan/ui/app/utils/formatDate'
import { useTableColumns, type ColumnState } from '@liwan/ui/app/composables/useTableColumns'
import { hrAccessBadge } from '../../../utils/hrAccessBadge'

// The server fills an employee's `access` only for a caller holding
// hr.employees.access_status.read. The directory's real <script setup> and template are
// rendered to HTML; SharedDataTable is a stand-in that prints the column ids it receives
// and calls the page's own cell and mobile-row slots for every row.
const filename = resolve(import.meta.dirname, '../DirectoryTable.vue')
const descriptor = parse(readFileSync(filename, 'utf8'), { filename }).descriptor
const code = ts.transpileModule(compileScript(descriptor, { id: 'directory', inlineTemplate: true }).content, {
  compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS, esModuleInterop: true },
}).outputText

const EMPLOYEES = [
  { id: 1, name: 'نورة', job_title: 'محللة', department: { id: 2, name: 'التقنية' }, manager: null, active: true, access: { status: 'active' }, joined_on: '2025-03-09', employee_number: 'E1001', work_email: 'noura@example.test' },
  { id: 2, name: 'سالم', job_title: null, department: null, manager: null, active: true, joined_on: null, employee_number: null, work_email: '' },
]

// The picker is the shared one; its stand-in records what the page offers it.
let offered: ColumnState[] = []
const ColumnPicker = Vue.defineComponent({
  props: { choices: { type: Array, required: true } },
  setup(props) {
    return () => { offered = props.choices as ColumnState[]; return Vue.h('div') }
  },
})

let storedColumns: Record<string, Record<string, boolean>> | undefined
beforeEach(() => {
  offered = []
  storedColumns = undefined
  const states = new Map<string, Vue.Ref<unknown>>()
  vi.stubGlobal('useCookie', () => Vue.ref(storedColumns ?? {}))
  vi.stubGlobal('useState', (key: string, init: () => unknown) => {
    if (!states.has(key)) states.set(key, Vue.ref(init()))
    return states.get(key)
  })
})

const Stub = (name: string) => Vue.defineComponent({ name, inheritAttrs: false, setup(_, { slots }) { return () => Vue.h('div', { 'data-stub': name }, slots.default?.()) } })
const DataTable = Vue.defineComponent({
  props: { rows: { type: Array, required: true }, columns: { type: Array, required: true } },
  setup(props, { slots }) {
    return () => Vue.h('table', [
      Vue.h('thead', (props.columns as { id: string }[]).map(column => Vue.h('th', { 'data-column': column.id }))),
      ...(props.rows as Record<string, unknown>[]).map(row => Vue.h('tr', [
        ...(props.columns as { id: string }[]).map(column => Vue.h('td', { 'data-cell': column.id }, slots[`${column.id}-cell`]?.({ row: { original: row } }))),
        Vue.h('td', { 'data-mobile': '' }, slots['mobile-row']?.({ row })),
      ])),
    ])
  },
})

function load(can: (capability: string) => boolean): Vue.Component {
  const route = { path: '/hr', fullPath: '/hr', query: {}, hash: '' }
  const query = (data: unknown) => ({ data: Vue.ref(data), isLoading: Vue.ref(false), isPlaceholderData: Vue.ref(false), error: Vue.ref(null), refetch: () => undefined })
  const mutation = () => ({ mutateAsync: async () => undefined, isPending: Vue.ref(false) })
  const modules: Record<string, unknown> = {
    'vue': Vue,
    '@/composables/useApi': { ApiError: class extends Error {} },
    '@/utils/hrAccessBadge': { hrAccessBadge },
    '@liwan/ui/app/components/shared/data/FilterBar.vue': { __esModule: true, default: Vue.defineComponent({ inheritAttrs: false, setup(_, { slots }) { return () => Vue.h('div', slots.actions?.()) } }) },
    '@/composables/useHrDepartments': { useHrDepartments: () => query({ items: [], total: 0 }) },
    '@/composables/useHrEmployees': { useHrEmployees: () => query({ items: EMPLOYEES, total: EMPLOYEES.length }), useArchiveHrEmployee: mutation, useUnarchiveHrEmployee: mutation },
    '@liwan/ui/app/utils/safeReturnTo': { returnToQuery: (value: string) => ({ returnTo: value }) },
    '@/composables/useHrSearch': { hasPendingHrSearch: () => false, hrCommittedListParams: () => ({ offset: 0 }) },
    '@vueuse/core': { refDebounced: (value: unknown) => value },
    '@liwan/ui/app/utils/formatDate': { formatDate },
  }
  const require = (specifier: string) => {
    if (specifier in modules) return modules[specifier]
    throw new Error(`DirectoryTable.vue imports ${specifier}; add it to the test modules`)
  }
  const globals: Record<string, unknown> = {
    ref: Vue.ref, computed: Vue.computed, watch: Vue.watch,
    useI18n: () => ({ t: fakeT() }), useAccess: () => ({ can }), useHydrated: () => Vue.ref(true),
    useRoute: () => route, useRouter: () => ({ replace: () => undefined }), useTableColumns,
  }
  const exports: { default?: Vue.Component } = {}
  new Function('require', 'exports', ...Object.keys(globals), code)(require, exports, ...Object.values(globals))
  return exports.default!
}

async function render(capabilities: string[]) {
  const app = Vue.createSSRApp({ render: () => Vue.h(load(capability => capabilities.includes(capability))) })
  app.config.globalProperties.$t = fakeT() as never
  app.config.warnHandler = () => undefined
  const slotted = Vue.defineComponent({ inheritAttrs: false, setup(_, { slots }) { return () => Vue.h('div', [slots.filters?.(), slots.default?.(), slots.footer?.()]) } })
  app.component('SharedColumnPicker', ColumnPicker)
  const badge = Vue.defineComponent({ inheritAttrs: false, setup(_, { attrs }) { return () => Vue.h('span', { 'data-testid': attrs['data-testid'], 'data-label': attrs.label }) } })
  for (const [tag, component] of Object.entries({
    ...DEFAULT_STUBS, SharedListCard: slotted, SharedDataTable: DataTable, SharedStatusBadge: badge,
    SharedPersonAvatar: Stub('avatar'), NuxtLink: Stub('link'), SharedRowActions: Stub('actions'), SharedListFooter: Stub('footer'), SharedEmptyState: Stub('empty'), SharedInlineConfirm: Stub('confirm'),
  })) app.component(tag, component)
  return renderToString(app)
}

describe('the directory account column follows hr.employees.access_status.read', () => {
  it('hides the column, its cells and the mobile badge without the capability', async () => {
    const html = await render(['hr.employees.read'])
    expect(html).toContain('data-column="name"')
    expect(html).toContain('data-column="status"')
    expect(html).not.toContain('data-column="access"')
    expect(html).not.toContain('data-cell="access"')
    expect(html).not.toContain('data-testid="hr-access-badge"')
    expect(html).not.toContain('hr.directory.columns.account')
  })

  it('shows the column and one badge per row in each presentation with the capability', async () => {
    const html = await render(['hr.employees.read', 'hr.employees.access_status.read'])
    expect(html).toContain('data-column="access"')
    expect(html.match(/data-cell="access"/g)).toHaveLength(EMPLOYEES.length)
    // One badge in the table cell and one in the mobile row, for every employee.
    expect(html.match(/data-testid="hr-access-badge"/g)).toHaveLength(EMPLOYEES.length * 2)
  })
})

const columnIds = (html: string) => [...html.matchAll(/data-column="(\w+)"/g)].map(match => match[1])
const cells = (html: string, id: string) => [...html.matchAll(new RegExp(`<td data-cell="${id}"[^>]*>(.*?)</td>`, 'g'))].map(match => match[1]!)
const READER = ['hr.employees.read']
const MANAGER = ['hr.employees.read', 'hr.employees.manage', 'hr.employees.access_status.read']
const ALL_ON = { 'hr-directory': { joinedOn: true, employeeNumber: true, email: true } }

describe('the directory optional columns', () => {
  it('draws today\'s columns when no choice is stored', async () => {
    expect(columnIds(await render(READER))).toEqual(['name', 'department', 'manager', 'status'])
    expect(columnIds(await render(MANAGER))).toEqual(['name', 'department', 'manager', 'status', 'access', 'manage'])
  })

  it('offers email to every reader and the private columns to managers only, with name and actions locked', async () => {
    await render(READER)
    expect(offered.map(column => column.id)).toEqual(['name', 'department', 'manager', 'email', 'status'])
    expect(offered.filter(column => column.locked).map(column => column.id)).toEqual(['name'])

    await render(MANAGER)
    expect(offered.map(column => column.id)).toEqual(['name', 'department', 'manager', 'joinedOn', 'employeeNumber', 'email', 'status', 'access', 'manage'])
    expect(offered.filter(column => column.locked).map(column => column.id)).toEqual(['name', 'manage'])
  })

  it('hides the picker below md, where the mobile row replaces the columns', async () => {
    expect(await render(READER)).toContain('class="hidden md:block" data-testid="hr-directory-columns"')
  })

  it('shows a manager the chosen columns with the row values and the no-value dash', async () => {
    storedColumns = ALL_ON
    const html = await render(MANAGER)
    expect(cells(html, 'joinedOn')[0]).toContain(formatDate('2025-03-09'))
    expect(cells(html, 'employeeNumber')[0]).toContain('E1001')
    expect(cells(html, 'email')[0]).toContain('noura@example.test')
    for (const id of ['joinedOn', 'employeeNumber', 'email']) {
      expect(cells(html, id)[1]).toContain('—')
      expect(cells(html, id)[1]).toContain('states.noValue')
    }
    // 240 + 176 + 104 + 120 + 128 + 220 + 112 + 144 + 56
    expect(html).toContain('--hr-directory-min:1300px')
  })

  it('gives a reader no manager-only column even when the stored choice turns it on', async () => {
    storedColumns = ALL_ON
    const html = await render(READER)
    expect(columnIds(html)).toEqual(['name', 'department', 'manager', 'email', 'status'])
    expect(html).not.toContain('data-cell="joinedOn"')
    expect(html).not.toContain('data-cell="employeeNumber"')
    expect(html).not.toContain('E1001')
  })
})
