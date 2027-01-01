import { computed, toValue, type MaybeRefOrGetter } from 'vue'

/** The cookie that remembers each table's column choice; read on the server, so a stored choice never flashes. */
export const TABLE_COLUMNS_COOKIE = 'liwan-table-columns'

export type ColumnChoice = { id: string; label: string; locked?: boolean; defaultHidden?: boolean }
export type ColumnState = ColumnChoice & { visible: boolean }

/** Table id -> column id -> visible. Holds only what differs from the table's declared defaults. */
type Overrides = Record<string, Record<string, boolean>>

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

/** The cookie is the visitor's to edit: keep the well-formed entries and drop the rest. */
function parseOverrides(value: unknown): Overrides {
  if (!isRecord(value)) return {}
  return Object.fromEntries(Object.entries(value).flatMap(([tableId, columns]) => {
    if (!isRecord(columns)) return []
    const entries = Object.entries(columns).filter((entry): entry is [string, boolean] => typeof entry[1] === 'boolean')
    return entries.length ? [[tableId, Object.fromEntries(entries)]] : []
  }))
}

/** Ids are free text, so `constructor` or `toString` must not find a member of the prototype. */
function own<T>(record: Record<string, T> | undefined, key: string): T | undefined {
  return record && Object.hasOwn(record, key) ? record[key] : undefined
}

/**
 * The visible columns of one list table: a per-browser preference over the defaults the table declares.
 * A locked column is always visible. Every caller with the same `tableId` stays in step.
 */
export function useTableColumns(tableId: string, columns: MaybeRefOrGetter<ColumnChoice[]>) {
  const cookie = useCookie<Overrides>(TABLE_COLUMNS_COOKIE, {
    default: () => ({}),
    path: '/',
    sameSite: 'lax',
    maxAge: 60 * 60 * 24 * 365,
  })
  // One map for every table, shared so that callers in this tab stay in step. Another tab's write reaches the cookie
  // but not this map, so a write takes the other tables from the cookie; for this table, the last tab to write wins.
  const state = useState<Overrides>('table-columns', () => parseOverrides(cookie.value))

  const choices = computed<ColumnState[]>(() => toValue(columns).map(column => ({
    ...column,
    visible: column.locked || (own(own(state.value, tableId), column.id) ?? !column.defaultHidden),
  })))

  function isVisible(id: string) {
    return choices.value.some(column => column.id === id && column.visible)
  }

  function setVisible(id: string, visible: boolean) {
    const column = toValue(columns).find(candidate => candidate.id === id)
    if (!column || column.locked) return
    const { [tableId]: _table, ...next } = parseOverrides(cookie.value)
    const { [id]: _previous, ...overrides } = own(state.value, tableId) ?? {}
    if (visible === !!column.defaultHidden) overrides[id] = visible
    if (Object.keys(overrides).length) next[tableId] = overrides
    state.value = next
    cookie.value = next
  }

  return { choices, isVisible, setVisible }
}
