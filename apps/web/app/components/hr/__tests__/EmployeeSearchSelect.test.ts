import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { hrManagerOptions, retryHrManagerQueries } from '../../../composables/useHrEmployees'

// The employee filter asks the server for one page of matches and looks the chosen employee up by id,
// so an employee beyond the first page can be searched, chosen and kept in the list.
const FILE = resolve(import.meta.dirname, '../EmployeeSearchSelect.vue')

function mount(
  modelValue: number | null,
  anyLabel: string | null = 'All employees',
  extra: { managers?: boolean; excludeId?: number; currentOption?: { id: number; name: string } | null } = {},
) {
  const descriptor = parse(readFileSync(FILE, 'utf8'), { filename: FILE }).descriptor
  const script = compileScript(descriptor, { id: 'employee-search-select' }).content
    .replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '').replace('export default', 'return')
  const asked: Array<Record<string, unknown>> = []
  const found = Vue.ref({ items: [{ id: 1, name: 'Amal' }, { id: 7, name: 'Self' }], total: 300 })
  const selected = Vue.ref<{ id: number; name: string } | undefined>(undefined)
  const listError = Vue.ref<unknown>(null)
  const selectedError = Vue.ref<unknown>(null)
  const listRefetch = vi.fn()
  const selectedRefetch = vi.fn()
  const emit = vi.fn()
  const bindings = {
    _defineComponent: Vue.defineComponent, ref: Vue.ref, computed: Vue.computed, useI18n: () => ({ t: (key: string) => key }),
    refDebounced: (value: Vue.Ref<string>) => value, hrManagerOptions, retryHrManagerQueries,
    useHrEmployees: (params: Vue.ComputedRef<Record<string, unknown>>) => ({
      data: Vue.computed(() => { asked.push(params.value); return found.value }),
      error: listError,
      refetch: listRefetch,
    }),
    useHrEmployee: () => ({ data: selected, error: selectedError, refetch: selectedRefetch }),
  }
  const component = new Function(...Object.keys(bindings), ts.transpileModule(script, { compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.None } }).outputText)(...Object.values(bindings))
  const props = Vue.reactive({ modelValue, anyLabel: anyLabel ?? undefined, placeholder: 'All employees', id: 'x', ...extra })
  return { state: component.setup(props, { expose: () => {}, emit }), asked, selected, listError, listRefetch, selectedRefetch, props, emit }
}

describe('EmployeeSearchSelect', () => {
  it('searches the server by name a page at a time, with the no-filter item first', () => {
    const { state, asked } = mount(null)
    expect(state.items.value).toEqual([{ value: 'all', label: 'All employees' }, { value: '1', label: 'Amal' }, { value: '7', label: 'Self' }])
    expect(asked.at(-1)).toEqual({ q: undefined, limit: 50 })
    expect(state.more.value).toBe(true)
    state.search.value = ' Zainab '
    state.items.value
    expect(asked.at(-1)).toEqual({ q: 'Zainab', limit: 50 })
  })

  it('asks the server for the people who may be a manager only when it picks one', () => {
    const manager = mount(null, 'None', { managers: true })
    manager.state.items.value
    expect(manager.asked.at(-1)).toMatchObject({ managers: true })
    const any = mount(null)
    any.state.items.value
    expect(any.asked.at(-1)?.managers).toBeUndefined()
  })

  it('leaves the no-filter item out for a required field', () => {
    expect(mount(null, null).state.items.value).toEqual([{ value: '1', label: 'Amal' }, { value: '7', label: 'Self' }])
  })

  it('keeps a chosen employee beyond the first page in the options', () => {
    const { state, selected } = mount(250)
    selected.value = { id: 250, name: 'Zainab' }
    expect(state.items.value.map((item: { label: string }) => item.label)).toEqual(['All employees', 'Amal', 'Self', 'Zainab'])
  })

  it('excludes self via excludeId and keeps currentOption visible before lookup settles', () => {
    const { state } = mount(99, 'None', { excludeId: 7, currentOption: { id: 99, name: 'Remote manager' } })
    expect(state.items.value).toEqual([
      { value: 'all', label: 'None' },
      { value: '1', label: 'Amal' },
      { value: '99', label: 'Remote manager' },
    ])
  })

  it('surfaces load errors and retries both list and selected lookup', () => {
    const { state, listError, listRefetch, selectedRefetch } = mount(99)
    expect(state.hasError.value).toBe(false)
    listError.value = new Error('network')
    expect(state.hasError.value).toBe(true)
    state.retry()
    expect(listRefetch).toHaveBeenCalledTimes(1)
    expect(selectedRefetch).toHaveBeenCalledTimes(1)
  })
})
