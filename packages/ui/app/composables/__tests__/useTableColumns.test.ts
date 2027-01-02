import * as Vue from 'vue'
import { beforeEach, describe, expect, it } from 'vitest'
import { TABLE_COLUMNS_COOKIE, useTableColumns, type ColumnChoice } from '../useTableColumns'

// Nuxt's useCookie/useState, reduced to what the composable needs: one cookie ref and shared state by key.
const globals = globalThis as Record<string, unknown>
let cookie: Vue.Ref<unknown>
let states: Map<string, Vue.Ref<unknown>>
let cookieName = ''

function request(initial?: unknown) {
  states = new Map()
  cookie = Vue.ref(initial)
  globals.useCookie = (name: string, options: { default: () => unknown }) => {
    cookieName = name
    if (cookie.value === undefined) cookie.value = options.default()
    return cookie
  }
  globals.useState = (key: string, init: () => unknown) => {
    if (!states.has(key)) states.set(key, Vue.ref(init()))
    return states.get(key)
  }
}

const COLUMNS: ColumnChoice[] = [
  { id: 'name', label: 'Name', locked: true },
  { id: 'department', label: 'Department' },
  { id: 'email', label: 'Email', defaultHidden: true },
]

function visibility(table: ReturnType<typeof useTableColumns>) {
  return Object.fromEntries(table.choices.value.map(column => [column.id, column.visible]))
}

const DEFAULTS = { name: true, department: true, email: false }

describe('useTableColumns', () => {
  beforeEach(() => {
    cookieName = ''
    request()
  })

  it('shows the declared defaults and reads the liwan-table-columns cookie', () => {
    const table = useTableColumns('hr-directory', COLUMNS)
    expect(visibility(table)).toEqual(DEFAULTS)
    expect(table.choices.value[2]).toEqual({ id: 'email', label: 'Email', defaultHidden: true, visible: false })
    expect(table.isVisible('department')).toBe(true)
    expect(table.isVisible('email')).toBe(false)
    expect(cookieName).toBe(TABLE_COLUMNS_COOKIE)
    expect(TABLE_COLUMNS_COOKIE).toBe('liwan-table-columns')
  })

  it('applies a stored choice at once, before any mount', () => {
    request({ 'hr-directory': { department: false, email: true } })
    expect(visibility(useTableColumns('hr-directory', COLUMNS))).toEqual({ name: true, department: false, email: true })
  })

  it('keeps a locked column visible whatever the cookie says, and refuses to hide it', () => {
    request({ 'hr-directory': { name: false } })
    const table = useTableColumns('hr-directory', COLUMNS)
    expect(table.isVisible('name')).toBe(true)
    table.setVisible('name', false)
    expect(table.isVisible('name')).toBe(true)
    expect(cookie.value).toEqual({ 'hr-directory': { name: false } })
  })

  it('writes an override and leaves another table alone', () => {
    request({ tasks: { owner: false } })
    const table = useTableColumns('hr-directory', COLUMNS)
    table.setVisible('email', true)
    expect(table.isVisible('email')).toBe(true)
    expect(cookie.value).toEqual({ tasks: { owner: false }, 'hr-directory': { email: true } })
  })

  it('drops an override set back to its default, then the empty table entry', () => {
    request({ tasks: { owner: false } })
    const table = useTableColumns('hr-directory', COLUMNS)
    table.setVisible('email', true)
    table.setVisible('department', false)
    table.setVisible('email', false)
    expect(cookie.value).toStrictEqual({ tasks: { owner: false }, 'hr-directory': { department: false } })
    table.setVisible('department', true)
    expect(cookie.value).toStrictEqual({ tasks: { owner: false } })
  })

  it.each([
    ['not JSON', 'garbage'],
    ['an array', []],
    ['null', null],
    ['a table entry that is not an object', { 'hr-directory': 'garbage' }],
    ['a value that is not a boolean', { 'hr-directory': { email: 'yes', department: 0 } }],
    ['unknown table and column ids', { other: { email: true }, 'hr-directory': { salary: false } }],
  ])('falls back to the defaults on %s', (_case, stored) => {
    request(stored)
    const table = useTableColumns('hr-directory', COLUMNS)
    expect(visibility(table)).toEqual(DEFAULTS)
    table.setVisible('email', true)
    expect(table.isVisible('email')).toBe(true)
  })

  it.each([
    ['garbage', 'garbage'],
    ['a value that is not a boolean', { x: { a: 'yes' } }],
    ['an empty table entry', { x: {} }],
  ])('writes a clean map on the first choice after %s', (_case, stored) => {
    request(stored)
    useTableColumns('hr-directory', COLUMNS).setVisible('email', true)
    expect(cookie.value).toStrictEqual({ 'hr-directory': { email: true } })
  })

  it.each(['constructor', 'toString'])('treats %s as an unknown table and column id', (id) => {
    request({ other: { email: true } })
    const table = useTableColumns(id, [{ id, label: id }, { id: 'email', label: 'Email', defaultHidden: true }])
    expect(table.isVisible(id)).toBe(true)
    expect(table.isVisible('email')).toBe(false)
    table.setVisible(id, false)
    expect(table.isVisible(id)).toBe(false)
    // Not toStrictEqual: it compares `.constructor`, which is a column id here.
    expect(cookie.value).toEqual({ other: { email: true }, [id]: { [id]: false } })
  })

  it('shows a column named like a prototype member on a table that has stored choices', () => {
    request({ 'hr-directory': { email: true } })
    const table = useTableColumns('hr-directory', [{ id: 'constructor', label: 'Constructor', defaultHidden: true }])
    expect(table.choices.value[0]!.visible).toBe(false)
  })

  it('keeps what another tab stored for another table since this one loaded', () => {
    const table = useTableColumns('hr-directory', COLUMNS)
    // Nuxt's useCookie syncs another tab's write into the cookie ref, not into this tab's shared state.
    cookie.value = { tasks: { owner: false } }
    table.setVisible('email', true)
    expect(cookie.value).toStrictEqual({ tasks: { owner: false }, 'hr-directory': { email: true } })
  })

  it('shares the choice between callers of one table id', () => {
    const picker = useTableColumns('hr-directory', COLUMNS)
    const table = useTableColumns('hr-directory', COLUMNS)
    picker.setVisible('email', true)
    expect(table.isVisible('email')).toBe(true)
  })

  it('applies a stored override to a column that appears later', () => {
    request({ 'hr-directory': { salary: true } })
    const columns = Vue.ref(COLUMNS)
    const table = useTableColumns('hr-directory', () => columns.value)
    expect(table.isVisible('salary')).toBe(false)
    columns.value = [...COLUMNS, { id: 'salary', label: 'Salary', defaultHidden: true }]
    expect(table.isVisible('salary')).toBe(true)
  })
})
