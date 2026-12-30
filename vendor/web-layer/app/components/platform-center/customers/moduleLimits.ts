import { SUBSCRIPTION_LIMITS } from '@liwan/contracts'

/** The numbers agreed for one subscription line, by limit key. A limit without a number keeps the package default. */
export type LimitMap = Record<string, number>
export type LimitRow = { key: string; label: { ar: string; en: string } | null; stored: number | null; current: number | null | undefined; known: boolean }
type RegistryLimit = { key: string; type: string; label_ar: string | null; label_en: string | null }
type LimitedLine = { id: number; limits?: LimitMap }

/** Empty text removes the override. Only plain western digits are a number, so nothing typed is ever rounded or reinterpreted. */
export function parseLimitInput(text: string): { ok: true; value: number | null } | { ok: false } {
  if (text === '') return { ok: true, value: null }
  if (!/^\d+$/.test(text)) return { ok: false }
  const value = Number(text)
  return value <= SUBSCRIPTION_LIMITS.limitValue ? { ok: true, value } : { ok: false }
}

/** The application's limits in catalog order, then the stored ones its catalog no longer lists. `current` is undefined where the workspace reports no number. */
export function limitRows(application: { limits: string[] }, line: { limits?: LimitMap }, delivered: Record<string, unknown> | null, registry: RegistryLimit[]): LimitRow[] {
  const stored = line.limits ?? {}
  const row = (key: string, known: boolean): LimitRow => {
    const named = known ? registry.filter(feature => feature.key === key && feature.type === 'limit') : []
    const { label_ar: ar, label_en: en } = named.length === 1 ? named[0]! : { label_ar: null, label_en: null }
    const running = delivered?.[key]
    return { key, label: ar && en ? { ar, en } : null, stored: stored[key] ?? null, current: running === null || typeof running === 'number' ? running : undefined, known }
  }
  return [...application.limits.map(key => row(key, true)), ...Object.keys(stored).filter(key => !application.limits.includes(key)).sort().map(key => row(key, false))]
}

/** The full replacement map: stored numbers survive unless they were edited, and `null` removes one. */
export function limitsDraft(stored: LimitMap | undefined, edits: ReadonlyMap<string, number | null>): LimitMap {
  const draft = { ...stored }
  for (const [key, value] of edits) {
    if (value === null) delete draft[key]
    else draft[key] = value
  }
  return draft
}

/** The replacement map of every edited line, or null while any typed text is not a limit. */
export function limitChangeMaps(lines: LimitedLine[], edits: ReadonlyMap<number, ReadonlyMap<string, string>>): Map<number, LimitMap> | null {
  const maps = new Map<number, LimitMap>()
  for (const line of lines) {
    const typed = edits.get(line.id)
    if (!typed) continue
    const values = new Map<string, number | null>()
    for (const [key, text] of typed) {
      const parsed = parseLimitInput(text)
      if (!parsed.ok) return null
      values.set(key, parsed.value)
    }
    maps.set(line.id, limitsDraft(line.limits, values))
  }
  return maps
}

export function sameLimits(left: LimitMap, right: LimitMap): boolean {
  const keys = Object.keys(left)
  return keys.length === Object.keys(right).length && keys.every(key => left[key] === right[key])
}

/** Two lines that buy one application could disagree on a limit, which holds the whole subscription. */
export function limitsAmbiguous(entries: { application: { id: string } | null }[], applicationId: string): boolean {
  return entries.filter(entry => entry.application?.id === applicationId).length > 1
}
